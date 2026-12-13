"""Generate Cubeon's original shoulder and back cosmetics.

Everything here is drawn from scratch with PIL - no downloaded or licensed
art. The output is two identical bundles:

    assets/cosmetics/<id>.png            the launcher's preview textures
    assets/cosmetics/catalog.json        ids, slots, names, box geometry, UVs

    mod/src/main/resources/assets/cubeon-client/textures/cosmetics/<id>.png
    mod/src/main/resources/assets/cubeon-client/cosmetics/catalog.json

The mod reads the second pair from its own jar; the launcher reads the first.
Keeping one generator means the 3D preview and the in-game renderer can never
disagree about where a wing is or which pixel is its leading edge.

GEOMETRY CONTRACT
-----------------
A box is axis-aligned in Minecraft model space: +x is the player's left, +y is
DOWN, and -z is the player's front (so a cape/back item sits at +z). Origins
are absolute model coordinates, the same space `PlayerModel` uses, where the
standing body pivot is (0, 0, 0). The torso spans y=0..12 and the legs end at
y=24. The preview converts with y' = 24 - y and z' = -z,
which is the only place the two coordinate systems meet.

A box's texture atlas is laid out exactly like `cubeon.appearance._box`:

    width  = 2 * (depth + width) * px
    height = (depth + height) * px
    front  at (depth, depth)          back   at (2*depth + width, depth)
    left   at (0, depth)              right  at (depth + width, depth)
    top    at (depth, 0)              bottom at (depth + width, 0)

`uv` is the atlas origin inside the item's PNG, so boxes can be stacked
vertically without a second copy of the layout maths in Java.

Run from the repo root:

    python3 tools/gen_cosmetics.py
"""
from __future__ import annotations

import json
import argparse
import math
import random
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cubeon.cosmetics import face_rects  # noqa: E402  (one atlas layout)

LAUNCHER_DIR = os.path.join(ROOT, "assets", "cosmetics")
MOD_DIR = os.path.join(ROOT, "mod", "src", "main", "resources", "assets",
                       "cubeon-client")
MOD_TEXTURE_DIR = os.path.join(MOD_DIR, "textures", "cosmetics")
MOD_CATALOG_DIR = os.path.join(MOD_DIR, "cosmetics")

# Absolute model-space attachment points. The shoulder anchor is the top of
# the right shoulder (the body's pivot and top edge are both at y=0); the
# back anchor sits just behind the torso's upper back.
# The pet sits one model unit outward from the shoulder centre, leaving room
# for its independent head turns beside the player's standing head.
ANCHORS = {
    "shoulder": [-7.0, 0.0, 0.0],
    "back": [0.0, 2.0, 2.2],
    "face": [0.0, 0.0, 0.0],
    "head": [0.0, 0.0, 0.0],
    "waist": [0.0, 10.0, 0.0],
    "hand": [-5.0, 2.0, 0.0],
    "trail": [0.0, 24.0, 0.0],
    "aura": [0.0, 0.0, 0.0],
    "feet": [0.0, 12.0, 0.0],
}

# ---------------------------------------------------------------------------
# Tiny pixel-art canvas
# ---------------------------------------------------------------------------


def C(value):
    """'#rrggbb' / '#rrggbbaa' / (r,g,b,a) -> RGBA tuple."""
    if isinstance(value, tuple):
        return value if len(value) == 4 else value + (255,)
    text = value.lstrip("#")
    if len(text) == 6:
        text += "ff"
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4, 6))


def mix(a, b, amount):
    """Blend two colours; amount=0 -> a, amount=1 -> b."""
    a, b = C(a), C(b)
    return tuple(round(a[i] + (b[i] - a[i]) * amount) for i in range(4))


def shade(colour, amount):
    """Darken (amount<0) or lighten (amount>0) a colour."""
    return mix(colour, "#000000" if amount < 0 else "#ffffff", abs(amount))


