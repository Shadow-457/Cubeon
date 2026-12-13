"""Original owner Store collection, built with the existing cosmetic atlas tools.

Called by gen_cosmetics.py --store-collection. Outputs stay in ignored cosmetics/;
normal bundled-art builds never regenerate or publish this collection.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import random

from PIL import Image, ImageDraw, ImageChops, ImageFilter, ImageFont
import gen_cosmetics as art

ROOT = Path(art.ROOT)


def material(size, color, face, motif=None):
    """Paint at native atlas resolution: bevels, directional grain and details."""
    width, height = size
    image = Image.new("RGBA", size)
    pixels = image.load()
    directional = {"front": .03, "back": -.13, "left": -.08, "right": -.03,
                   "top": .19, "bottom": -.23}[face]
    for y in range(height):
        for x in range(width):
            grain = ((x*17+y*23+(x//3)*11) % 13-6)/650
            light = directional + .07*(1-y/max(1,height-1)) + grain
            if x == 0 or y == height-1:
                light -= .15
            if y == 0 or (x == 1 and width > 5):
                light += .17
            pixels[x,y] = art.shade(color,light)
    d = ImageDraw.Draw(image)
    if motif == "stitch" and width>5 and height>5:
        for x in range(3,width-2,4):
            for y in (2,height-3):
                d.line((x,y,x+1,y),fill=art.shade(color,.35))
    elif motif == "leather" and width>12 and height>12:
        for x,y in ((width//3,height//3),(width*2//3,height*2//3)):
            d.line((x,y,min(width-1,x+3),y),fill=art.shade(color,.06))
    elif motif == "scale":
        for y in range(2,height,5):
            for x in range(1+(y//5%2)*3,width,6):
                d.line([(x,y),(x+2,y+2),(x+4,y)],fill=art.shade(color,-.08),width=1)
                d.line([(x+1,y),(x+3,y)],fill=art.shade(color,.09),width=1)
    elif motif == "metal":
        if width>24 and height>24:
            d.line((width//3,3,width//3+width//4,3),fill=art.shade(color,.13))
    elif motif == "gem" and min(width,height)>4:
        cx,cy=width//2,height//2
        d.polygon([(cx,1),(width-2,cy),(cx,height-2),(1,cy)],fill=art.shade(color,.25))
        d.polygon([(cx,2),(cx,cy),(2,cy)],fill=art.shade(color,.65))
        d.line((cx,cy,cx,height-2),fill=art.shade(color,-.3))
    elif motif == "eye" and face=="front" and min(width,height)>=4:
        d.rectangle((1,1,width-2,height-2),fill='#11161c')
        d.rectangle((2,max(1,height-3),max(2,width-3),height-2),fill=art.C(color))
        d.rectangle((2,1,min(width-2,3),min(height-2,2)),fill='#fff9e6')
    elif motif == "badge" and face=="front":
        cx,cy=width//2,height//2
        d.polygon([(cx,cy-3),(cx+3,cy-1),(cx+3,cy+2),(cx,cy+4),(cx-3,cy+2),(cx-3,cy-1)],fill='#dfebe1')
        d.line([(cx-3,cy-1),(cx,cy+1),(cx+3,cy-1)],fill='#52785c')
        d.line((cx,cy+1,cx,cy+4),fill='#52785c')
    return image


class Model:
    def __init__(self, slot, key, name, description):
        self.slot, self.key, self.name, self.description = slot, key, name, description
        self.pieces, self.rigs = [], []
        self.mesh_boxes, self.mesh_faces = [], []

    def box(self, origin, size, color, motif=None, motion="none", pivot=(0, 0, 0), mirror=False):
        size=[max(.125,round(value*8)/8) for value in size]
        self.pieces.append((list(origin), size, color, *([motif] if motif else [])))
        self.rigs.append(dict(motion=motion, pivot=list(pivot), mirror=mirror))

    def tube(self, points, thickness, color, motion="none", pivot=(0,0,0), motif="metal"):
        used=set()
        for start,end in zip(points,points[1:]):
            steps=max(1,math.ceil(math.dist(start,end)/(thickness*.8)))
            for i in range(steps+1):
                centre=tuple(round((a+(b-a)*i/steps)*8)/8 for a,b in zip(start,end))
                if centre in used:continue
                used.add(centre)
                self.box([v-thickness/2 for v in centre],[thickness]*3,color,motif,motion=motion,pivot=pivot)

    def mesh(self, image, origin, px=8, depth=.25, motion="none", pivot=(0,0,0), flip=False):
        for x,y,w,h,visible in art.wing_rectangles(image,limit=32):
            face=image.crop((x,y,x+w,y+h))
            if flip:face=face.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            side=max(1,round(depth*px))
            edge=lambda rect,size:face.crop(rect).resize(size,Image.Resampling.NEAREST)
            self.mesh_faces.append(art.faces(face,face.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                edge((w-1,0,w,h),(side,h)),edge((0,0,1,h),(side,h)),
                edge((0,0,w,1),(w,side)),edge((0,h-1,w,h),(w,side))))
            self.mesh_boxes.append(dict(origin=[origin[0]-(x+w)/px if flip else origin[0]+x/px,
                origin[1]+y/px,origin[2]],size=[w/px,h/px,depth],px=px,
                part=len(self.mesh_faces)-1,motion=motion,pivot=list(pivot),
                faces=[{"left":"right","right":"left"}.get(side,side) for side in visible] if flip else visible))

    def panel(self, image, origin, px=16, depth=.125, motion="none", pivot=(0,0,0), flip=False):
        # Small butterfly wings use the existing two-sided cutout approach.
        # Alpha supplies the silhouette; splitting every texel creates needless faces.
        w,h=image.size
        if flip:image=image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        side=max(1,round(depth*px))
        blank=lambda size:Image.new('RGBA',size)
        self.mesh_faces.append(art.faces(image,image.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
            blank((side,h)),blank((side,h)),blank((w,side)),blank((w,side))))
        self.mesh_boxes.append(dict(origin=[origin[0]-w/px if flip else origin[0],origin[1],origin[2]],
            size=[w/px,h/px,depth],px=px,part=len(self.mesh_faces)-1,
            faces=["front","back"],motion=motion,pivot=list(pivot)))

    def slab(self, mask, y, color, thickness=.5, unit=.25, motif=None, offset=(0,0)):
        image=Image.new('RGBA',mask.size);image.putalpha(mask)
        for x,z,w,d in art.silhouette_rectangles(image):
            self.box(((x-mask.width/2)*unit+offset[0],y,(z-mask.height/2)*unit+offset[1]),
                     (w*unit,thickness,d*unit),color,motif)

    def item(self):
        item = art._accessory(self.slot, self.key, self.name, self.description, self.pieces)
        for box, rig, piece in zip(item["boxes"], self.rigs, self.pieces):
            box.update(rig)
            box["px"]=8
            w,h,d=(round(size*8) for size in box["size"])
            color=piece[2]
            motif=piece[3] if len(piece)>3 else None
            item["_faces"][box["part"]]={face:material(size,color,face,motif) for face,size in
                (("front",(w,h)),("back",(w,h)),("left",(d,h)),("right",(d,h)),("top",(w,d)),("bottom",(w,d)))}
        # Reuse compact atlas shelves for detailed headwear and companions.
        start=len(item["_faces"])
        item["boxes"].extend({**box,"part":box["part"]+start} for box in self.mesh_boxes)
        item["_faces"].extend(self.mesh_faces)
        item["feathers"] = []
        return item


WINGS = [
    ("ivory-tide", "Ivory Tide Wings", "feather", '#dfe5ed', '#8eafc1', '#f6dfba'),
    ("midnight-raven", "Midnight Raven Wings", "raven", '#263544', '#5c7888', '#91bbbe'),
    ("canyon-wyvern", "Canyon Wyvern Wings", "wyvern", '#9a5949', '#453946', '#e8b36b'),
    ("cloud-fan", "Cloud Fan Wings", "fan", '#e9ecdf', '#b2c7aa', '#d1af62'),
    ("sunlace-monarch", "Sunlace Monarch Wings", "monarch", '#e7a45c', '#383d4d', '#fff0bf'),
    ("obsidian-seraph", "Obsidian Seraph Wings", "seraph", '#414855', '#c0a97c', '#d7ece5'),
    ("ember-circuit", "Ember Circuit Wings", "mecha", '#8e465b', '#d6b77d', '#9ed4d2'),
    ("moonframe-bat", "Moonframe Bat Wings", "bat", '#465d79', '#cedce2', '#abd4cd'),
    ("amethyst-fae", "Amethyst Fae Wings", "fae", '#aa7ebb', '#534766', '#e9d1ac'),
    ("copper-wyvern", "Copper Wyvern Wings", "wyvern", '#d0a265', '#66537a', '#f4dcb0'),
    ("glacial-morpho", "Glacial Morpho Wings", "morpho", '#649fbe', '#303f65', '#d5f1e4'),
    ("solar-imp", "Solar Imp Wings", "imp", '#d8804b', '#715040', '#f4df99'),
    ("orchid-drake", "Orchid Drake Wings", "drake", '#8b74a7', '#303e50', '#b8dfbd'),
    ("clockwork-kestrel", "Clockwork Kestrel Wings", "clockwork", '#ada27c', '#574f50', '#b8d8da'),
    ("sakura-bough", "Sakura Bough Wings", "floral", '#a18b68', '#5c4c56', '#efb7c6'),
    ("crimson-archfiend", "Crimson Archfiend Wings", "archfiend", '#3c394b', '#b76472', '#e3a877'),
]


def wings():
    output=[]
    for key,name,style,base,trim,glow in WINGS:
        if style in ("feather","raven","fan","seraph","mecha"):
            layers,guides=feather_layers(style,base,trim,glow)
        elif style in ("monarch","morpho","fae"):
            layers,guides=butterfly_layers(style,base,trim,glow)
        elif style=="floral":
            layers,guides=flower_layers()
        else:
            layers,guides=membrane_layers(style,base,trim,glow)
        boxes,painted=[],[]
        # One model unit is six source texels. Separate volumes have their own
        # depth, curvature and feather bone; ribs sit proud of the membranes.
        px=6
        feathers=[]
        for start,end,width,curve,curl in guides:
            feathers.append(dict(start=[1+start[0]/px,-7+start[1]/px],
                end=[1+end[0]/px,-7+end[1]/px],width=width/px,curve=curve/px,curl=curl,tilt=.025))
        for index,(front,guide,depth,offset) in enumerate(layers):
            for x,y,w,h,visible in art.wing_rectangles(front,limit=36,strip=24):
                face=front.crop((x,y,x+w,y+h))
                edge=lambda rect,size:face.crop(rect).resize(size,Image.Resampling.NEAREST)
                painted.append(art.faces(face,face.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                    edge((w-1,0,w,h),(depth,h)),edge((0,0,1,h),(depth,h)),
                    edge((0,0,w,1),(w,depth)),edge((0,h-1,w,h),(w,depth))))
                boxes.append(dict(origin=[1+x/px,-7+y/px,2.5+offset],size=[w/px,h/px,depth/px],px=px,
                    part=len(painted)-1,mirror=True,faces=visible,motion="wing",pivot=[1,3,2.5],
                    **({"feather":guide} if guide>=0 else {})))
        output.append(dict(id=key,slot="back",name=name,
            blurb="Original "+name.lower()+" with sculpted layers, painted surfaces and responsive wing strokes.",
            boxes=boxes,_faces=painted,feathers=feathers,wing_flare=True,separate_feathers=True))
    return output


def tinted_feather(start,end,width,curve,ramp,seed,edge=None):
    # Preserve the proven feather painter's vane grain; shape/placement is new.
    image=art._wing_feather(start,end,width,curve,seed,molten=False,joined=True)
    palette=[art.C(color) for color in art.WING_PALETTE]
    colors={color for count,color in image.getcolors(image.width*image.height) if color[3]}
    lookup={color:art.C(ramp[min(range(len(palette)),key=lambda i:sum((color[c]-palette[i][c])**2 for c in range(3)))]) for color in colors}
    pixels=image.load()
    for y in range(image.height):
        for x in range(image.width):
            if pixels[x,y][3]:pixels[x,y]=lookup[pixels[x,y]]
    if edge:
        mask=image.getchannel('A')
        rim=ImageChops.subtract(mask,mask.filter(ImageFilter.MinFilter(3)))
        image.paste(art.C(edge),(0,0),rim)
    return art._feather_mesh_art(image)


def feather_layers(style,base,trim,glow):
    white=['#606e79','#7b8992','#93a1ab','#a6b5bd','#bdcbd2','#cdd9dd','#dce5e7','#e7eceb','#f0f1eb','#fffaf0','#ffffff']
    raven=['#080d13','#0d151f','#15202a','#1b2a34','#233742','#2d424c','#354e57','#415c65','#506b71','#71888d','#9aacad']
    gold=['#151720','#24232c','#32313b','#40404b','#51515c','#64646d','#787a80','#929398','#aaa8a2','#c4bdac','#ece0ba']
    mech=['#28131e','#402330','#633243','#8a4056','#aa5165','#bc6573','#d18784','#dfb095','#e7c69d','#f4dfac','#fff3d0']
    pearl=['#7c747a','#9b8f91','#aca1a0','#c3b6ae','#d8c9b9','#e8dacc',
           '#eee5da','#f9eee0','#fff5e8','#fffaf1','#ffffff']
    ramp=pearl if style=='celestial' else white if style in ('feather','fan') else raven if style=='raven' else gold if style=='seraph' else mech
    primaries=[((12,60),(53,166),16,-9),((17,56),(83,158),17,-13),((21,50),(111,136),17,-15),
               ((25,44),(139,108),16,-12),((29,39),(153,77),15,-10),((31,35),(150,43),14,-7),
               ((30,32),(126,13),13,-5)]
    if style=='fan':
        primaries=[((15,57),(64,146),17,-8),((19,51),(103,132),16,-10),((23,45),(134,105),17,-9),
                   ((26,40),(151,76),15,-7),((28,35),(142,40),14,-5),((26,30),(115,10),13,-5)]
    if style=='raven':
        primaries=[(s,(e[0],min(173,e[1]+7)),w-2,c-3) for s,e,w,c in primaries]
    if style=='mecha':
        primaries=[((20,52),(66,134),11,-2),((23,43),(104,101),12,-2),
                   ((27,34),(140,66),10,-1),((27,28),(114,8),10,0)]
    coverts=[((7,56),(39,104),12,-4),((11,47),(62,85),13,-5),((15,38),(80,55),12,-4),((19,30),(79,23),11,-3)]
    guides=[];layers=[]
    for i,(s,e,w,c) in enumerate(primaries+coverts):
        edge='#ffd78a' if style=='celestial' else '#ffd864' if style=='seraph' else '#d4ab68' if style=='mecha' else None
        image=tinted_feather(s,e,w,c,ramp,i,edge)
        guides.append((s,e,w,c,2.8+i*.23 if i<len(primaries) else .6+i*.12))
        # Coverts genuinely overlap the primary roots, leaving tips independent.
        offset=(i*.08 if i<len(primaries) else 1.25+(i-len(primaries))*.2)
        layers.append((image,i,3 if style=='mecha' else 2,offset))
    root=Image.new('RGBA',art.WING_SIZE)
    d=ImageDraw.Draw(root)
    color='#ffdf9c' if style=='celestial' else '#e0e5e4' if style in ('feather','fan') else '#23323c' if style=='raven' else '#cdb36d' if style=='seraph' else '#c79d66'
    d.polygon([(2,47),(10,32),(20,24),(33,31),(31,46),(20,63),(5,65)],fill=art.C(art.shade(color,-.25)),outline=art.C(color),width=2)
    d.polygon([(7,45),(15,34),(23,30),(29,35),(22,48),(12,57)],fill=art.C(color))
    d.line([(8,45),(18,36),(25,35)],fill=art.C(art.shade(color,.4)),width=2)
    if style in ('celestial','seraph','mecha'):
        d.polygon([(13,44),(20,37),(25,44),(20,52)],fill=art.C(glow))
        d.line([(15,44),(20,40),(22,44)],fill='#fff6cb',width=1)
    layers.append((root,-1,5,2.25))
    return layers,guides


def celestial_panel(item, art_tile, light, origin, px, *, horizontal=False, feather=None, fill=None):
    """Pack aligned base and glow faces with room for the light beyond the silhouette."""
    # Leave an extra two model units around every silhouette for the soft falloff.
    pad = px * 2
    x0, y0, x1, y1 = art_tile.getchannel("A").getbbox()
    bounds = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    base = art_tile.crop(bounds)
    source = light.crop(bounds)
    broad = source.filter(ImageFilter.GaussianBlur(px * .58)).point(lambda a: round(a * .58))
    narrow = source.filter(ImageFilter.GaussianBlur(px * .23)).point(lambda a: round(a * .94))
    glow = Image.new("RGBA", base.size, "#ffc365")
    glow.putalpha(broad)
    if fill is not None:
        glow.alpha_composite(fill.crop(bounds))
    inner = Image.new("RGBA", base.size, "#fff3d5")
    inner.putalpha(ImageChops.lighter(narrow, source))
    glow.alpha_composite(inner)

    def tiles(image):
        blank = Image.new("RGBA", (1, 1))
        if horizontal:
            return art.faces(blank, blank, blank, blank, image,
                             image.transpose(Image.Transpose.FLIP_TOP_BOTTOM))
        return art.faces(image, image.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                         blank, blank, blank, blank)

    width, height = base.width / px, base.height / px
    thickness = 1 / px
    x, y, z = origin
    x += bounds[0] / px
    if horizontal:
        z += bounds[1] / px
        size, faces = (width, thickness, height), ["top", "bottom"]
    else:
        y += bounds[1] / px
        size, faces = (width, height, thickness), ["front", "back"]
    is_wing = item["slot"] == "back"
    box = dict(origin=[x, y, z], size=list(size), px=px, faces=faces,
               part=len(item["_faces"]), mirror=is_wing, motion="wing" if is_wing else "float",
               pivot=[2, 2, 2.25] if is_wing else [0, 0, 0])
    if feather is not None:
        box["feather"] = feather
    item["boxes"].append(box)
    item["_faces"].append(tiles(base))
    item["_glow_faces"].append(tiles(glow))


def seraph_feather_fill(image):
    """Light the inner vanes while retaining the painted grain and gold edging."""
    fill = Image.blend(image, Image.new("RGBA", image.size, "#fff2d9"), .24)
    alpha = Image.new("L", (image.width, 1))
    edge_start, edge_end = 38, 136
    strength = []
    for x in range(image.width):
        t = min(1, max(0, (x - edge_start) / (edge_end - edge_start)))
        strength.append(round(216 - 112 * t * t * (3 - 2 * t)))
    alpha.putdata(strength)
    fill.putalpha(ImageChops.multiply(image.getchannel("A"), alpha.resize(image.size)))
    return fill


def celestial():
    def model(slot, key, name, blurb):
        return dict(id=key, slot=slot, name=name, blurb=blurb,
                    boxes=[], feathers=[], _faces=[], _glow_faces=[], soft_glow=True)

    halo = model("head", "seraph-halo", "Seraph Halo",
                 "Two floating ivory rings edged in warm gold, with little starlights above the brow.")
    # A narrow upper ring floats over a wider lower ring. Lit side profiles keep
    # the halo legible at eye level, where the horizontal rings flatten.
    for y, radius, width in ((-11.6, 52, 8), (-12.075, 46, 4)):
        image = Image.new("RGBA", (120, 120))
        mask = Image.new("L", image.size)
        draw = ImageDraw.Draw(image)
        ellipse = (60 - radius, 60 - radius, 60 + radius, 60 + radius)
        draw.ellipse(ellipse, outline="#bc843b", width=width)
        draw.ellipse(tuple(v + (1 if i < 2 else -1) for i, v in enumerate(ellipse)),
                     outline="#ffe5a0", width=max(2, width - 2))
        draw.ellipse(tuple(v + (2 if i < 2 else -2) for i, v in enumerate(ellipse)),
                     outline="#fffaf0", width=max(1, width // 3))
        ImageDraw.Draw(mask).ellipse(ellipse, outline=235, width=width)
        celestial_panel(halo, image, mask, (-6, y, -6), 10, horizontal=True)
    for z in (-4.75, 4.55):
        image = Image.new("RGBA", (110, 32))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((9, 15, 101, 20), radius=3, fill="#c88b38")
        draw.line((12, 16, 98, 16), fill="#fff5dc", width=2)
        for x, top, radius in ((28, 10, 3), (55, 6, 4), (82, 10, 3)):
            draw.polygon(((x, top-radius), (x+radius, top), (x, top+radius), (x-radius, top)),
                         fill="#fff5da")
            draw.point((x, top), fill="#ffffff")
        celestial_panel(halo, image, image.getchannel("A"), (-5.5, -13.55, z), 10)
    halo["preview_pitch"] = 28

    star = model("head", "morningstar-halo", "Morningstar Halo",
                 "An ivory sunburst with fine gold filigree and a bright star above the head.")
    image = Image.new("RGBA", (160, 160))
    draw = ImageDraw.Draw(image)
    draw.ellipse((27, 27, 133, 133), outline="#bf8542", width=5)
    draw.ellipse((28, 28, 132, 132), outline="#fff4d7", width=2)
    for index in range(12):
        a = index * math.tau / 12
        def point(radius, offset=0):
            return (round(80 + math.sin(a) * radius + math.cos(a) * offset),
                    round(80 - math.cos(a) * radius + math.sin(a) * offset))
        reach = 71 if index % 3 == 0 else 64
        draw.polygon([point(49), point(56, 4), point(reach), point(56, -4)], fill="#ebbd69")
        draw.line((point(52), point(reach - 1)), fill="#fff6dc", width=2)
        x, y = point(77)
        draw.rectangle((x - 1, y - 1, x + 1, y + 1), fill="#fff9e8")
    celestial_panel(star, image, image.getchannel("A"), (-8, -17.5, 5.25), 10)
    star["preview_pitch"] = 6

    wing = model("back", "seraph-wings", "Seraph Wings",
                 "Layered white angel feathers with fine gold edges, pearl highlights and a soft amber glow.")
    layers, guides = feather_layers("celestial", "#fffaf0", "#ffd78a", "#fff3d3")
    px, root_x, root_y = 6, 1, -6.75
    for start, end, width, curve, curl in guides:
        wing["feathers"].append(dict(
            start=[root_x + start[0] / px, root_y + start[1] / px],
            end=[root_x + end[0] / px, root_y + end[1] / px],
            width=width / px, curve=curve / px, curl=curl / 3, tilt=.02))
    for image, guide, _, offset in layers:
        light = Image.new("L", image.size)
        light.putdata([0 if not a
                       else 255 if r > 232 and g > 187 and b < 169
                       else 190 if min(r, g, b) >= 228
                       else 115 if r >= 216 and g >= 202 and b >= 182
                       else 0 for r, g, b, a in image.getdata()])
        celestial_panel(wing, image, light, (root_x, root_y, 2.25 + offset), px,
                        feather=guide if guide >= 0 else None, fill=seraph_feather_fill(image))
    wing.update(wing_flare=True, separate_feathers=True)
    return [halo, star, wing]


def painted_mask(mask,base,trim,light,grain='membrane'):
    image=Image.new('RGBA',mask.size)
    pixels=image.load()
    for y in range(mask.height):
        for x in range(mask.width):
            if not mask.getpixel((x,y)):continue
            shade=.17*math.sin(x/34+y/28)+.055*math.sin(x*.9+y*.31)
            shade+=.13*(1-y/mask.height)
            color=art.shade(base,shade)
            if grain=='membrane' and (x+y*2)%17<2:color=art.shade(color,-.08)
            pixels[x,y]=color
    rim=ImageChops.subtract(mask,mask.filter(ImageFilter.MinFilter(5)))
    image.paste(art.C(trim),(0,0),rim)
    return image


def membrane_layers(style,base,trim,glow):
    # Raised elbow/finger bones and lobes bent in depth. Scallops bow inward
    # between fingers, instead of a filled triangular badge.
    profiles={
        'bat':[(10,72),(43,28),(100,12),(150,47),(126,91),(88,130),(40,153)],
        'wyvern':[(8,68),(34,23),(82,3),(150,36),(134,91),(104,140),(52,166)],
        'drake':[(8,75),(32,35),(105,13),(154,50),(142,110),(86,157),(38,147)],
        'imp':[(8,72),(44,35),(110,19),(154,64),(125,111),(78,153),(32,142)],
        'archfiend':[(8,75),(29,25),(93,5),(146,23),(153,94),(100,156),(48,172)],
        'clockwork':[(8,74),(35,34),(111,12),(149,48),(122,107),(78,152),(35,128)],
    }
    points=profiles[style];root=(10,74);elbow=points[2]
    if style=='archfiend':base,trim,glow='#27101c','#d82432','#ff6953'
    if style=='wyvern':base,trim,glow=('#c87636','#663c58','#ffc06b') if base[1] in 'dD' else ('#6e2427','#382226','#ed9561')
    if style=='bat':base,trim,glow='#172131','#e1e6e5','#c7e1e1'
    if style=='drake':base,trim,glow='#6545a4','#18152d','#aa81e8'
    if style=='imp':base,trim,glow='#ee8229','#933927','#ffe084'
    if style=='clockwork':base,trim,glow='#ae8545','#49372d','#efd99a'
    layers=[];guides=[]
    for i in range(3,len(points)-1):
        a,b=points[i],points[i+1]
        # Curved inner lobe forms the ragged membrane edge.
        midpoint=((a[0]+b[0])/2*.79+root[0]*.21,(a[1]+b[1])/2*.79+root[1]*.21)
        mask=Image.new('L',art.WING_SIZE)
        d=ImageDraw.Draw(mask)
        d.polygon([root,elbow,a,midpoint,b],fill=255)
        membrane=painted_mask(mask,base,art.shade(trim,-.2),glow)
        # Fine creases fan from each finger. No baked drop shadows are needed.
        p=ImageDraw.Draw(membrane)
        for amount in (.22,.42,.63,.8):
            ex=a[0]+(b[0]-a[0])*amount;ey=a[1]+(b[1]-a[1])*amount
            p.line([(root[0]+5,root[1]),(round(ex*.77+root[0]*.23),round(ey*.77+root[1]*.23))],fill=art.C(art.shade(base,-.17)),width=1)
        layers.append((art._feather_mesh_art(membrane),0,2,.2+i*.04))
    ribs=Image.new('RGBA',art.WING_SIZE);p=ImageDraw.Draw(ribs)
    paths=[[root,points[1],elbow,points[3]],*[ [root,points[2],point] for point in points[4:]]]
    for path in paths:
        p.line(path,fill=art.C(art.shade(trim,-.25)),width=7)
        p.line([(x-1,y-1) for x,y in path],fill=art.C(trim),width=4)
        p.line([(x-2,y-2) for x,y in path],fill=art.C(glow),width=1)
    for x,y in (points[1],elbow):
        p.polygon([(x-5,y+3),(x-3,y-6),(x+5,y-14),(x+4,y+1)],fill=art.C(trim),outline=art.C(glow))
    # Shoulder cuff / hinge is a separate thick volume.
    p.polygon([(2,64),(12,54),(26,60),(27,77),(13,91),(3,81)],fill=art.C(art.shade(trim,-.18)),outline=art.C(glow),width=2)
    if style=='clockwork':
        for x,y in ((18,71),(44,51),(103,35)):
            p.ellipse((x-8,y-8,x+8,y+8),fill='#42352c',outline='#e2ba67',width=2)
            p.rectangle((x-2,y-2,x+2,y+2),fill='#ffe7a5')
            for dx,dy in ((-10,0),(8,0),(0,-10),(0,8)):
                p.rectangle((x+dx,y+dy,x+dx+3,y+dy+3),fill='#bda15d')
    # One continuous skin-and-bone rig keeps membrane seams attached through
    # rest curvature, flapping and the larger N flare.
    guides=[(root,(150,95),65,0,1.6)]
    layers.append((art._feather_mesh_art(ribs),0,6,.45))
    return layers,guides


def butterfly_layers(style,base,trim,glow):
    if style=='morpho':base,trim,glow='#179cdb','#102447','#a2edff'
    elif style=='monarch':base,trim,glow='#f0a62a','#35231e','#fff1c9'
    else:base,trim,glow='#a22fe2','#5e158b','#f6b9ff'
    top=[(7,80),(26,34),(80,6),(144,14),(154,46),(137,83),(88,103),(14,96)]
    bottom=[(15,98),(84,100),(133,108),(143,137),(113,168),(55,156),(17,128)]
    if style=='fae':
        top=[(7,83),(21,52),(91,9),(149,0),(122,49),(153,70),(111,97),(14,98)]
        bottom=[(17,98),(79,104),(143,116),(111,133),(75,172),(37,144),(17,121)]
    layers=[];guides=[]
    for i,polygon in enumerate((top,bottom)):
        mask=Image.new('L',art.WING_SIZE);ImageDraw.Draw(mask).polygon(polygon,fill=255)
        im=painted_mask(mask,base,trim,glow,grain='silk');d=ImageDraw.Draw(im)
        root=(9,90)
        for endpoint in polygon[2:-1]:
            d.line([root,endpoint],fill=art.C(trim),width=4)
            d.line([(root[0]+3,root[1]-1),(endpoint[0]-3,endpoint[1]+1)],fill=art.C(art.shade(base,.28)),width=1)
        # Native pixel scales, clustered highlights and crisp white edge spots.
        pixels=im.load()
        for y in range(im.height):
            for x in range(im.width):
                if not pixels[x,y][3]:continue
                if (x*13+y*7)%37<2 and 18<x<140:
                    pixels[x,y]=art.shade(pixels[x,y],.24)
        inset=mask.filter(ImageFilter.MinFilter(13))
        rim=ImageChops.subtract(mask,inset)
        for x,y in polygon[2:-1]:
            for dx,dy in ((-5,5),(-8,9),(-12,12)):
                xx,yy=x+dx,y+dy
                if 0<=xx<160 and 0<=yy<176 and rim.getpixel((xx,yy)):
                    d.rectangle((xx-1,yy-1,xx+1,yy+1),fill=art.C(glow))
        endpoint=(136,43) if i==0 else (107,159)
        guides.append((root,endpoint,28,0,2.75 if i==0 else 3.75))
        layers.append((im,i,2,i*.4))
    # A raised inner frame and two light catchers give the silk lobes depth.
    root=Image.new('RGBA',art.WING_SIZE);d=ImageDraw.Draw(root)
    d.polygon([(3,78),(12,66),(25,77),(23,105),(10,118),(3,108)],fill=art.C(trim),outline=art.C(glow),width=1)
    d.line([(9,76),(14,88),(10,110)],fill=art.C(art.shade(base,.55)),width=3)
    layers.append((root,-1,5,1.1))
    return layers,guides


def flower_layers():
    bark=Image.new('RGBA',art.WING_SIZE);d=ImageDraw.Draw(bark)
    paths=[[(6,89),(33,51),(71,20),(128,11)],[(13,82),(55,61),(104,40),(153,31)],
           [(16,88),(65,94),(112,73),(153,57)],[(17,91),(48,130),(101,149),(134,157)]]
    for path in paths:
        d.line(path,fill='#4a2928',width=8)
        d.line([(x-1,y-1) for x,y in path],fill='#9e6852',width=4)
        d.line([(x-2,y-2) for x,y in path],fill='#cf9771',width=1)
    blossoms=Image.new('RGBA',art.WING_SIZE);p=ImageDraw.Draw(blossoms)
    for i,path in enumerate(paths):
        for j,(x,y) in enumerate(path[1:]):
            for ox,oy in ((0,0),(-12,6),(9,-9)):
                cx,cy=x+ox,y+oy
                p.polygon([(cx-9,cy+3),(cx-2,cy-6),(cx+4,cy-5),(cx,cy+6)],fill='#48734e')
                for dx,dy in ((-5,-1),(2,-2),(-1,-6),(-1,3)):
                    p.rectangle((cx+dx,cy+dy,cx+dx+4,cy+dy+4),fill='#e88cbb',outline='#f9c8db')
                p.rectangle((cx-1,cy-1,cx+1,cy+1),fill='#ffedb4')
    guide=((10,88),(136,83),28,0,1.5)
    return [(art._feather_mesh_art(bark),0,5,.2),(art._feather_mesh_art(blossoms),0,3,.6)],[guide]


def butterfly_wing():
    wing=Image.new('RGBA',(28,40))
    mask=Image.new('L',wing.size)
    d=ImageDraw.Draw(mask)
    d.polygon([(1,20),(6,8),(16,2),(26,1),(27,10),(24,20),(15,24),(1,23)],fill=255)
    d.polygon([(1,24),(18,24),(27,30),(23,39),(11,37),(2,30)],fill=255)
    wing=painted_mask(mask,'#188dd2','#152b4a','#b1f3ff',grain='silk')
    d=ImageDraw.Draw(wing)
    d.line([(2,23),(22,6)],fill='#164a82',width=1)
    d.line([(2,23),(24,16)],fill='#36b7e9',width=1)
    d.line([(2,25),(21,33)],fill='#103860',width=1)
    d.rectangle((21,7,22,8),fill='#a4edff');d.rectangle((20,34,21,35),fill='#93e8ff')
    return wing


def butterfly_aura():
    aura=Model("aura","butterfly","Celestial Butterfly Aura",
        "Eight luminous blue butterflies spiral around your whole body, with gentle wing beats from your shoulders to your ankles.")
    wing=butterfly_wing()
    for i,cy in enumerate((-7,-2,3,7,11,15,19,23)):
        angle=i*2.39996
        radius=9.5+(i%3)*.5
        cx=round(math.cos(angle)*radius*4)/4
        cz=round(math.sin(angle)*radius*4)/4
        aura.box((cx-.125,cy-.875,cz-.125),(.25,1.75,.375),'#172640',motion="orbit",pivot=(cx,cy,cz))
        for flip,motion in ((False,"orbit_wing_right"),(True,"orbit_wing_left")):
            aura.panel(wing,(cx,cy-1.25,cz),px=16,depth=.125,motion=motion,pivot=(cx,cy,cz),flip=flip)
        for side in (-1,1):
            aura.box((cx+side*.25,cy-1.25,cz),(.125,.5,.125),'#385f7d',motion="orbit",pivot=(cx,cy,cz))
    return aura.item()


MATH_GLYPH_FALLBACKS = {
    "∑": ("#######", ".#....#", "..#....", "...#...", "..#....", ".#....#", "#######"),
    "∂": (".###.", "....#", "....#", ".####", "#...#", "#...#", ".###."),
}


def math_glyph(symbol, font):
    # Enchant particles use an 8×8 white pixel sprite. Fill the missing math
    # symbols in the same grid as our bundled Minecraftia letters and digits.
    rows = MATH_GLYPH_FALLBACKS.get(symbol)
    if rows:
        glyph = Image.frombytes("L", (len(rows[0]), len(rows)),
                                bytes(255 if pixel == "#" else 0 for row in rows for pixel in row))
    else:
        left, top, right, bottom = font.getbbox(symbol)
        bitmap = Image.new("1", (right - left, bottom - top))
        ImageDraw.Draw(bitmap).text((-left, -top), symbol, font=font, fill=1)
        glyph = bitmap.crop(bitmap.getbbox()).convert("L")
    mask = Image.new("L", (8, 8))
    mask.paste(glyph, ((mask.width - glyph.width) // 2, (mask.height - glyph.height) // 2))
    image = Image.new("RGBA", mask.size, "white")
    image.putalpha(mask)
    return image


MATH_AURA_GLYPHS = 108


def math_aura():
    aura = Model("aura", "math", "Math Aura",
        "A loose cloud of tiny glowing digits and symbols drifts around you, then gathers in a halo above your head every minute.")
    font = ImageFont.truetype(str(ROOT / "assets/fonts/Minecraftia-Regular.ttf"), 8)
    glyphs = {symbol: math_glyph(symbol, font) for symbol in "πθφƒFεΣΔ∫∞√∑±0123456789≠∂ωλδµ≈≤≥×÷"}
    randomizer = random.Random(417)
    symbols = list(glyphs)
    while len(symbols) < MATH_AURA_GLYPHS:
        symbols.append(randomizer.choice(sorted(glyphs)))
    randomizer.shuffle(symbols)
    pivots = []
    for symbol in symbols:
        # Every glyph draws its own azimuth, distance and height; no radius or
        # height track is shared with a neighbour, so the cloud never resolves
        # into bands, rings or columns around the player.
        for _ in range(16):
            angle = randomizer.uniform(0, math.tau)
            radius = randomizer.uniform(10.5, 18.5)
            x = round(radius * math.cos(angle), 4)
            z = round(radius * math.sin(angle), 4)
            y = round(randomizer.uniform(-11.5, 21.5), 4)
            if all(math.dist((x, y, z), other) >= 2.4 for other in pivots):
                break
        pivots.append((x, y, z))
        # Enchant-style sprites stay small enough to read as drifting particles.
        texels = randomizer.choice((20, 24, 24, 16))
        glyph = glyphs[symbol].resize((texels, texels), Image.Resampling.NEAREST)
        half = texels / 32
        aura.panel(glyph, (x - half, y - half, z - .0625), motion="orbit", pivot=(x, y, z))
    return {**aura.item(), "orbital_burst": True, "head_gather": True}


def _hex_rgba(col):
    return (int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16), 255)


def _flame_sprite(size, seed=0):
    """Pixel-art rising flame particle sprite (transparent background)."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mid = (size - 1) / 2.0
    for y in range(size):
        t = 1.0 - (y / max(1, size - 1))  # 0 at bottom, 1 at top
        sway = math.sin(t * 4.5 + seed) * (size * 0.12)
        half_w = max(0.6, (size * 0.42) * math.sin(max(0.05, t) * math.pi * 0.85) * (1.0 - 0.35 * t))
        for x in range(size):
            dx = abs(x - (mid + sway))
            if dx <= half_w:
                core = dx / max(0.5, half_w)
                if t < 0.35 and core < 0.45:
                    col = '#fff6cc'
                elif t < 0.55 and core < 0.7:
                    col = '#ffbe2e'
                elif core < 0.85:
                    col = '#ff6a14'
                else:
                    col = '#d42608'
                img.putpixel((x, y), _hex_rgba(col))
    return img