class Tile:
    """One 16x16 face, drawn with hard pixels and an optional outline."""

    def __init__(self, size=16):
        self.size = size
        self.im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def r(self, x, y, w, h, colour):
        self.d.rectangle([x, y, x + w - 1, y + h - 1], fill=C(colour))

    def p(self, x, y, colour):
        if 0 <= x < self.size and 0 <= y < self.size:
            self.im.putpixel((x, y), C(colour))

    def poly(self, points, colour):
        self.d.polygon(points, fill=C(colour))

    def hline(self, x, y, w, colour):
        self.r(x, y, w, 1, colour)

    def vline(self, x, y, h, colour):
        self.r(x, y, 1, h, colour)

    def mirror(self):
        half = self.im.crop((0, 0, self.size // 2, self.size))
        self.im.paste(half.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                      (self.size // 2, 0))

    def outline(self, colour, *, inner=False):
        """Trace the silhouette so the item reads on any background."""
        src = self.im.load()
        out = self.im.copy()
        dst = out.load()
        colour = C(colour)
        for y in range(self.size):
            for x in range(self.size):
                if src[x, y][3] != 0:
                    continue
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < self.size and 0 <= ny < self.size and src[nx, ny][3] != 0:
                        dst[x, y] = colour
                        break
        self.im = out
        self.d = ImageDraw.Draw(self.im)
        return self

    def speckle(self, colour, points):
        for x, y in points:
            self.p(x, y, colour)


def blank():
    return Tile()


def solid(colour):
    t = Tile()
    t.r(0, 0, 16, 16, colour)
    return t.im


def faces(front, back, left, right, top, bottom):
    return {"front": front, "back": back, "left": left, "right": right,
            "top": top, "bottom": bottom}


# ---------------------------------------------------------------------------
# Creatures (shoulder pets)
# ---------------------------------------------------------------------------


def _pet_surface(pal, face, *, head=True):
    """A restrained 16px coat; lighting comes from the model's actual faces."""
    t = Tile(16)
    base = pal['body']
    amount = {'front': 0, 'back': -.04, 'left': -.025,
              'right': -.025, 'top': .06, 'bottom': -.08}[face]
    t.r(0, 0, 16, 16, shade(base, amount))
    # Broad colour clusters survive at shoulder size. No glossy rim, gradient,
    # random grain, cheek blush or repeated sparkle marks.
    if face in ('back', 'left', 'right'):
        t.r(1, 11, 4, 3, shade(base, amount - .04))
        t.r(11, 2, 3, 2, shade(base, amount + .04))
    return t


def _pet_front(pal, species):
    """Deliberate mob-like pixel faces, with a separate design per species."""
    t = _pet_surface(pal, 'front')
    body, light, accent, dark = (pal[key] for key in ('body', 'light', 'accent', 'dark'))
    ink = '#20232a'
    if species in ('ember_fox', 'moon_cat', 'frost_cub'):
        if species == 'ember_fox':
            t.r(0, 9, 16, 7, light)
            t.r(2, 8, 3, 2, light); t.r(11, 8, 3, 2, light)
            for x in (3, 11):
                t.r(x, 7, 2, 2, ink)
                t.r(x, 6, 2, 1, dark)
        elif species == 'moon_cat':
            for x in (2, 10):
                t.r(x, 7, 4, 2, '#d4ba68')
                t.r(x + 2, 7, 1, 2, ink)
            t.r(4, 11, 8, 5, light)
            t.hline(0, 12, 3, dark); t.hline(13, 12, 3, dark)
        else:
            for x in (3, 11):
                t.r(x, 7, 2, 2, '#273d4b')
            t.r(4, 10, 8, 6, light)
    elif species in ('moss_frog', 'tide_turtle'):
        t.r(0, 10, 16, 6, light)
        for x in (2, 11):
            if species == 'moss_frog':
                t.r(x, 4, 3, 3, '#c4bb63')
                t.r(x + 1, 4, 1, 3, ink)
            else:
                t.r(x, 6, 2, 2, ink)
        t.hline(3, 11, 10, dark)
        if species == 'moss_frog':
            t.r(1, 8, 2, 1, dark); t.r(13, 8, 2, 1, dark)
    elif species == 'star_owl':
        for x in (1, 9):
            t.r(x, 5, 6, 7, light)
            t.r(x + 2, 7, 3, 3, '#bb924b')
            t.r(x + 3, 7, 1, 3, ink)
        t.r(7, 5, 2, 4, dark)
    elif species == 'dusk_crow':
        for x in (3, 11):
            t.r(x, 7, 2, 2, '#b5bcc5')
            t.r(x + 1, 7, 1, 2, ink)
        t.hline(3, 6, 3, dark); t.hline(10, 6, 3, dark)
    elif species == 'lantern_moth':
        for x in (2, 11):
            t.r(x, 6, 3, 5, '#38332d')
        t.r(7, 4, 2, 9, light)
        t.hline(7, 10, 2, dark)
    elif species in ('cloud_serpent', 'ruby_dragon'):
        iris = '#789ba7' if species == 'cloud_serpent' else '#d5ad5d'
        for x in (2, 10):
            t.r(x, 6, 4, 3, iris)
            t.r(x + 2, 6, 1, 3, ink)
            t.hline(x, 5, 4, dark)
        t.r(3, 10, 10, 6, light)
        t.r(5, 11, 1, 1, dark); t.r(10, 11, 1, 1, dark)
        t.hline(5, 14, 6, dark)
    elif species == 'gear_imp':
        for x in (1, 9):
            t.r(x, 5, 6, 6, accent)
            t.r(x + 1, 6, 4, 4, '#343d43')
            t.r(x + 3, 7, 1, 2, '#92a7a5')
        t.hline(7, 7, 2, dark)
        t.hline(6, 13, 4, dark)
    elif species == 'spore_sprite':
        t.r(0, 0, 16, 8, body)
        t.r(2, 2, 3, 2, light); t.r(10, 1, 4, 3, light)
        t.r(0, 8, 16, 8, accent)
        for x in (4, 10):
            t.r(x, 10, 2, 3, '#443a2b')
    elif species == 'pumpkin_pal':
        for x in (1, 5, 10, 14):
            t.vline(x, 0, 16, shade(body, -.10))
        for x in (3, 10):
            t.r(x, 7, 3, 3, dark)
            t.p(x, 7, body)
        t.hline(4, 12, 8, dark)
        t.r(6, 12, 1, 2, dark); t.r(9, 12, 1, 2, dark)
    return t.im


def pet_faces(pal, species):
    """Simple front markings and coherent coats without duplicate side eyes."""
    head, body = {}, {}
    for face in ('front', 'back', 'left', 'right', 'top', 'bottom'):
        h, b = _pet_surface(pal, face), _pet_surface(pal, face, head=False)
        light, accent, dark = pal['light'], pal['accent'], pal['dark']
        if face == 'front':
            head[face] = _pet_front(pal, species)
            if species in ('ember_fox', 'moon_cat', 'frost_cub', 'cloud_serpent',
                           'ruby_dragon', 'star_owl', 'dusk_crow'):
                b.r(5, 2, 6, 12, light)
                b.r(3, 6, 10, 6, light)
            if species == 'gear_imp':
                b.r(0, 0, 16, 3, '#a44b45')
                b.r(11, 3, 3, 8, '#a44b45')
            elif species == 'lantern_moth':
                for y in (4, 8, 12):
                    b.hline(2, y, 12, dark)
                b.r(6, 7, 4, 6, accent)
            elif species == 'spore_sprite':
                b.r(0, 0, 16, 16, accent)
                b.vline(4, 4, 8, light); b.vline(11, 5, 6, light)
            elif species in ('moss_frog', 'tide_turtle'):
                b.r(2, 4, 12, 11, light)
            elif species == 'pumpkin_pal':
                for x in (3, 8, 13):
                    b.vline(x, 0, 16, shade(pal['body'], -.10))
        elif species in ('ember_fox', 'moon_cat', 'frost_cub') and face in ('left', 'right'):
            h.r(9, 10, 7, 6, light)
        if species == 'star_owl' and face in ('back', 'left', 'right'):
            for x, y in ((2, 5), (8, 9), (3, 12)):
                b.hline(x, y, 3, light)
                b.hline(x + 1, y + 1, 1, light)
        if species == 'spore_sprite' and face != 'front':
            if face in ('left', 'right', 'back'):
                h.r(0, 8, 16, 8, accent)
            b.r(0, 0, 16, 16, accent)
        if face not in head:
            head[face] = h.im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if face == 'right' else h.im
        body[face] = b.im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if face == 'right' else b.im
    return [body, head]


# ---------------------------------------------------------------------------
# Wings and packs (back items)
# ---------------------------------------------------------------------------


WING_SIZE = (160, 176)
PRIMARY_FEATHERS = [
    ((10, 49), (69, 169), 12, -11),
    ((16, 44), (106, 148), 14, -16),
    ((22, 40), (139, 112), 14, -17),
    ((27, 37), (156, 73), 13, -15),
    ((30, 33), (155, 35), 12, -11),
    ((31, 30), (128, 3), 11, -7),
]
COVERT_FEATHERS = [
    ((9, 47), (49, 104), 10, -7),
    ((14, 41), (87, 73), 11, -9),
    ((19, 33), (101, 29), 10, -5),
    ((5, 44), (29, 69), 7, -2),
    ((5, 44), (43, 36), 7, -2),
]
WING_PALETTE = ["#211421", "#342037", "#542338", "#7c2939", "#a63236",
                "#cf4533", "#ed6535", "#ff9143", "#ffbc59", "#ffe18c", "#fff4c9"]
WING_RAMPS = {
    "frost": ["#111c35", "#1d3450", "#28536d", "#337691", "#409ab2",
              "#61bdd0", "#87dce7", "#aaf0f2", "#c8fbf7", "#e8ffff", "#ffffff"],
    "leaf": ["#142822", "#203d28", "#2d5731", "#3c7131", "#519437",
             "#72b944", "#9bda5b", "#c6eb72", "#e1f68c", "#f1ffb5", "#ffffdc"],
    "void": ["#100e25", "#201839", "#352153", "#4d2b76", "#663697",
             "#894bbb", "#a364d8", "#bf8bec", "#d9b3ff", "#eee0ff", "#ffffff"],
    "aurora": ["#121c36", "#242949", "#393665", "#4f4398", "#6c58c4",
               "#8b72e7", "#689ddd", "#59c8c7", "#7ee7d9", "#b0fff0", "#eefffc"],
}


def _wing_feather(start, end, width, curve=0, seed=0, molten=True, joined=False):
    """Paint a tapered feather with separated vanes and stepped molten veins."""
    sx, sy = start
    dx, dy = end[0] - sx, end[1] - sy
    length = math.hypot(dx, dy)
    ax, ay = dx / length, dy / length
    nx, ny = -ay, ax

    def point(t, side=0):
        offset = curve * math.sin(math.pi * t) + side
        return (round(sx + dx * t + nx * offset), round(sy + dy * t + ny * offset))

    def breadth(t):
        base = width * math.sin(math.pi * (0.07 + t * 0.93)) ** 0.72 * (1 - 0.18 * t)
        # Broader inner vanes overlap farther out along the fan. The final
        # fifth keeps V2's exact tapered tips and open outer silhouette.
        overlap = 1 + 0.75 * max(0, 1 - max(0, t - 0.5) / 0.3) if joined else 1
        return base * overlap

    steps = 32
    polygon = []
    for sign in (-1, 1):
        indices = range(steps + 1) if sign == -1 else range(steps, -1, -1)
        for i in indices:
            t = i / steps
            notch = 0.67 if i % 4 == (seed % 3) and 0.45 < t < 0.93 else 1
            polygon.append(point(t, sign * breadth(t) * notch))
    mask = Image.new("L", WING_SIZE)
    ImageDraw.Draw(mask).polygon(polygon, fill=255)
    inset = mask.filter(ImageFilter.MinFilter(3))
    tile = Image.new("RGBA", WING_SIZE)
    pixels = tile.load()
    rim = ImageChops.subtract(mask, inset)
    for y in range(WING_SIZE[1]):
        for x in range(WING_SIZE[0]):
            if not mask.getpixel((x, y)):
                continue
            t = max(0, min(1, ((x - sx) * ax + (y - sy) * ay) / length))
            side = ((x - sx) * nx + (y - sy) * ny) - curve * math.sin(math.pi * t)
            # The brightest area is the outer feather; the root stays volcanic.
            heat = 1.5 + 7.5 * t
            heat += 0.6 if side < -1 else -0.7
            # Parallel vanes are deliberate bands, rather than random noise.
            if (int(t * length + abs(side) * 0.75) + seed) % 7 < 2:
                heat -= 1.6
            if abs(side) > breadth(t) * 0.72:
                heat -= 1.2
            colour = WING_PALETTE[max(0, min(10, int(heat)))]
            if rim.getpixel((x, y)):
                colour = "#281728" if t < 0.9 else "#ffb747"
            pixels[x, y] = (*bytes.fromhex(colour[1:]), 255)
    drawing = ImageDraw.Draw(tile)
    # Warm bevel along the leading side and a pale, sharp final tip.
    edge = [point(i / steps, -breadth(i / steps) * 0.76) for i in range(8, 31)]
    drawing.line(edge, fill="#f7843d", width=1)
    drawing.line([point(0.87, -1), point(0.96), point(1)], fill="#fff4c9", width=2)
    if molten:
        vein = [point(t, math.sin(t * 33 + seed) * 1.1) for t in (0.18, 0.28, 0.4, 0.52, 0.65, 0.79, 0.92)]
        drawing.line(vein, fill="#a63b2c", width=5)
        drawing.line(vein, fill="#ff963e", width=3)
        drawing.line(vein, fill="#ffe6a0", width=1)
        for j, t in enumerate((0.33, 0.5, 0.67, 0.8)):
            sign = 1 if (j + seed) % 2 else -1
            crack = [point(t), point(t + 0.035, sign * breadth(t) * 0.3),
                     point(t + 0.02, sign * breadth(t) * 0.48),
                     point(t + 0.09, sign * breadth(t) * 0.75)]
            drawing.line(crack, fill="#fb9a43", width=2)
            drawing.line(crack[:3], fill="#ffe2a0", width=1)
    tile.putalpha(mask)
    return tile


def _ember_layers():
    """Independent vanes and shoulder armour; never merge them into a sheet."""
    layers = []
    # Long primary feathers, drawn trailing edge first. The rising upper
    # feathers and detached points give the wing its dramatic open fan.
    primaries = PRIMARY_FEATHERS
    for i, (start, end, width, curve) in enumerate(primaries):
        layers.append(_wing_feather(start, end, width, curve, i))
    # Distinct shorter layers over the primary roots; these are darker, broad
    # armoured feathers with the same copper rim and warm vein language.
    coverts = COVERT_FEATHERS[:3]
    for i, (start, end, width, curve) in enumerate(coverts):
        layers.append(_wing_feather(start, end, width, curve, i + 20, molten=i % 2 == 0))
    for i, end in enumerate(((29, 69), (43, 36))):
        layers.append(_wing_feather((5, 44), end, 7, -2, 40 + i, molten=False))
    # Obsidian shoulder armour, with a molten eye/rune at its centre.
    armour = Image.new("RGBA", WING_SIZE)
    drawing = ImageDraw.Draw(armour)
    drawing.polygon([(3, 39), (9, 29), (19, 26), (28, 33), (27, 47), (17, 59), (6, 57)],
                    fill="#281a2d", outline="#ba5634", width=2)
    drawing.line([(7, 40), (12, 33), (18, 31), (24, 35)], fill="#ffc267", width=1)
    drawing.polygon([(10, 42), (18, 35), (23, 41), (18, 49)], fill="#7c2939", outline="#ff9a43")
    drawing.polygon([(14, 41), (18, 37), (21, 41), (18, 46)], fill="#ffe9b0")
    drawing.line([(7, 48), (12, 50), (16, 54), (23, 47)], fill="#d8723d", width=1)
    layers.append(armour)
    # Tiny ember flecks stay inside the feathers and can be baked into texture.
    rng = random.Random(709)
    for _ in range(35):
        x, y = rng.randrange(25, 148), rng.randrange(10, 156)
        for layer in reversed(layers):
            if layer.getpixel((x, y))[3]:
                if layer.getpixel((x, y))[0] < 160:
                    ImageDraw.Draw(layer).point((x, y), fill="#ffb965")
                break
    return layers


def small_wing_art(pal):
    """Feather artwork used to build a closed silhouette with thin solid pieces.

    The tile is a transparent cut-out, not a filled rectangle: the root sits
    at the TOP-left (the shoulder blade), the leading edge runs out to the
    tip, and the trailing edge hangs down in feather points. In the slab that
    puts the root at the spine, the tip past the arm, and the feathers down
    the back - which is what makes it read as a wing instead of a plank.
    """
    root, mid, tip = pal["body"], pal["light"], pal["accent"]
    dark, edge = pal["dark"], pal["eye"]

    def feather_face(flip=False):
        t = Tile()
        silhouette = [(0, 0), (5, 0), (9, 1), (13, 2), (15, 5),
                      (12, 6), (14, 9), (10, 8), (11, 12), (7, 10),
                      (7, 14), (3, 11), (2, 15), (0, 9)]
        mask = Image.new("L", (16, 16), 0)
        ImageDraw.Draw(mask).polygon(silhouette, fill=255)
        base = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        bd = ImageDraw.Draw(base)
        bd.polygon(silhouette, fill=C(mid))
        # Feather bands radiate from the shoulder root to each trailing point.
        bands = [(12, 6), (14, 9), (11, 12), (7, 14), (2, 15)]
        for index, point in enumerate(bands):
            bd.polygon([(1, 1), point, (point[0] - 1, point[1]), (1, 3)],
                       fill=C(root if index % 2 == 0 else shade(root, -0.16)))
            bd.point(point, fill=C(tip))
            bd.point((point[0] - 1, point[1] - 1), fill=C(tip))
        # Bright leading edge from the root to the tip.
        bd.line([(1, 1), (6, 1), (10, 2), (14, 4)], fill=C(tip))
        base.putalpha(Image.composite(base.getchannel("A"), Image.new("L", (16, 16), 0), mask))
        t.im = base
        t.d = ImageDraw.Draw(t.im)
        t.outline(dark)
        if flip:
            t.im = t.im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        return t.im

    main = feather_face()
    back = feather_face(flip=True)

    return main, back


def _wing_theme(image, pal):
    theme = pal.get("wing_theme", "ember")
    if theme != "ember":
        ramp = WING_RAMPS[theme]
        palette = [C(colour) for colour in WING_PALETTE]
        colours = {colour for count, colour in image.getcolors(image.width * image.height) if colour[3]}
        lookup = {colour: C(ramp[min(range(len(palette)), key=lambda i:
                    sum((colour[channel] - palette[i][channel]) ** 2 for channel in range(3)))])
                  for colour in colours}
        pixels = image.load()
        for y in range(image.height):
            for x in range(image.width):
                if pixels[x, y][3]:
                    colour = lookup[pixels[x, y]]
                    if theme == "aurora":
                        shimmer = (math.sin(x / 18 + y / 27) + 1) / 2
                        colour = mix(colour, "#68f6cb" if shimmer > 0.5 else "#b97eff",
                                     0.25 * shimmer)
                    pixels[x, y] = colour
        # Theme-specific highlights remain inside the approved silhouette.
        def point(x, y, colour):
            if 0 <= x < image.width and 0 <= y < image.height and pixels[x, y][3]:
                pixels[x, y] = C(colour)
        if theme in ("frost", "void"):
            for x, y in ((43, 34), (77, 26), (111, 37), (122, 62),
                         (103, 90), (88, 113), (63, 132), (55, 79)):
                point(x, y, "#ffffff")
                for offset in (-2, -1, 1, 2):
                    point(x + offset, y, "#e5f7ff" if theme == "frost" else "#dfc0ff")
                    point(x, y + offset, "#e5f7ff" if theme == "frost" else "#dfc0ff")
                if theme == "frost":
                    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                        point(x + dx, y + dy, "#c0f7ff")
        elif theme == "leaf":
            for x, y in ((51, 52), (83, 63), (110, 85), (71, 120)):
                for dx, dy in ((0, 0), (1, 0), (0, 1), (-1, 0)):
                    point(x + dx, y + dy, "#f5e993")
    return image, image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def _feather_mesh_art(image):
    """Two-pixel contour grid with full-resolution paint inside each vane.

    Interior colour detail stays native; merging tiny edge steps bounds the
    number of closed walls when eleven feathers are real independent volumes.
    """
    mask = image.getchannel("A").resize((80, 88), Image.Resampling.BOX)
    mask = mask.point(lambda value: 255 if value >= 128 else 0).resize(WING_SIZE, Image.Resampling.NEAREST)
    result = image.copy()
    source, pixels = image.load(), result.load()
    for y in range(image.height):
        for x in range(image.width):
            if not mask.getpixel((x, y)):
                pixels[x, y] = (0, 0, 0, 0)
                continue
            if mask.getpixel((x, y)) and not source[x, y][3]:
                nearby = [(dx*dx + dy*dy, source[x+dx, y+dy])
                          for dy in range(-2, 3) for dx in range(-2, 3)
                          if 0 <= x+dx < image.width and 0 <= y+dy < image.height and source[x+dx, y+dy][3]]
                if nearby:
                    pixels[x, y] = min(nearby, key=lambda candidate: candidate[0])[1]
    result.putalpha(mask)
    return result


def wing_layers(pal):
    return [_feather_mesh_art(_wing_theme(image, pal)[0]) for image in _ember_layers()]


def wing_art(pal):
    """Front-view composite for artwork checks; geometry keeps these layers apart."""
    image = Image.new("RGBA", WING_SIZE)
    for layer in wing_layers(pal):
        image.alpha_composite(layer)
    return image, image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def pack_faces(pal, emblem="gear"):
    leather, brass, dark, accent = pal["body"], pal["light"], pal["dark"], pal["accent"]

    def front_face(with_emblem):
        t = Tile()
        t.r(1, 2, 14, 13, leather)
        t.r(2, 2, 12, 2, mix(leather, "#ffffff", 0.18))
        t.r(2, 5, 12, 7, shade(leather, -0.18))
        t.r(3, 6, 10, 5, leather)
        # flap + buckle
        t.r(3, 2, 10, 3, mix(leather, "#ffffff", 0.1))
        t.r(7, 4, 2, 4, brass)
        t.p(7, 5, dark)
        if with_emblem:
            if emblem == "gear":
                t.r(5, 7, 6, 6, brass)
                t.r(6, 8, 4, 4, leather)
                t.r(7, 9, 2, 2, brass)
            elif emblem == "book":
                t.r(4, 7, 8, 6, accent)
                t.r(5, 7, 1, 6, mix(accent, "#ffffff", 0.4))
                t.r(7, 8, 4, 1, brass)
                t.r(7, 10, 4, 1, brass)
            elif emblem == "lantern":
                t.r(5, 6, 6, 7, dark)
                t.r(6, 7, 4, 5, accent)
                t.r(7, 8, 2, 3, "#fff2b0")
                t.r(6, 5, 4, 1, brass)
            elif emblem == "shell":
                t.r(4, 6, 8, 7, accent)
                t.r(6, 8, 4, 3, brass)
                t.p(5, 7, brass)
                t.p(10, 7, brass)
            elif emblem == "banner":
                t.r(5, 5, 6, 8, accent)
                t.r(6, 6, 4, 2, "#ffffff")
                t.r(7, 9, 2, 2, "#ffffff")
        # straps
        t.r(2, 2, 2, 5, dark)
        t.r(12, 2, 2, 5, dark)
        t.outline(dark)
        return t.im

    side = Tile()
    side.r(2, 2, 12, 13, shade(leather, -0.1))
    side.r(3, 4, 10, 8, leather)
    side.r(3, 3, 10, 2, brass)
    side.outline(dark)
    top = Tile()
    top.r(2, 2, 12, 12, mix(leather, "#ffffff", 0.12))
    top.r(4, 4, 8, 8, leather)
    top.r(7, 3, 2, 10, dark)
    top.outline(dark)
    bottom = Tile()
    bottom.r(2, 2, 12, 12, dark)
    bottom.r(4, 4, 8, 8, shade(leather, -0.3))
    return faces(front_face(False), front_face(True),
                 side.im, side.im.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                 top.im, bottom.im)


# ---------------------------------------------------------------------------
# Palettes + item table
# ---------------------------------------------------------------------------

PALETTES = {
    "moon_cat": dict(body="#63647b", light="#e2dce9", dark="#292638",
                     accent="#c6b4f3", eye="#83cfb1"),
    "ruby_dragon": dict(body="#b84e56", light="#f4c49b", dark="#582333",
                        accent="#eec169", eye="#ffc86a"),
    "dusk_crow": dict(body="#353d50", light="#858fab", dark="#151c2c",
                      accent="#c3aa72", eye="#b7cbea"),
    "ember_fox": dict(body="#e8722c", light="#f7d9a8", dark="#6b2e12",
                      accent="#ffc24d", eye="#2b1a10"),
    "moss_frog": dict(body="#4e9b3a", light="#cfe8a0", dark="#23471c",
                      accent="#7ed957", eye="#f2e85c"),
    "lantern_moth": dict(body="#e8dcc0", light="#c9b48a", dark="#5a4632",
                         accent="#ffc857", eye="#3a2e22"),
    "frost_cub": dict(body="#bfe3f2", light="#eaf7fc", dark="#5c8fa8",
                      accent="#8fd3ee", eye="#2f6e8c"),
    "cloud_serpent": dict(body="#ddebf7", light="#ffffff", dark="#7c9bb5",
                          accent="#a9cbe8", eye="#e8b44a"),
    "gear_imp": dict(body="#8a8f98", light="#c9cdd4", dark="#3a3e45",
                     accent="#c9a24b", eye="#ff7a3c"),
    "spore_sprite": dict(body="#c94b3b", light="#f3e7d0", dark="#5a2a22",
                         accent="#e8dcc0", eye="#2b1a10"),
    "star_owl": dict(body="#3b3f73", light="#6a6fa8", dark="#1e2040",
                     accent="#f4e9b8", eye="#f4c95d"),
    "tide_turtle": dict(body="#3e8e8a", light="#cfe8d8", dark="#1f4644",
                        accent="#7ed9c8", eye="#f4c95d", shell="#2f6f6b"),
    "pumpkin_pal": dict(body="#e07a2e", light="#f2a24e", dark="#7a3a14",
                        accent="#4e8b3a", eye="#ffe08a"),
    "ember_wings": dict(wing_theme="ember", body="#e8722c", light="#ffb347", dark="#7a2e12",
                        accent="#ffe08a", eye="#c94b3b"),
    "frost_wings": dict(wing_theme="frost", body="#bfe3f2", light="#eaf7fc", dark="#5c8fa8",
                        accent="#ffffff", eye="#8fd3ee"),
    "leaf_wings": dict(wing_theme="leaf", body="#4e9b3a", light="#7ed957", dark="#23471c",
                       accent="#cfe8a0", eye="#2f6f2a"),
    "void_wings": dict(wing_theme="void", body="#2a2140", light="#4b3a73", dark="#120c20",
                       accent="#b98cff", eye="#6a4fb3"),
    "aurora_wings": dict(wing_theme="aurora", body="#3ecfb2", light="#7c6cf0", dark="#1e4a5a",
                         accent="#e8fffa", eye="#3ecfb2"),
    "gear_pack": dict(body="#7a4b2a", light="#c9a24b", dark="#3a2414",
                      accent="#ff7a3c", eye="#c9a24b"),
    "scholar_pack": dict(body="#8a5a34", light="#c9a24b", dark="#3a2414",
                         accent="#c94b3b", eye="#f3e7d0"),
    "lantern_pack": dict(body="#3a3e45", light="#c9a24b", dark="#1e2024",
                         accent="#ffc857", eye="#fff2b0"),
    "shell_pack": dict(body="#2f6f6b", light="#cfe8d8", dark="#1f4644",
                       accent="#3e8e8a", eye="#7ed9c8"),
    "banner_pack": dict(body="#5a3a22", light="#c9a24b", dark="#2a1a10",
                        accent="#4b8bd9", eye="#e8dcc0"),
}


def sealed_faces(pal, painted):
    """Opaque cuboid faces: sprite margins must not punch holes in solid pets/packs."""
    amounts = {"front": 0.02, "back": -0.12, "left": -0.08,
               "right": -0.16, "top": 0.12, "bottom": -0.25}
    output = []
    for part in painted:
        faces_out = {}
        for face, tile in part.items():
            filled = Image.new("RGBA", tile.size, C(shade(pal["body"], amounts[face])))
            filled.alpha_composite(tile)
            faces_out[face] = filled
        output.append(faces_out)
    return output


def silhouette_rectangles(image):
    """Non-overlapping opaque runs, merged vertically on the native pixel grid."""
    alpha = image.getchannel("A")
    output, active = [], {}
    for y in range(image.height):
        spans = []
        x = 0
        while x < image.width:
            if not alpha.getpixel((x, y)):
                x += 1
                continue
            left = x
            while x < image.width and alpha.getpixel((x, y)):
                x += 1
            spans.append((left, x))
        current = {}
        for left, right in spans:
            key = (left, right)
            rectangle = active.pop(key, [left, y, right - left, 0])
            rectangle[3] += 1
            current[key] = rectangle
        output.extend(active.values())
        active = current
    output.extend(active.values())
    return output


def _creature(item_id, name, blurb, pal):
    """Small, seated silhouettes with one shared body and child-head rig.

    Keep the original painted faces and palette. Physical ears, paws and tails
    make the species readable from behind as well as on a catalogue card.
    Every attached detail uses its parent's pivot, including the muzzle.
    """
    p = PALETTES[pal]
    painted = sealed_faces(p, pet_faces(p, pal))
    boxes = []
    root, neck = [-7, 0, 0], [-7, -2.75, 0]

    def box(origin, size, *, head=False, colour=None, front=None, part=None):
        if part is None:
            colour = colour or p['body']
            tiles = {face: solid(shade(colour, amount)) for face, amount in
                     (("front", .04), ("back", -.08), ("left", -.05),
                      ("right", -.09), ("top", .16), ("bottom", -.18))}
            if front:
                t = Tile(16)
                t.r(0, 0, 16, 16, colour)
                t.r(4, 3, 8, 11, front)
                tiles['front'] = t.im
            part = len(painted)
            painted.append(tiles)
        boxes.append(dict(origin=list(origin), size=list(size), px=8, part=part,
                          motion="head" if head else "body", pivot=neck if head else root))

    # The neck overlaps inside the head. Feet end exactly on the shoulder;
    # breathing scales around that contact rather than sinking into the arm.
    box((-8.375, -3, -1.125), (2.75, 2.5, 2.5), part=0)
    box((-8.75, -6, -1.875), (3.5, 3.5, 3.5), head=True, part=1)
    for x in (-8.5, -6.5):
        box((x, -.625, -1.5), (1, .625, 1.75), colour=p['light'])

    if pal in ('ember_fox', 'moon_cat', 'gear_imp', 'frost_cub', 'ruby_dragon', 'star_owl'):
        for x in (-8.625, -6.25):
            height = .75 if pal == 'frost_cub' else 1.25
            box((x, -5.75 - height, -.875), (.875, height, 1.125), head=True,
                front=p['accent'] if pal in ('ruby_dragon', 'star_owl') else mix(p['body'], '#efb0b3', .65))
            if pal not in ('frost_cub', 'star_owl'):
                box((x + .125, -7.375, -.625), (.625, .5, .75), head=True,
                    colour=p['accent'] if pal == 'ruby_dragon' else p['body'])
    if pal in ('ember_fox', 'moon_cat', 'frost_cub'):
        box((-8, -3.875, -2.125), (2, .875, .5), head=True, colour=p['light'])
        box((-7.25, -3.875, -2.25), (.5, .25, .25), head=True, colour=p['dark'])
        if pal != 'frost_cub':
            box((-8, -2, 1), (1.5, 1.25, 2), colour=p['body'])
            box((-8, -3.125, 2), (1.25, 1.375, 1.125), colour=p['light'])
    elif pal == 'moss_frog':
        # Broad crouched body, raised eyes and haunches instead of ears.
        boxes[1].update(origin=[-9, -4.75, -2], size=[4, 2.5, 3.5])
        for x in (-8.75, -6.25):
            box((x, -5.25, -1.5), (1, .75, 1.375), head=True, colour=p['body'])
            box((x - .25, -1.625, .125), (1.5, 1.25, 1.75), colour=p['body'])
    elif pal == 'tide_turtle':
        # Low, forward head and a real domed shell with a continuous rim.
        boxes[1].update(origin=[-8.5, -3, -2.5], size=[3, 2.25, 2.5])
        neck[:] = [-7, -1.75, -.75]
        box((-9, -2.875, -.25), (4, 2.125, 3.5), colour=p['shell'])
        box((-8.625, -3.375, .125), (3.25, .625, 2.75), colour=p['accent'])
        shell = painted[-1]
        for face in shell:
            t = Tile(32)
            t.r(0, 0, 32, 32, p['shell'])
            for x, y in ((1, 1), (17, 1), (9, 12), (1, 23), (23, 23)):
                t.poly([(x, y+3), (x+4, y), (x+11, y+3),
                        (x+11, y+8), (x+6, y+11), (x, y+8)], p['accent'])
                t.hline(x+3, y+2, 5, shade(p['accent'], .3))
            shell[face] = t.im
        box((-9.125, -1, -.375), (4.25, .375, 3.75), colour=p['light'])
    elif pal in ('star_owl', 'dusk_crow'):
        for x in (-8.875, -5.875):
            box((x, -3.125, -.25), (.75, 2.25, 2), colour=p['body'])
        box((-7.375, -3.875, -2.25), (.75, .625, .5), head=True, colour=p['accent'])
        box((-7.625, -1.5, 1.125), (1.25, .5, 2), colour=p['dark'])
    elif pal == 'lantern_moth':
        for x in (-8.375, -6):
            box((x, -7, -.5), (.375, 1.25, .375), head=True, colour=p['dark'])
            box((x - .125, -7.125, -.625), (.625, .375, .625), head=True, colour=p['accent'])
        for x in (-9.875, -6.25):
            box((x, -4.75, 1), (1.625, 3.25, .375), colour=p['light'])
            box((x + .25, -4.25, 1.375), (1.125, 1.75, .125), colour=p['accent'])
            box((x + .375, -1.625, 1), (1.125, 1, .375), colour=p['body'])
    elif pal in ('cloud_serpent', 'ruby_dragon'):
        if pal == 'cloud_serpent':
            boxes[0].update(origin=[-8.125, -3.25, -.875], size=[2.25, 2.75, 2.5])
            boxes[1].update(origin=[-8.625, -5.875, -2], size=[3.25, 3, 3.25])
        for i in range(3):
            box((-7.5, -1.5 - i * .375, 1 + i * .75),
                (1 - i * .125, 1, 1.125), colour=p['body'])
        for x in (-8.875, -5.75):
            box((x, -6.5, -.25), (.625, .75, .75), head=True, colour=p['accent'])
        if pal == 'ruby_dragon':
            for x in (-9.25, -6):
                box((x, -3.5, .75), (1.25, 1.75, .375), colour=p['accent'])
        else:
            box((-8.375, -3.5, -2.125), (2.75, .625, .5), head=True, colour=p['light'])
    elif pal == 'spore_sprite':
        # The painted cap becomes a broad, stepped mushroom crown.
        box((-9.125, -6.125, -2.125), (4.25, 1.5, 4), head=True, colour=p['body'])
        box((-8.75, -6.625, -1.75), (3.5, .625, 3.25), head=True, colour=p['body'])
        for x, z in ((-8.5, -1.125), (-6.5, .5), (-7.5, 1)):
            box((x, -6.75, z), (.75, .125, .625), head=True, colour=p['light'])
    elif pal == 'pumpkin_pal':
        box((-7.375, -6.75, -.375), (.75, .875, .75), head=True, colour=p['accent'])
        box((-6.75, -6.375, -.25), (1.125, .25, .75), head=True, colour=p['accent'])
        for x in (-8.875, -5.625):
            box((x, -2.875, -.375), (.5, 1.375, 1), colour=p['body'])
    if pal == 'gear_imp':
        box((-8.5, -3, -1.375), (3, .5, 2.875), colour='#c85c62')
        box((-6.375, -2.625, -1.5), (.5, 1.5, .375), colour='#c85c62')
        box((-7.625, -1.5, 1.125), (1.25, 1.25, 1.25), colour=p['accent'])
    if pal == 'spore_sprite':
        for piece in boxes:
            piece['origin'][0] -= .25
        root[0] -= .25
        neck[0] -= .25
    return dict(id=item_id, slot="shoulder", name=name, blurb=blurb,
                boxes=boxes, _faces=painted)


def wing_rectangles(image, limit=36, strip=0):
    """Bounded opaque caps; no transparent slab, no hidden interior walls."""
    alpha = image.getchannel("A")
    used = set()
    output = []
    for y in range(image.height):
        x = 0
        while x < image.width:
            if not alpha.getpixel((x, y)) or (x, y) in used:
                x += 1
                continue
            width = 1
            while (x + width < image.width and width < limit
                   and alpha.getpixel((x + width, y)) and (x + width, y) not in used):
                width += 1
            height = 1
            while (y + height < image.height and height < limit
                   and all(alpha.getpixel((xx, y + height)) and (xx, y + height) not in used
                           for xx in range(x, x + width))):
                height += 1
            used.update((xx, yy) for yy in range(y, y + height) for xx in range(x, x + width))
            output.append((x, y, width, height, ["front", "back"]))
            x += width
    # Only native silhouette edges get thickness. Each wall shares the cap rig.
    for side, dx, dy in (("left", 1, 0), ("right", -1, 0),
                         ("top", 0, -1), ("bottom", 0, 1)):
        mask = Image.new("RGBA", image.size)
        for y in range(image.height):
            for x in range(image.width):
                if alpha.getpixel((x, y)) and not (
                        0 <= x + dx < image.width and 0 <= y + dy < image.height
                        and alpha.getpixel((x + dx, y + dy))):
                    mask.putpixel((x, y), (255, 255, 255, 255))
        for x, y, width, height in silhouette_rectangles(mask):
            output.append((x, y, width, height, [side]))
    if strip:
        # All caps and horizontal walls share the same X breakpoints. A curved
        # feather is piecewise planar, so its cached three-anchor preview and
        # game quads agree and no resting T-junction can open.
        divided = []
        for x, y, width, height, visible in output:
            while width:
                piece = min(width, strip - x % strip)
                divided.append((x, y, piece, height, visible))
                x += piece
                width -= piece
        return divided
    return output


def _wings(item_id, name, blurb, pal, small=False):
    p = PALETTES[pal]
    px = 4
    if small:
        front, _ = small_wing_art(p)
        front = front.resize((40, 52), Image.Resampling.NEAREST)
        # Small wings already fit the shoulders at their original height.
        y_origin, depth, hinge = 0, 2, [1, 0, 2.45]
        guides = [((1, 1), end, 2, 0) for end in ((12, 6), (14, 9), (11, 12), (7, 14), (2, 15))]
        feathers = [dict(start=[1 + x * 2.5 / px, y_origin + y * 3.25 / px],
                         end=[1 + ex * 2.5 / px, y_origin + ey * 3.25 / px],
                         width=width * 2.5 / px, curve=0)
                    for (x, y), (ex, ey), width, curve in guides]
    else:
        layers = wing_layers(p)
        y_origin, depth, hinge = -9, 1, [2, 2, 2.25]
        feathers = [dict(start=[1 + x / px, y_origin + y / px],
                         end=[1 + ex / px, y_origin + ey / px],
                         width=width / px, curve=curve / px)
                    for (x, y), (ex, ey), width, curve in PRIMARY_FEATHERS + COVERT_FEATHERS]
        for index, feather in enumerate(feathers):
            old_layer = 2.25 + index * .375 if index < 6 else 5.0 + (index - 6) * .25
            root_layer = 2.125 + index / 64
            tip_curl = 3.5 + index * .25 if index < 6 else 1 + (index - 6) * .125
            # Keep the previous tip depth, but bring each root against the back.
            # Tiny root offsets avoid coplanar fighting between overlapping vanes.
            feather["curl"] = tip_curl + old_layer - root_layer
            feather["tilt"] = (index - 2) / 64 if index < 6 else 0
    surfaces = [(front, -1, 2.2)] if small else [
        (layer, index if index < len(feathers) else -1,
         2.125 + index / 64)
        for index, layer in enumerate(layers)]
    boxes, painted = [], []
    for front, feather_index, layer_z in surfaces:
        back = front.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        for left, top, width, height, visible in wing_rectangles(front, strip=0 if small else 16):
            face = front.crop((left, top, left + width, top + height))
            rear = back.crop((front.width - left - width, top, front.width - left, top + height))
            def cap(row):
                return face.crop((0, row, width, row + 1)).resize((width, depth), Image.Resampling.NEAREST)
            left_face = face.crop((width - 1, 0, width, height)).resize((depth, height), Image.Resampling.NEAREST)
            right_face = face.crop((0, 0, 1, height)).resize((depth, height), Image.Resampling.NEAREST)
            boxes.append(dict(origin=[1 + left / px, y_origin + top / px, layer_z],
                              size=[width / px, height / px, depth / px], px=px,
                              part=len(painted), mirror=True, faces=visible,
                              motion="wing", pivot=hinge,
                              **({"feather": feather_index} if not small else {})))
            painted.append(faces(face, rear, left_face, right_face, cap(0), cap(height - 1)))
    flat = None
    if not small:
        # Low-cost option: four alpha-cutout faces per pair, no volume walls or
        # per-feather weights. Preserve the hinge and overall wing animation.
        composite = Image.new("RGBA", WING_SIZE)
        for layer in layers:
            composite.alpha_composite(layer)
        blank = Image.new("RGBA", (1, 1))
        flat = dict(id=item_id, slot="back", name=name, blurb=blurb, wing_flare=True,
                    boxes=[dict(origin=[1, y_origin, 2.125], size=[40, 44, .25], px=px,
                                part=0, mirror=True, faces=["front", "back"],
                                motion="wing", pivot=hinge)],
                    _faces=[faces(composite, composite.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                                  blank, blank, blank, blank)])
    return dict(id=item_id, slot="back", name=name, blurb=blurb,
                boxes=boxes, feathers=feathers, wing_flare=not small,
                **({"separate_feathers": True, "_flat": flat} if not small else {}), _faces=painted)


def _pack(item_id, name, blurb, pal, emblem):
    p = PALETTES[pal]
    return dict(
        id=item_id, slot="back", name=name, blurb=blurb,
        boxes=[
            dict(origin=[-4.0, 2.0, 2.2], size=[8, 9, 4], px=3, part=0,
                 motion="pack", pivot=[0, 2, 2.2]),
        ],
        _faces=sealed_faces(p, [pack_faces(p, emblem)]),
    )


ITEMS = [
    _creature("shoulder_ember_fox", "Ember Fox",
              "A warm little fox with soft fur and a curious smile.", "ember_fox"),
    _creature("shoulder_moss_frog", "Moss Frog",
              "A cheerful pond-green frog with rosy cheeks.", "moss_frog"),
    _creature("shoulder_lantern_moth", "Lantern Moth",
              "A fluffy moth with sparkling eyes and a warm lantern tail.", "lantern_moth"),
    _creature("shoulder_frost_cub", "Frost Cub",
              "A snow-pale cub with tiny pink paws.", "frost_cub"),
    _creature("shoulder_cloud_serpent", "Cloud Serpent",
              "A tiny sky serpent with pearly scales and gentle eyes.", "cloud_serpent"),
    _creature("shoulder_gear_imp", "Gear Imp",
              "A workshop imp wearing brass goggles and a red scarf.", "gear_imp"),
    _creature("shoulder_spore_sprite", "Spore Sprite",
              "A mushroom-cap friend with a tiny, curious face.", "spore_sprite"),
    _creature("shoulder_star_owl", "Star Owl",
              "A fluffy night owl with a little constellation in its feathers.", "star_owl"),
    _creature("shoulder_tide_turtle", "Tide Turtle",
              "A pocket-sized turtle with a patterned sea-green shell.", "tide_turtle"),
    _creature("shoulder_pumpkin_pal", "Pumpkin Pal",
              "A smiling pumpkin companion for the harvest season.", "pumpkin_pal"),

    _wings("back_ember_wings", "Ember Wings (Giant)",
           "Giant phoenix feathers traced with molten gold.", "ember_wings"),
    _wings("back_frost_wings", "Frost Wings (Giant)",
           "Giant crystalline wings with bright frost veins.", "frost_wings"),
    _wings("back_leaf_wings", "Leaf Wings (Giant)",
           "Great emerald feathers with luminous living veins.", "leaf_wings"),
    _wings("back_void_wings", "Void Wings (Giant)",
           "Giant violet feathers scattered with distant stars.", "void_wings"),
    _wings("back_aurora_wings", "Aurora Wings (Giant)",
           "Great flowing feathers carrying the northern lights.", "aurora_wings"),
    _pack("back_gear_pack", "Gear Pack",
          "A sturdy pack with a brass gear clasp.", "gear_pack", "gear"),
    _pack("back_scholar_pack", "Scholar Pack",
          "A leather pack with room for one more book.", "scholar_pack", "book"),
    _pack("back_lantern_pack", "Lantern Pack",
          "A dark travel pack with a warm lantern.", "lantern_pack", "lantern"),
    _pack("back_shell_pack", "Shell Pack",
          "A shell-backed pack, waterproof and steady.", "shell_pack", "shell"),
    _pack("back_banner_pack", "Banner Pack",
          "A travel pack flying a small Cubeon banner.", "banner_pack", "banner"),
]

# Restore the original cute artwork and 10×13 dimensions alongside approved V3.
for theme in ("ember", "frost", "leaf", "void", "aurora"):
    ITEMS.append(_wings("back_" + theme + "_wings_small", theme.title() + " Wings (Small)",
                        "Original cute feather wings.", theme + "_wings", small=True))


# ---------------------------------------------------------------------------
# Atlas packing + output
# ---------------------------------------------------------------------------


def _accessory(slot, key, name, blurb, pieces, *, floating=False):
    """Small opaque pixel volumes; no uploaded meshes or extra texture requests.

    Pieces are (origin, size, colour, optional face motif). All wearables use
    standing model coordinates, including the right wrist, so the preview and
    native attachment transforms can share exactly the same geometry.
    """
    boxes, painted = [], []
    for origin, size, colour, *motif in pieces:
        tile = Tile()
        tile.r(0, 0, 16, 16, colour)
        tile.hline(0, 0, 16, shade(colour, .22))
        tile.hline(0, 15, 16, shade(colour, -.22))
        if motif:
            ink = shade(colour, -.45)
            if motif[0] == "lens":
                tile.poly([(2, 3), (5, 3), (13, 11), (10, 11)], shade(colour, .55))
                tile.hline(4, 13, 9, shade(colour, -.2))
            elif motif[0] == "gem":
                tile.poly([(8, 2), (13, 8), (8, 14), (3, 8)], '#94d6d0')
                tile.poly([(8, 3), (8, 8), (4, 8)], '#e1ffef')
            elif motif[0] == "stitch":
                for x in (2, 13):
                    for y in range(3, 14, 3):
                        tile.r(x, y, 1, 2, shade(colour, .45))
                tile.hline(3, 5, 10, ink)
            elif motif[0] == "watch":
                tile.r(2, 2, 12, 12, '#18232c')
                tile.hline(5, 5, 6, '#b2e4d1')
                tile.r(5, 8, 2, 3, '#b2e4d1')
                tile.r(9, 8, 2, 3, '#b2e4d1')
            elif motif[0] == "leaf":
                tile.poly([(2, 7), (8, 1), (14, 7), (8, 14)], shade(colour, .25))
                tile.vline(8, 4, 10, ink)
        faceset = {face: solid(shade(colour, amount)) for face, amount in
                   (("back", -.12), ("left", -.08), ("right", -.04),
                    ("top", .2), ("bottom", -.2))}
        faceset["front"] = tile.im
        index = len(painted)
        painted.append(faceset)
        boxes.append(dict(origin=origin, size=size, px=4, part=index,
                          motion="float" if floating else "none"))
    return dict(id=f"{slot}_{key}", slot=slot, name=name, blurb=blurb,
                boxes=boxes, _faces=painted, wing_flare=False)


INK, BRASS, LEATHER = '#30333f', '#c5a574', '#745344'


def _glasses(lenses=False):
    pieces = []
    for x in (-3.75, .75):
        pieces.extend([([x, -4.75, -4.75], [3, .5, .5], INK),
                       ([x, -2.5, -4.75], [3, .5, .5], INK),
                       ([x, -4.25, -4.75], [.5, 1.75, .5], INK),
                       ([x+2.5, -4.25, -4.75], [.5, 1.75, .5], INK)])
        if lenses:
            pieces.append(([x+.5, -4.25, -4.65], [2, 1.75, .25], '#6d9eaa', 'lens'))
    pieces.extend([([-.75, -4, -4.75], [1.5, .5, .5], BRASS),
                   ([-4.5, -4.25, -4.5], [.5, .5, 5], INK),
                   ([4, -4.25, -4.5], [.5, .5, 5], INK)])
    return pieces


ITEMS.extend([
    _creature('shoulder_moon_cat', 'Moon Cat', 'A quiet violet cat with soft idle glances.', 'moon_cat'),
    _creature('shoulder_ruby_dragon', 'Ruby Dragon', 'A pocket-sized dragon with warm scales.', 'ruby_dragon'),
    _creature('shoulder_dusk_crow', 'Dusk Crow', 'A little dusk crow perched beside you.', 'dusk_crow'),
    _accessory('face', 'spectacles', 'Round Spectacles', 'Thin dark frames with a brass bridge.', _glasses()),
    _accessory('face', 'goggles', 'Pilot Goggles', 'Small blue lenses and a dark strap.', _glasses(True)),
    _accessory('face', 'mask', 'Dusk Mask', 'A stitched cloth mask below the eyes.', [
        ([-3.5, -2.5, -4.75], [7, 2.5, .5], '#45485f', 'stitch'),
        ([-4.5, -2, -4.5], [.5, .5, 5], INK), ([4, -2, -4.5], [.5, .5, 5], INK)]),
    _accessory('face', 'visor', 'Aurora Visor', 'A slim blue visor with silver edges.', [
        ([-4, -4.75, -4.75], [8, .5, .5], '#bbc6cf'),
        ([-3.75, -4.25, -4.75], [7.5, 2, .5], '#638eaa', 'lens'),
        ([-4, -2.25, -4.75], [8, .25, .5], '#bbc6cf')]),
    _accessory('head', 'halo', 'Sun Halo', 'A fine golden ring floating above your head.', [
        ([-4, -10, -4], [8, .5, .5], BRASS), ([-4, -10, 3.5], [8, .5, .5], BRASS),
        ([-4, -10, -3.5], [.5, .5, 7], BRASS), ([3.5, -10, -3.5], [.5, .5, 7], BRASS)], floating=True),
    _accessory('head', 'horns', 'Ember Horns', 'Two compact dark horns with warm tips.', [
        ([-4.5, -9, -1], [1.5, 1.5, 2], '#493842'), ([3, -9, -1], [1.5, 1.5, 2], '#493842'),
        ([-4.75, -10.5, -.5], [1, 1.5, 1], '#c38561'), ([3.75, -10.5, -.5], [1, 1.5, 1], '#c38561')]),
    _accessory('head', 'crown', 'Floating Crown', 'A small brass crown with a turquoise jewel.', [
        ([-3, -10, -3], [6, .75, .5], BRASS, 'gem'), ([-3, -10, 2.5], [6, .75, .5], BRASS),
        ([-3, -10, -2.5], [.5, .75, 5], BRASS), ([2.5, -10, -2.5], [.5, .75, 5], BRASS),
        ([-3, -11, -3], [.75, 1, .5], BRASS), ([2.25, -11, -3], [.75, 1, .5], BRASS),
        ([-.5, -11.5, -3], [1, 1.5, .5], BRASS)], floating=True),
    _accessory('waist', 'belt', 'Traveller Belt', 'A narrow leather belt with a brass clasp.', [
        ([-4.25, 9.75, -2.5], [8.5, 1.25, .5], LEATHER), ([-4.25, 9.75, 2], [8.5, 1.25, .5], LEATHER),
        ([-4.5, 9.75, -2], [.5, 1.25, 4], LEATHER), ([4, 9.75, -2], [.5, 1.25, 4], LEATHER),
        ([-.75, 9.75, -2.75], [1.5, 1.25, .25], BRASS)]),
    _accessory('waist', 'pouch', 'Scout Pouch', 'A small stitched pouch at your hip.', [
        ([2, 9, -3.25], [2.5, 3, 1], LEATHER, 'stitch'), ([2, 8.75, -3.5], [2.5, 1, .5], '#a47a54'),
        ([2.75, 9.25, -3.75], [1, .5, .25], BRASS)]),
    _accessory('waist', 'sheath', 'Sword Sheath', 'A decorative sheathed blade; purely cosmetic.', [
        ([4.25, 8.5, .5], [1, 7, 1], '#494355', 'stitch'), ([4.25, 6.75, .5], [1, 1.75, 1], LEATHER),
        ([3.75, 8.25, .25], [2, .5, 1.5], BRASS)]),
    _accessory('hand', 'bracelet', 'Copper Bracelet', 'A small copper cuff on your right wrist.', [
        ([-7, 9, -2.5], [3, .75, .5], '#b98a70'), ([-6, 9, -2.75], [1, .75, .25], BRASS)]),
    _accessory('hand', 'glove', 'Ranger Glove', 'A light fingerless glove on your right hand.', [
        ([-7, 9.25, -2.5], [3, 2.5, .5], '#454b49', 'stitch'), ([-7, 8.75, -2.75], [3, .5, .5], LEATHER)]),
    _accessory('hand', 'gadget', 'Wrist Compass', 'A tiny instrument with a softly coloured dial.', [
        ([-7, 9, -2.5], [3, 1, .5], LEATHER), ([-6.75, 8.75, -3], [2.5, 1.5, .5], '#a5adb1', 'watch')]),
    _accessory('trail', 'footsteps', 'Soft Footsteps', 'Brief ground flecks while walking; no marks saved in the world.', [
        ([-2.5, 23.75, 4], [1.5, .25, 2], '#ad9c85'), ([1, 23.75, 7], [1.5, .25, 2], '#ad9c85')]),
    _accessory('trail', 'leaves', 'Falling Leaves', 'A few tiny leaf flecks while you walk.', [
        ([-2.5, 21, 4], [1, 1, .25], '#bf884d', 'leaf'), ([1, 22, 6], [1, 1, .25], '#7d9854', 'leaf'),
        ([-1, 23, 8], [1, 1, .25], '#a96c44', 'leaf')]),
])


def box_atlas_size(box):
    w, h, d = box["size"]
    px = box["px"]
    dimensions = ((2 * (w + d)) * px, (h + d) * px)
    if any(abs(value - round(value)) > 1e-6 for value in dimensions):
        raise ValueError("Cosmetic atlas dimensions must land on whole texels")
    return tuple(round(value) for value in dimensions)


def render_item(item):
    """Paint one item's PNG and fill in its box UVs. Returns (image, meta)."""
    boxes = item["boxes"]
    painted = item["_faces"]

    # Stack each box's atlas vertically. Width is shared so the PNG stays a
    # simple rectangle; a box's own atlas may be narrower than the sheet.
    sizes = [box_atlas_size(box) for box in boxes]
    placements = {}
    if "feathers" in item:
        # Compact shelves keep even detailed giant wings below old GPU limits.
        sheet_w = max(max(width for width, _ in sizes),
                      512 if item.get("separate_feathers") else 256)
        x = y = shelf_height = 0
        for index in sorted(range(len(sizes)), key=lambda i: -sizes[i][1]):
            width, height = sizes[index]
            if x + width > sheet_w:
                x = 0
                y += shelf_height + 2
                shelf_height = 0
            placements[index] = [x, y]
            x += width + 2
            shelf_height = max(shelf_height, height)
        sheet_h = y + shelf_height
    else:
        sheet_w = max(w for w, _ in sizes)
        sheet_h = sum(h for _, h in sizes) + 2 * (len(boxes) - 1)
        cursor = 0
        for index, (width, height) in enumerate(sizes):
            placements[index] = [0, cursor]
            cursor += height + 2
    sheet_w = max(4, (sheet_w + 3) // 4 * 4)
    sheet_h = max(4, (sheet_h + 3) // 4 * 4)
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))

    out_boxes = []
    for index, box in enumerate(boxes):
        box["uv"] = placements[index]
        rects = face_rects(box)
        tiles = painted[box["part"]]
        for face, rect in rects.items():
            if any(abs(value - round(value)) > 1e-6 for value in rect):
                raise ValueError("Every cosmetic face must land on whole texels")
            x, y, w, h = (round(value) for value in rect)
            tile = tiles[face]
            if tile.size != (w, h):
                tile = tile.resize((w, h), Image.Resampling.NEAREST)
            sheet.alpha_composite(tile, (x, y))
        out_boxes.append({
            "origin": [float(v) for v in box["origin"]],
            "size": [int(v) if float(v).is_integer() else float(v) for v in box["size"]],
            "px": int(box["px"]),
            "uv": [int(box["uv"][0]), int(box["uv"][1])],
            "mirror": bool(box.get("mirror", False)),
            "motion": box.get("motion", "none"),
            "pivot": box.get("pivot", [0, 0, 0]),
            **({"faces": box["faces"]} if "faces" in box else {}),
            **({"feather": box["feather"]} if "feather" in box else {}),
        })
    return sheet, out_boxes


def generated_items():
    from gen_store_collection import butterfly_aura, fire_aura, math_aura
    return [*ITEMS, butterfly_aura(), fire_aura(), math_aura()]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store-collection", action="store_true")
    parser.add_argument("--celestial", action="store_true")
    parser.add_argument("--slot", choices=tuple(ANCHORS),
                        help="regenerate one bundled slot, retaining the other generated assets")
    args = parser.parse_args()
    if args.store_collection:
        from gen_store_collection import generate
        generate(celestial_only=args.celestial)
        return
    os.makedirs(LAUNCHER_DIR, exist_ok=True)
    os.makedirs(MOD_TEXTURE_DIR, exist_ok=True)
    os.makedirs(MOD_CATALOG_DIR, exist_ok=True)

    catalog = {"version": 1, "anchors": ANCHORS, "items": []}
    retained = {}
    if args.slot:
        with open(os.path.join(LAUNCHER_DIR, "catalog.json"), encoding="utf-8") as source:
            retained = {item["id"]: item for item in json.load(source)["items"]}
    from gen_store_collection import glow_texture
    glow_keys = {"aura_butterfly": "morpho-orbit", "aura_fire-aura": "fire-aura", "aura_math": "math"}
    for item in generated_items():
        if args.slot and item["slot"] != args.slot:
            catalog["items"].append(retained[item["id"]])
            continue
        image, boxes = render_item(item)
        name = item["id"] + ".png"
        for folder in (LAUNCHER_DIR, MOD_TEXTURE_DIR):
            image.save(os.path.join(folder, name), optimize=True)
        entry = {
            "id": item["id"],
            "slot": item["slot"],
            "name": item["name"],
            "blurb": item["blurb"],
            "texture": name,
            "tex_w": image.width,
            "tex_h": image.height,
            "boxes": boxes,
            **({"feathers": item["feathers"]} if "feathers" in item else {}),
            **({"wing_flare": item["wing_flare"]} if "wing_flare" in item else {}),
            **({"separate_feathers": True} if item.get("separate_feathers") else {}),
        }
        glow = glow_texture(image, glow_keys.get(item["id"]))
        if glow is not None:
            glow_name = name
            if glow is not image:
                glow_name = item["id"] + "_glow.png"
                for folder in (LAUNCHER_DIR, MOD_TEXTURE_DIR):
                    glow.save(os.path.join(folder, glow_name), optimize=True)
            entry["emissive_texture"] = glow_name
        for field in ("orbital_burst", "head_gather"):
            if item.get(field):
                entry[field] = True
        if item.get("_flat"):
            flat_image, flat_boxes = render_item(item["_flat"])
            flat_name = item["id"] + "_flat.png"
            for folder in (LAUNCHER_DIR, MOD_TEXTURE_DIR):
                flat_image.save(os.path.join(folder, flat_name), optimize=True)
            entry["flat"] = dict(id=item["id"], slot=item["slot"], name=item["name"],
                                 texture=flat_name, tex_w=flat_image.width, tex_h=flat_image.height,
                                 boxes=flat_boxes, wing_flare=True)
        catalog["items"].append(entry)

    text = json.dumps(catalog, indent=2) + "\n"
    for folder in (LAUNCHER_DIR, MOD_CATALOG_DIR):
        with open(os.path.join(folder, "catalog.json"), "w", encoding="utf-8") as fh:
            fh.write(text)
    print(f"generated {len(catalog['items'])} cosmetics -> {LAUNCHER_DIR}")
    print(f"mirrored bundle -> {MOD_TEXTURE_DIR}")


if __name__ == "__main__":
    main()