def _ember_sprite(size=6, hot=True):
    """Pixel-art glowing ember spark."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mid = (size - 1) / 2.0
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - mid, y - mid)
            if d <= size * 0.25:
                img.putpixel((x, y), _hex_rgba('#fff6cc' if hot else '#ffe57f'))
            elif d <= size * 0.45:
                img.putpixel((x, y), _hex_rgba('#ff941a' if hot else '#e0310c'))
    return img


def fire_aura():
    aura = Model("aura", "fire-aura", "Blazing Fire Aura",
        "Swirling flame particles, rising fire wisps and glowing ember sparks dance around your body.")
    flame_lg = _flame_sprite(12, seed=0.4)
    flame_md = _flame_sprite(10, seed=1.9)
    flame_sm = _flame_sprite(8, seed=3.1)
    ember_hot = _ember_sprite(6, hot=True)
    ember_dim = _ember_sprite(5, hot=False)

    # 36 swirling flame & ember particles arranged in rising helical streams.
    for i in range(36):
        t = i / 35.0
        ang = i * 0.72 + (i % 3) * (math.tau / 3)
        rad = 12.5 + 3.2 * math.sin(t * math.pi * 2.0 + i)
        y = 22.0 - t * 26.0 + math.sin(i * 1.7) * 1.4
        x = math.cos(ang) * rad
        z = math.sin(ang) * rad
        piv = (round(x * 0.85, 3), round(y, 3), round(z * 0.85, 3))
        if i % 4 == 0:
            sprite, px = flame_lg, 12
        elif i % 4 == 1:
            sprite, px = flame_md, 10
        elif i % 4 == 2:
            sprite, px = flame_sm, 8
        else:
            sprite, px = (ember_hot if i % 8 == 3 else ember_dim), (6 if i % 8 == 3 else 5)
        half = px / 32.0
        aura.panel(sprite, (round(x - half, 3), round(y - half, 3), round(z - 0.0625, 3)),
                   px=px, depth=0.125, motion="orbit", pivot=piv, flip=(i % 2 == 1))

    # 8 high rising ember sparks near the shoulders & head.
    for k in range(8):
        ang = k * (math.tau / 8) + 0.3
        rad = 10.5 + (k % 2) * 2.0
        x = math.cos(ang) * rad
        z = math.sin(ang) * rad
        y = -4.0 - (k % 3) * 2.2
        sprite = ember_hot if k % 2 == 0 else ember_dim
        px = 6 if k % 2 == 0 else 5
        half = px / 32.0
        aura.panel(sprite, (round(x - half, 3), round(y - half, 3), round(z - 0.0625, 3)),
                   px=px, depth=0.125, motion="orbit", pivot=(round(x, 3), round(y, 3), round(z, 3)))

    item = aura.item()
    item["orbital_burst"] = True
    return item


def headwear():
    output=[]
    halo=Model("head","sunward-halo","Sunward Halo","A substantial floating gold halo with ivory bevels, chamfered corners and a warm polished interior.")
    for y,thickness,color in ((-11.5,.75,'#e7bb35'),(-11.625,.25,'#fff3c2'),(-10.875,.25,'#b37b24')):
        for origin,size in (((-4.5,y,-5.5),(9,thickness,.75)),((-4.5,y,4.75),(9,thickness,.75)),
                            ((-5.5,y,-4.5),(.75,thickness,9)),((4.75,y,-4.5),(.75,thickness,9))):
            halo.box(origin,size,color,"metal",motion="float")
        for x in (-5.25,4.25):
            for z in (-5.25,4.25):
                halo.box((x,y,z),(1,thickness,1),color,"metal",motion="float")
    output.append(halo.item())

    sun=Model("head","dawnflare-halo","Dawnflare Halo","A tall open sunwheel with an amber core and stepped golden rays hovering behind your head.")
    points=[]
    for i in range(17):
        angle=i*math.tau/16
        points.append((round(math.cos(angle)*5*4)/4,-13.5+round(math.sin(angle)*5*4)/4,2.5))
    sun.tube(points,.625,'#e4be3f',motion="float")
    for i in range(12):
        angle=i*math.tau/12
        root=(math.cos(angle)*5,-13.5+math.sin(angle)*5,2.5)
        end=(math.cos(angle)*6.75,-13.5+math.sin(angle)*6.75,2.5)
        sun.tube([root,end],.5,'#fff0a8',motion="float")
    output.append(sun.item())

    from gen_headwear import tidal_crown
    output.append(tidal_crown())

    wreath=Model("head","morpho-orbit","Morpho Orbit Halo","Three shaped blue morpho butterflies circle at different heights, with bright silk lobes and independent wing beats.")
    wing=butterfly_wing()
    for i,angle in enumerate((.2,2.3,4.4)):
        cx=round(math.cos(angle)*6*4)/4
        cz=round(math.sin(angle)*6*4)/4
        cy=-12.5+(i%2)*1.25
        wreath.box((cx-.125,cy-1,cz-.125),(.25,1.75,.375),'#172640',motion="orbit")
        for flip,motion in ((False,"orbit_wing_right"),(True,"orbit_wing_left")):
            wreath.mesh(wing,(cx,cy-1.25,cz),px=16,depth=.125,motion=motion,pivot=(cx,cy,cz),flip=flip)
        for side in (-1,1):
            wreath.tube([(cx,cy-.75,cz),(cx+side*.375,cy-1.25,cz)],.125,'#385f7d',motion="orbit",motif=None)
    output.append(wreath.item())

    # Real layered feather textures in miniature, retaining the head attachment.
    layers,_=feather_layers('feather','#eef5ef','#a0b2bc','#ffffff')
    boxes,painted=[],[]
    for index,(source,guide,depth,offset) in enumerate(layers):
        image=source.resize((48,52),Image.Resampling.NEAREST)
        for x,y,w,h,visible in art.wing_rectangles(image,limit=20):
            tile=image.crop((x,y,x+w,y+h))
            edge=lambda rect,size:tile.crop(rect).resize(size,Image.Resampling.NEAREST)
            painted.append(art.faces(tile,tile.transpose(Image.Transpose.FLIP_LEFT_RIGHT),edge((w-1,0,w,h),(2,h)),
                edge((0,0,1,h),(2,h)),edge((0,0,w,1),(w,2)),edge((0,h-1,w,h),(w,2))))
            boxes.append(dict(origin=[4+x/8,-9+y/8,offset*.25],size=[w/8,h/8,.25],px=8,
                part=len(painted)-1,mirror=True,faces=visible,motion="wing",pivot=[4,-5.5,.25]))
    output.append(dict(id='cloudlet-headwings',slot='head',name='Cloudlet Head Wings',
        blurb='A pair of layered ivory feather fins with softly moving tips, worn beside your head.',
        boxes=boxes,_faces=painted,feathers=[],wing_flare=False))

    from gen_headwear import cap
    output.extend([
        cap("trailhead-cap", "Trailhead Cap", '#a93d39', '#ded9cb'),
        cap("starlit-cat-cap", "Starlit Cat Cap", '#7875b6', '#c0c8ed', True),
    ])

    sprite=Model("head","zephyr-sprite","Zephyr Sprite","A floating storm spirit with a chamfered face, expressive amber eyes and curling wind ribbons around a tapered cloud core.")
    body=(-10,-3,0);head=(-10,-7,0)
    for origin,size,color in (((-11.5,-7,-1.25),(3,2.75,2.5),'#95afd0'),
                              ((-11.75,-4.25,-1.5),(3.5,1.5,3),'#b3c5dc'),
                              ((-11.25,-2.75,-1),(2.5,1,2),'#8babc7'),
                              ((-10.875,-1.75,-.625),(1.75,.75,1.25),'#c1dbe5'),
                              ((-10.5,-1,-.375),(1,.75,.75),'#daeceb')):
        sprite.box(origin,size,color,motion="hover_body",pivot=body)
    sprite.box((-11.75,-10.75,-1.75),(3.5,3.5,3.5),'#7287b2',motion="hover_head",pivot=head)
    sprite.box((-12,-10.25,-1.5),(4,2.5,3),'#91a3c4',motion="hover_head",pivot=head)
    sprite.box((-11.5,-11,-1.5),(3,.5,3),'#bdcadd',motion="hover_head",pivot=head)
    face=Image.new('RGBA',(32,28));d=ImageDraw.Draw(face)
    d.rounded_rectangle((0,0,31,27),radius=3,fill='#879ac1')
    for x in (5,20):
        d.rectangle((x,10,x+6,16),fill='#24324f')
        d.rectangle((x+1,12,x+5,16),fill='#ead78e')
        d.rectangle((x+2,11,x+3,16),fill='#1b2642')
        d.point((x+1,12),fill='#fff8cf')
    d.line([(3,7),(12,10)],fill='#4f638c',width=3)
    d.line([(19,10),(28,7)],fill='#4f638c',width=3)
    d.line([(13,21),(16,20),(19,21)],fill='#d6e0e8',width=1)
    sprite.mesh(face,(-12,-10.75,-1.875),px=8,depth=.125,motion="hover_head",pivot=head)
    for i,(y,radius) in enumerate(((-9.75,3),(-6,3.5),(-3.5,3.25),(-.75,2.5))):
        angle=i*.9
        points=[]
        for j in range(11):
            a=angle+j*math.pi/8
            points.append((-10+round(math.cos(a)*radius*4)/4,y+round(math.sin(a)*.5*4)/4,round(math.sin(a)*radius*4)/4))
        sprite.tube(points,.25,'#e4f5ef',motion="aura",pivot=(-10,-5,0),motif=None)
    output.append(sprite.item())
    output.extend(themed_headwear())
    from cubeon.cosmetic_retirement import STORE_IDS
    return [item for item in output if "cubeon-" + item["id"].removeprefix("head_") not in STORE_IDS]


def bat_cowl():
    from gen_headwear import bat_cowl as build
    return build()


def spider_mask():
    from gen_headwear import spider_mask as build
    return build()


def themed_headwear():
    from gen_headwear import snowcap
    return [snowcap(), bat_cowl(), spider_mask()]


def pets():
    dragon=Model("shoulder","jade-cloud-dragon","Jade Cloud Dragon","A sculpted jade cloud dragon with a long curling spine, ivory antlers, copper fins, articulated paws and flowing whiskers.")
    body=(0,-5,3);head=(-8,-8,-1)
    spine=[(-7.5,-6,1),(-6,-8,2.5),(-3.5,-9.5,4.5),(-.5,-10.5,6),
           (2,-10,7.5),(4.25,-8.5,8),(6,-6.25,7.5),(7,-3.5,6.5),
           (7.5,-.5,5.5),(7.5,2,4.5),(7,4,3.5),(6.5,5.5,2.5)]
    for i,(x,y,z) in enumerate(spine):
        thickness=3 if i<6 else max(.75,3-(i-5)*.375)
        height=max(.75,thickness-.5)
        dragon.box((x-thickness/2,y-height/2,z-thickness/2),(thickness,height,thickness),
                   '#29896e' if i%2 else '#36a081',"scale",motion="hover_body",pivot=body)
        dragon.box((x-thickness*.375,y+height*.25,z-thickness*.375),
                   (thickness*.75,.375,thickness*.75),'#c6d7b4',"scale",motion="hover_body",pivot=body)
        dragon.box((x-.375,y-height/2-.75,z-.25),(.75,.875,1),'#c18a54',"metal",motion="hover_body",pivot=body)
        if i in (2,4,6,8):
            dragon.box((x-.25,y-height/2-1.125,z-.125),(.5,.375,.75),'#f1d3a1',motion="hover_body",pivot=body)
    # Sculpted cheek, brow and snout volumes rather than a two-box cube pet.
    dragon.box((-10.25,-11.5,-3),(4.5,3.5,4.5),'#318c72',"scale",motion="hover_head",pivot=head)
    dragon.box((-10,-11.875,-2.25),(4,.5,3.5),'#4fb293',"scale",motion="hover_head",pivot=head)
    dragon.box((-9.75,-9.5,-5.5),(3.5,1.625,3),'#c1ce9e',"scale",motion="hover_head",pivot=head)
    dragon.box((-9.625,-7.875,-5.375),(3.25,.875,3.25),'#82aa82',"scale",motion="hover_head",pivot=head)
    dragon.box((-9.5,-8,-5.625),(3,.25,.25),'#254b41',motion="hover_head",pivot=head)
    for x in (-10.125,-6.875):
        dragon.box((x,-10.5,-3.25),(1,1,.375),'#e8c15c',"eye",motion="hover_head",pivot=head)
        dragon.box((x-.125,-11,-3.375),(1.25,.5,.5),'#22674f',motion="hover_head",pivot=head)
        dragon.box((x+.125,-8.25,-5.25),(.25,.5,.25),'#ffecd0',motion="hover_head",pivot=head)
    for x in (-9.5,-7):
        dragon.tube([(x,-11,0),(x,-12.25,.5),(x+.5,-13,1.5),(x+.75,-13.25,2.5)],.625,'#e4d3ad',motion="hover_head",pivot=head)
        dragon.tube([(x,-12.25,.5),(x-.625,-12.5,1.375)],.5,'#eee1bf',motion="hover_head",pivot=head)
    for side in (-1,1):
        x=-8+side*2.5
        dragon.tube([(x,-8.75,-4),(x+side*1.5,-9,-4.25),(x+side*2.5,-9.75,-3.75),
                     (x+side*3,-10.5,-3.25)],.375,'#f1e3c5',motion="hover_head",pivot=head,motif=None)
        dragon.box((x-.25,-9,.25),(.5,2,2),'#bf9159',"scale",motion="hover_head",pivot=head)
    # Two hooked feet and two smaller hind paws grip the upper back.
    for origin,delta in (((-6.5,-5,3),-1),((2,-8,6),1)):
        x,y,z=origin
        dragon.box((x,y,z),(1,2.5,1.25),'#39856d',"scale",motion="hover_body",pivot=body)
        dragon.box((x+delta*.5,y+2,z-.75),(1.5,.75,2),'#bad0a5',"scale",motion="hover_body",pivot=body)
        for toe in (0,.5,1):
            dragon.box((x+delta*.5+toe,y+2.25,z-1),(.25,.5,.5),'#f2d9b1',motion="hover_body",pivot=body)

    capsule=Model("shoulder","lantern-pilot","Lantern Pilot","A miniature ivory astronaut inside a sculpted open lantern pod with brass hinges, mint braces and a warm glowing beacon.")
    root=(-9.5,-1,0);head=(-9.5,-6.5,0)
    # Rounded pod caps keep the open cage small and light around the pilot.
    for y,color in ((-1,'#769e96'),(-10,'#5b827e')):
        mask=Image.new('L',(24,24));d=ImageDraw.Draw(mask)
        d.rounded_rectangle((1,1,22,22),radius=5,fill=255)
        capsule.slab(mask,y,color,thickness=.5,offset=(-9.5,0))
        rim=mask.copy();d=ImageDraw.Draw(rim)
        d.rounded_rectangle((3,3,20,20),radius=4,fill=0)
        capsule.slab(rim,y-.125,'#c7b37c',thickness=.25,offset=(-9.5,0))
    for x in (-12,-7.375):
        for z in (-1.875,1.5):
            capsule.box((x,-9.25,z),(.375,8.25,.375),'#abc4ae',"metal",motion="float")
            capsule.box((x-.125,-6.5,z-.125),(.625,1.125,.625),'#c9ac71',"metal",motion="float")
    capsule.box((-11.25,-9.25,2.125),(3.5,8.25,.25),'#344f58',"metal",motion="float")
    capsule.box((-10,-11.25,-.5),(1,1.5,1),'#d7be75',"gem",motion="float")
    capsule.box((-10.375,-11.625,-.875),(1.75,.375,1.75),'#eae0be',"metal",motion="float")
    # Helmet, recessed visor, raised rim and neck ring.
    capsule.box((-11,-8.875,-1.5),(3,2.5,3),'#e3ddc7',"metal",motion="hover_head",pivot=head)
    capsule.box((-10.875,-8.5,-1.75),(2.75,1.625,.25),'#243a4b',"metal",motion="hover_head",pivot=head)
    capsule.box((-10.5,-8,-1.875),(.5,.5,.125),'#8adcd0',"eye",motion="hover_head",pivot=head)
    capsule.box((-9.25,-8,-1.875),(.5,.5,.125),'#8adcd0',"eye",motion="hover_head",pivot=head)
    capsule.box((-10.375,-6.625,-.75),(1.75,.5,1.5),'#bba581',"metal",motion="hover_body",pivot=root)
    capsule.box((-10.625,-6.125,-1),(2.25,2.75,2),'#d5ccb5',"leather",motion="hover_body",pivot=root)
    capsule.box((-10.25,-5.875,-1.125),(1.5,1.75,.25),'#6c9a99',"metal",motion="hover_body",pivot=root)
    capsule.box((-10,-5.375,-1.375),(1,.625,.25),'#b7d8c5',"gem",motion="hover_body",pivot=root)
    for side in (-1,1):
        x=-9.5+side*1.5
        capsule.box((x-.375,-6.125,-.625),(.75,1.5,1.25),'#d9d4bb',"leather",motion="hover_body",pivot=root)
        capsule.box((x-.375,-4.875,-1),(.75,1,1),'#939f93',"metal",motion="hover_body",pivot=root)
        x=-10.5 if side<0 else -9.25
        capsule.box((x,-3.5,-.75),(1,1.75,1.5),'#c7c8b5',"leather",motion="hover_body",pivot=root)
        capsule.box((x-.125,-2,-1.25),(1.25,.75,2),'#667e83',"metal",motion="hover_body",pivot=root)
    return [dragon.item(),capsule.item()]


def paint_pet_face(model, image, key):
    """Replace the original seven companions' glossy faces with native pixels.

    Work inside existing UV rectangles so the supplied atlas, palette and model
    remain reusable. This can also repaint the owner recipes without rebuilding
    their meshes or touching unrelated textures.
    """
    colors = {
        "amber-honey-bee": '#f6a71b', "amethyst-moon-bunny": '#a66bf0',
        "emerald-pond-frog": '#41be52', "rose-petal-axolotl": '#fe9fc5',
        "ruby-ember-fox": '#da4a2b', "sapphire-scarf-penguin": '#2e65da',
        "sunny-pocket-chick": '#ffd33b',
    }
    if key not in colors:
        return image
    tile = art.Tile(16)
    tile.r(0, 0, 16, 16, colors[key])
    ink = '#28252b'
    if key == 'sapphire-scarf-penguin':
        # One stepped face mask, rather than two cartoon eyeballs.
        tile.r(2, 3, 12, 12, '#e7e7de')
        tile.r(6, 0, 4, 6, colors[key])
        for x in (4, 10):
            tile.r(x, 7, 2, 3, ink)
    elif key == 'ruby-ember-fox':
        tile.r(0, 10, 16, 6, '#e4d7b6')
        tile.r(1, 9, 3, 2, '#e4d7b6'); tile.r(12, 9, 3, 2, '#e4d7b6')
        for x in (3, 11):
            tile.r(x, 7, 2, 2, ink)
            tile.hline(x, 6, 2, '#9c3a24')
    elif key == 'rose-petal-axolotl':
        for x in (2, 12):
            tile.r(x, 7, 2, 2, '#44303b')
        tile.hline(6, 12, 4, '#a65c76')
    elif key == 'emerald-pond-frog':
        tile.r(0, 9, 16, 7, '#b9d48d')
        tile.hline(2, 10, 12, '#28683b')
    else:
        for x in (3, 11):
            tile.r(x, 7, 2, 3 if key == 'amethyst-moon-bunny' else 2, ink)
        if key == 'amber-honey-bee':
            tile.hline(7, 12, 2, '#83531c')
    heads = [box for box in model['boxes'] if box.get('motion', '').endswith('head')]
    head = max(heads, key=lambda box: box['size'][0] * box['size'][1])
    x, y, width, height = (round(value) for value in art.face_rects(head)['front'])
    image = image.copy()
    image.paste(tile.im.resize((width, height), Image.Resampling.NEAREST), (x, y))
    return image


def footwear():
    shoe=Model("feet","harbor-high-tops","Harbor High Tops","Sculpted ruby and ivory high tops with padded collars, raised tongues, copper eyelets, crossed laces and layered rubber soles.")
    for side,x in (("left_leg",0),("right_leg",-4)):
        shoe.box((x-.125,23.5,-2.875),(4.25,.5,5.75),'#303138',"metal",motion=side)
        shoe.box((x-.125,22.875,-2.875),(4.25,.625,5.75),'#eee5d6',"metal",motion=side)
        shoe.box((x,21.5,-2.625),(4,1.375,5.25),'#9b3941',"leather",motion=side)
        shoe.box((x+.125,20.75,-3.125),(3.75,1.5,1.25),'#f2eee1',"leather",motion=side)
        shoe.box((x+.25,18.5,-2.375),(3.5,3.25,.5),'#ad4750',"leather",motion=side)
        shoe.box((x+.25,18.5,1.875),(3.5,3.25,.5),'#85353e',"leather",motion=side)
        for dx in (0,3.5):
            shoe.box((x+dx,18.5,-1.875),(.5,3.25,3.75),'#a8424c',"leather",motion=side)
        shoe.box((x+.75,18.25,-2.625),(2.5,3.5,.5),'#eee8d5',"leather",motion=side)
        shoe.box((x-.125,18.375,-2.375),(4.25,.625,.75),'#e9dfce',"leather",motion=side)
        shoe.box((x-.125,18.375,1.625),(4.25,.625,.75),'#d8ccbb',"leather",motion=side)
        for y in (19.375,20.125,20.875):
            for dx in (.5,3):
                shoe.box((x+dx,y,-2.875),(.5,.375,.25),'#c49c63',"metal",motion=side)
            shoe.tube([(x+.875,y,-3),(x+3.125,y+.5,-3)],.25,'#fff9e8',motion=side,motif=None)
            shoe.tube([(x+3.125,y,-3),(x+.875,y+.5,-3)],.25,'#d9d1bf',motion=side,motif=None)
        outer=x-.25 if side=='right_leg' else x+4
        shoe.box((outer,20.125,-.5),(.25,1.25,1.25),'#eadbc1',"badge",motion=side)
        for z in (-2,0,2):
            shoe.box((x-.25,23.25,z),(4.5,.25,.25),'#c9c2b4',motion=side)
    return [shoe.item()]


def generate(folder=None, *, celestial_only=False):
    folder=Path(folder) if folder else ROOT/"cosmetics"
    items=celestial()
    if not celestial_only:
        items += [*wings(),*pets(),*headwear(),*footwear(),fire_aura(),math_aura()]
    for item in items:
        directory=folder/{"back":"wings","shoulder":"pets","head":"head","feet":"feet","aura":"auras"}[item["slot"]]
        if item["slot"] != "aura":
            directory = directory / "collection"
        directory.mkdir(parents=True,exist_ok=True)
        key=item["id"].removeprefix(item["slot"]+"_")
        texture=key+".png"
        image,boxes=art.render_item(item)
        if item['slot'] == 'shoulder':
            image=paint_pet_face(dict(boxes=boxes), image, key)
        image.save(directory/texture,optimize=True)
        model=dict(slot=item["slot"],texture=texture,tex_w=image.width,tex_h=image.height,
                   boxes=boxes,feathers=item.get("feathers",[]),wing_flare=item.get("wing_flare",False),
                   separate_feathers=item.get("separate_feathers",False))
        for field in ("orbital_burst", "head_gather"):
            if item.get(field):
                model[field] = True
        from cubeon.cosmetic_packages import normalize_pet_attachment, normalize_wing_attachment
        model=normalize_wing_attachment(model)
        if item["slot"] == "shoulder":
            model=normalize_pet_attachment(dict(model, id="cubeon-"+key))
            model.pop("id", None)
        if item.get("soft_glow"):
            glow, _ = art.render_item({**item, "_faces": item["_glow_faces"]})
            model["soft_glow"] = True
        else:
            glow=glow_texture(image,key)
        if glow is not None:
            glow_name = texture
            if glow is not image:
                glow_name = key + "_glow.png"
                glow.save(directory / glow_name, optimize=True)
            model["emissive_texture"] = glow_name
        recipe=dict(id="cubeon-"+key,name=item["name"],description=item["blurb"],model=model)
        if "preview_pitch" in item:
            recipe["preview_pitch"] = item["preview_pitch"]
        (directory/(key+".json")).write_text(json.dumps(recipe,indent=2)+"\n")
    print(f"Generated {len(items)} original cosmetics in {folder}. Validate and publish with publish-cosmetics.sh.")
    return items


def glow_texture(image,key):
    if key == "math":
        return image
    modes={"ivory-tide":"white","cloud-fan":"white","cloudlet-headwings":"white",
           "obsidian-seraph":"gold","amethyst-fae":"violet","glacial-morpho":"blue",
           "crimson-archfiend":"red","sunward-halo":"gold","dawnflare-halo":"gold",
           "tidal-crown":"cyan","morpho-orbit":"blue","fire-aura":"fire","zephyr-sprite":"spirit",
           "lantern-pilot":"beacon","jade-cloud-dragon":"beacon","midnight-cowl":"lenses",
           "crimson-web-mask":"lenses"}
    mode=modes.get(key)
    if mode is None:return None
    result=Image.new('RGBA',image.size)
    pixels=result.load()
    for y in range(image.height):
        for x in range(image.width):
            r,g,b,a=image.getpixel((x,y))
            selected=(mode=='white' and min(r,g,b)>235 or
                      mode=='gold' and r>200 and g>170 and 90<b<225 or
                      mode=='violet' and r>180 and b>235 and g>70 or
                      mode=='blue' and b>215 and g>180 and r>90 or
                      mode=='red' and r>185 and g<120 and b<135 or
                      mode=='cyan' and g>165 and b>150 and r<g*.9 or
                      mode=='fire' and r>205 and g>85 and b<225 or
                      mode=='lenses' and min(r,g,b)>205 or
                      mode=='spirit' and (min(r,g,b)>205 or r>215 and g>180 and b<175) or
                      mode=='beacon' and (r>215 and 165<g<225 and b<150 or g>190 and b>175 and r<170))
            if a and selected:
                pixels[x,y]=(r,g,b,255)
    return result if result.getbbox() else None


if __name__=="__main__":
    generate()
