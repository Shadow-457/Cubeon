"""Retained, black frosted chrome without live backdrop filters."""
import asyncio
import logging
import math
import threading
import time

import flet as ft
import flet.canvas as cv

from cubeon import motion, thread_safe_ui, version_art

BAR_HEIGHT = 44
BAR_WIDTH = 56
SIDEBAR_WIDTH = 64

HORIZONTAL_EDGES = ("top", "bottom")
SNAP = ft.Animation(0, motion.EASE)
PANE_START = ft.Offset(0, 0.025, transform_hit_tests=True)
PANE_REST = ft.Offset(0, 0, transform_hit_tests=True)


def position_pane(control, active, *, animate):
    """Slide the selected body with a paint transform that follows hit testing."""
    control.animate_offset = motion.BASE if active and animate and motion.transforms() else SNAP
    control.offset = PANE_REST if active else PANE_START


def _place_band(control, edge, thickness, insets):
    for side, offset in insets.items():
        setattr(control, side, None if side == _OPPOSITE[edge] else offset)
    horizontal = edge in HORIZONTAL_EDGES
    control.width = None if horizontal else thickness
    control.height = thickness if horizontal else None


_OPPOSITE = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}


class LauncherLayout:
    """Position retained chrome around the content, with the title bar outermost."""

    def __init__(self, bar, rail, content, *, bar_art, rail_art,
                 orient_bar, orient_rail, slider, positions, viewport):
        self.bar = ft.Container(bar, data="launcher-bar")
        self.rail = ft.Container(rail, data="launcher-sidebar")
        self.content = ft.Container(content, data="launcher-content")
        self.bar_art, self.rail_art = bar_art, rail_art
        self.orient_bar, self.orient_rail = orient_bar, orient_rail
        self.slider = slider
        self.viewport = viewport
        self.control = ft.Stack([self.bar, self.rail, self.content], fit=ft.StackFit.EXPAND,
                                expand=True, data="launcher-shell")
        self.control._shell_only = True
        self.place(positions)

    def place(self, positions):
        bar_edge, rail_edge = positions["top_bar"], positions["sidebar"]
        bar_horizontal = bar_edge in HORIZONTAL_EDGES
        rail_horizontal = rail_edge in HORIZONTAL_EDGES
        bar_thickness = BAR_HEIGHT if bar_horizontal else BAR_WIDTH
        gutter = dict.fromkeys(_OPPOSITE, 0)
        _place_band(self.bar, bar_edge, bar_thickness, gutter)
        gutter[bar_edge] = bar_thickness
        _place_band(self.rail, rail_edge, SIDEBAR_WIDTH, gutter)

        for artwork, edge, insets in (
            (self.bar_art, bar_edge, dict.fromkeys(_OPPOSITE, 0)),
            (self.rail_art, rail_edge, gutter),
        ):
            # Crop the same window-sized image at this band's screen position.
            for near, far in (("left", "right"), ("top", "bottom")):
                setattr(artwork, near, None if edge == far else -insets[near])
                setattr(artwork, far, -insets[far] if edge == far else None)

        self.rail_edge = rail_edge
        self.bar_edge = bar_edge
        self.rail_cross_inset = sum(gutter[side] for side in (
            ("left", "right") if rail_horizontal else ("top", "bottom")))
        gutter[rail_edge] += SIDEBAR_WIDTH
        for edge, offset in gutter.items():
            setattr(self.content, edge, offset)
        self.orient_bar(bar_horizontal)
        self.orient_rail(rail_horizontal)
        self.resize(*self.viewport)

    def content_size(self):
        width, height = self.viewport
        return (max(1, width - self.content.left - self.content.right),
                max(1, height - self.content.top - self.content.bottom))

    def resize(self, width, height):
        self.viewport = width, height
        rail_length = (width if self.rail_edge in HORIZONTAL_EDGES else height) - self.rail_cross_inset
        return self.slider.resize(max(1, rail_length), edge=self.rail_edge)


class NavSlider:
    """Use a paint transform to move the accent marker along the rail."""

    ANIMATION = ft.Animation(120, motion.EASE)
    MARKER_LENGTH = 22
    START, END = 24, 12

    def __init__(self, keys, length, accent, *, tile_width=48, tile_height=44,
                 gap=6, footer_extra=0):
        self.indices = {key: index for index, key in enumerate(keys)}
        self.tile_width, self.tile_height = tile_width, tile_height
        self.gap, self.footer_extra, self.scroll_offset = gap, footer_extra, 0
        self.key = next(iter(self.indices))
        self.edge, self.length = None, 0
        self.marker = ft.Container(
            bgcolor=accent, border_radius=2, ignore_interactions=True,
            offset=ft.Offset(0, 0, transform_hit_tests=False),
            animate_offset=self.ANIMATION, data="nav-marker",
        )
        # One noninteractive native viewport supplies the paint boundary.
        self.paint_area = ft.Container(ft.Stack([self.marker]))
        self.layer = ft.Container(
            ft.ListView([self.paint_area], padding=0, spacing=0),
            left=0, top=0, right=0, bottom=0, ignore_interactions=True,
            data="nav-marker-layer",
        )
        self.resize(length, edge="left")

    def select(self, key, *, animate=True):
        with thread_safe_ui.TREE_LOCK:
            self.key = key
            horizontal = self.edge in HORIZONTAL_EDGES
            tile = self.tile_width if horizontal else self.tile_height
            inset = (tile - self.MARKER_LENGTH) / 2
            settings_start = self.length - self.END - tile - self.footer_extra
            index = self.indices.get(key)
            if key == "settings":
                position, shown = settings_start + inset, True
            elif index is not None:
                position = self.START + index * (tile + self.gap) + inset - self.scroll_offset
                shown = self.START <= position and position + self.MARKER_LENGTH <= settings_start - 8
            else:
                position, shown = 0, False
            along = position / self.MARKER_LENGTH
            x, y = (along, 0) if horizontal else (0, along)
            if (self.marker.offset.x, self.marker.offset.y, self.marker.opacity) == (x, y, int(shown)):
                return False
            self.marker.animate_offset = self.ANIMATION if animate and motion.transforms() else ft.Animation(0)
            self.marker.offset = ft.Offset(x, y, transform_hit_tests=False)
            self.marker.opacity = int(shown)
            return True

    def resize(self, length, *, edge):
        with thread_safe_ui.TREE_LOCK:
            if edge == self.edge and abs(length - self.length) < .5:
                return False
            self.edge, self.length = edge, length
            horizontal = edge in HORIZONTAL_EDGES
            self.paint_area.height = SIDEBAR_WIDTH if horizontal else length
            self.marker.width, self.marker.height = ((self.MARKER_LENGTH, 3) if horizontal
                                                     else (3, self.MARKER_LENGTH))
            self.marker.left = 5 if edge == "left" else 0 if horizontal else None
            self.marker.right = 5 if edge == "right" else None
            self.marker.top = 5 if edge == "top" else 0 if not horizontal else None
            self.marker.bottom = 5 if edge == "bottom" else None
            self.marker.animate_offset = ft.Animation(0)
            self.select(self.key, animate=False)
            return True

    def scroll(self, pixels):
        with thread_safe_ui.TREE_LOCK:
            if abs(pixels - self.scroll_offset) < .5:
                return False
            self.scroll_offset = pixels
            return self.select(self.key, animate=False)

    def reveal_origin(self, size):
        """Project the selected tile's center onto the adjacent pane edge."""
        width, height = size
        if not self.marker.opacity:
            return None
        offset = self.marker.offset
        if self.edge in HORIZONTAL_EDGES:
            x = min(width, max(0, (offset.x + 0.5) * self.MARKER_LENGTH))
            return x, 0 if self.edge == 'top' else height
        y = min(height, max(0, (offset.y + 0.5) * self.MARKER_LENGTH))
        return (0 if self.edge == 'left' else width), y


class TabEntryQueue:
    """Run tab preparation off the event loop, coalescing rapid navigation.

    One page-context worker finishes the current preparation, then takes the
    latest request. Prepared hidden tabs stay cached. The callback checks the
    generation before opening or refreshing a tab.
    """

    def __init__(self, page, prepare):
        self.page, self.prepare = page, prepare
        self._lock = threading.Lock()
        self._generation = 0
        self._pending = None
        self._running = False

    @property
    def deferred(self):
        # The page loop can close after construction in headless drivers and
        # during shutdown. Do not retain a stale startup-time loop decision.
        return thread_safe_ui.has_ui_loop(self.page)

    def is_current(self, generation):
        with self._lock:
            return generation == self._generation

    def request(self, key, *, idle_prepare=None):
        deferred = self.deferred
        with self._lock:
            # Hover must never displace a click or a queued entry refresh.
            if idle_prepare is not None and (self._running or not deferred):
                return
            self._generation += 1
            generation = self._generation
            if deferred:
                self._pending = key, generation, idle_prepare or self.prepare
                if self._running:
                    return
                self._running = True
        if not deferred:
            self.prepare(key, generation)
            return
        try:
            self.page.run_thread(self._work)
        except Exception:
            with self._lock:
                self._running = False
            raise

    def _work(self):
        while True:
            with self._lock:
                pending, self._pending = self._pending, None
                if pending is None:
                    self._running = False
                    return
            try:
                key, generation, prepare = pending
                prepare(key, generation)
            except Exception:
                logging.getLogger(__name__).exception('tab preparation failed: %s', pending[0])


@ft.control("Container")
class TabPane(ft.Container):
    """Keep shell diffs out of retained tab content.

    Navigation updates the parent Stack, which sends pane visibility without
    walking its library/transcript. Content owners repaint their own controls;
    the initial mount still serializes the complete tree.
    """

    def is_isolated(self):
        return thread_safe_ui.shell_update_active()


class PaneFade:
    """Fade a flat, input-transparent layer over the selected content."""

    START_OPACITY = 0.32

    def __init__(self, fill):
        self.shade = ft.Container(bgcolor=fill, ignore_interactions=True, visible=False)
        # Keep the native opacity widget mounted while the paint is parked.
        self.control = ft.Stack(
            [self.shade], fit=ft.StackFit.EXPAND, left=0, top=0, right=0, bottom=0,
            opacity=self.START_OPACITY, animate_opacity=SNAP,
        )

    def select(self, active, *, animate):
        show = active and animate
        self.shade.visible = show
        self.control.animate_opacity = motion.BASE if show else SNAP
        self.control.opacity = 0 if show else self.START_OPACITY


class RevealViewport:
    """Grow a native circular clip around the stationary tab body."""

    ANIMATION = ft.Animation(460, ft.AnimationCurve.EASE_IN_OUT)
    CLEAR = ft.Paint(color=ft.Colors.BLACK, blend_mode=ft.BlendMode.CLEAR)

    def __init__(self, body, fill):
        self.body = body
        body.left = body.top = 0
        body.width = body.height = 1
        # Each inner Stack overflows on one axis so the page keeps its full
        # bounds and its origin stays fixed while the circular clip grows.
        self.height_slot = ft.Container(
            ft.Stack([body], fit=ft.StackFit.EXPAND, clip_behavior=ft.ClipBehavior.NONE),
            left=0, right=0, height=1,
        )
        self.width_slot = ft.Container(
            self._centered(self.height_slot), top=0, bottom=0, width=1,
        )
        self.clip = ft.Container(
            self._centered(self.width_slot), width=0, height=0,
            bgcolor=fill, shape=ft.BoxShape.CIRCLE,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS, animate=SNAP,
        )
        self.control = self._centered(self.clip)
        self.control.left = self.control.top = 0
        self.control.width = self.control.height = 1
        self.canvas = cv.Canvas([], expand=True)
        self.cutout = ft.Container(
            self.canvas, left=0, top=0, width=1, height=1, ignore_interactions=True,
            scale=ft.Scale(scale=0, transform_hit_tests=False), animate_scale=SNAP,
        )

    @staticmethod
    def _centered(child):
        return ft.Stack([child], alignment=ft.Alignment.CENTER, clip_behavior=ft.ClipBehavior.NONE)

    def prepare(self, size, *, origin=None):
        """Position the viewport for `size` while keeping its clip closed."""
        width, height = size
        x, y = (width / 2, height / 2) if origin is None else origin
        radius = math.hypot(max(x, width - x), max(y, height - y)) + 3
        diameter = 2 * radius
        self.control.left, self.control.top = x - radius, y - radius
        self.body.left, self.body.top = radius - x, radius - y
        self.body.width, self.body.height = size
        self.control.width = self.control.height = diameter
        self.width_slot.width = self.height_slot.height = diameter
        self.clip.animate = SNAP
        self.clip.width = self.clip.height = 0
        return radius

    def open(self, size, *, origin=None, animate=False):
        radius = self.prepare(size, origin=origin)
        diameter = 2 * radius
        # Grow the circle's layout bounds so the stationary tab body is clipped
        # without being scaled: a native paint scale on this container would
        # shrink/zoom the whole page along with its mask.
        self.clip.animate = self.ANIMATION if animate else SNAP
        self.clip.width = self.clip.height = diameter
        return radius

    def erase(self, origin, radius):
        x, y = origin
        # Flutter scales the full disk. Cropping the unscaled canvas to the
        # viewport would leave straight edges along the reveal.
        self.cutout.left, self.cutout.top = x - radius, y - radius
        self.cutout.width = self.cutout.height = 2 * radius
        self.canvas.shapes = [cv.Circle(radius, radius, radius, paint=self.CLEAR)]
        self.cutout.animate_scale = self.ANIMATION
        # Flet 0.86 tweens only Scale.scale; per-axis factors jump to
        # their endpoint and make backward navigation lose its reveal.
        self.cutout.scale = ft.Scale(scale=1, transform_hit_tests=False)

    def park(self):
        self.clip.animate = SNAP
        self.clip.width = self.clip.height = 0
        self.canvas.shapes = []
        self.cutout.animate_scale = SNAP
        self.cutout.scale = ft.Scale(scale=0, transform_hit_tests=False)
        self.cutout.left = self.cutout.top = 0
        self.cutout.width = self.cutout.height = 1


class TabLayer:
    """Keep one pane in its fixed viewport and animate its entrance at paint time."""

    def __init__(self, pane=None, *, fill, slide=True, reveal=False, **layout):
        self.active = False
        self.pane = None
        self.slide = slide and not reveal
        self.fade = None if reveal else PaneFade(fill)
        # Empty Stacks pass hit tests through to the active pane. A full-size
        # Container can hit-test its decoration even without visible content.
        self.body = ft.Stack([], fit=ft.StackFit.EXPAND)
        if self.slide:
            position_pane(self.body, False, animate=False)
        self.viewport = RevealViewport(self.body, fill) if reveal else None
        layers = ([self.viewport.control, self.viewport.cutout] if reveal
                  else [self.body, self.fade.control])
        self.control = ft.Stack(layers, fit=ft.StackFit.EXPAND,
                                animate_opacity=SNAP if reveal else None, **layout)
        if pane is not None:
            self.mount(pane)

    def mount(self, pane):
        self.pane = pane
        self.body.controls.append(pane)

    def select(self, active, *, animate):
        if self.pane is None:
            return
        changed = active != self.active
        if changed:
            self.active = active
            if self.slide:
                position_pane(self.body, active, animate=animate)
            if self.fade is not None:
                self.fade.select(active, animate=animate)
        self.pane.visible = active


class TabReveal:
    """Keep both live panes stationary until the native reveal lands."""

    LAYER_OPACITY = 0.996  # Give CLEAR a local Flutter compositing layer.

    def __init__(self, page, on_finish):
        self.page = page
        self.on_finish = on_finish
        self.previous = self.incoming = None
        self.animation_control = None
        self.started = 0.0
        self.input_cover = ft.Container(
            bgcolor=ft.Colors.TRANSPARENT, left=0, top=0, right=0, bottom=0, visible=False,
        )

    def start(self, previous, incoming, origin, size, *, incoming_above):
        self.previous, self.incoming = previous, incoming
        self.started = time.monotonic()
        self.input_cover.visible = True
        # Flutter preserves the native tween in fixed Stack slots. Animate
        # the front pane only, revealing the destination through its mask.
        radius = incoming.viewport.open(size, origin=origin, animate=incoming_above)
        if incoming_above:
            self.animation_control = incoming.viewport.clip
        else:
            previous.control.opacity = self.LAYER_OPACITY
            previous.viewport.erase(origin, radius)
            self.animation_control = previous.viewport.cutout
        self.animation_control.on_animation_end = self._on_animation_end
        self.page.run_task(self._finish_if_pending, self.started)

    def finish(self):
        if self.incoming is None:
            return False
        self.previous.select(False, animate=False)
        self.previous.control.opacity = 1
        self.animation_control.on_animation_end = None
        self.previous.viewport.park()
        self.previous = self.incoming = None
        self.animation_control = None
        self.input_cover.visible = False
        return True

    async def _on_animation_end(self, event):
        ft.context.disable_auto_update()
        if event.data not in ('container', 'scale'):
            return
        with thread_safe_ui.TREE_LOCK:
            if (event.control is self.animation_control
                    and time.monotonic() - self.started >= RevealViewport.ANIMATION.duration / 1000 - 0.02):
                self.finish()
                self.on_finish()

    async def _finish_if_pending(self, started):
        # The desktop may need time to lay out a new pane before its tween
        # starts. Let the native completion settle it on the normal path.
        await asyncio.sleep(RevealViewport.ANIMATION.duration / 1000 + 0.8)
        with thread_safe_ui.TREE_LOCK:
            if self.started == started and self.finish():
                self.on_finish()


class ChromeBackdrop:
    CHROME_TINT = ft.LinearGradient(
        begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
        colors=['#ba000000', '#d4000000', '#e6000000'],
        stops=[0, .52, 1],
    )

    def __init__(self, version, width, height):
        self.source = version_art.key_art_blurred_src(version)
        self.width, self.height = width, height
        self.images = []

    def panel(self, content):
        artwork = ft.Image(
            src=self.source, width=self.width, height=self.height,
            left=0, top=0, fit=ft.BoxFit.COVER,
            cache_width=640, gapless_playback=True, filter_quality=ft.FilterQuality.LOW,
            exclude_from_semantics=True,
        )
        self.images.append(artwork)
        layers = [
            artwork,
            ft.Container(left=0, top=0, right=0, bottom=0,
                         gradient=self.CHROME_TINT, ignore_interactions=True),
            ft.Container(content, left=0, top=0, right=0, bottom=0),
        ]
        panel = ft.Container(
            ft.Stack(layers, fit=ft.StackFit.EXPAND),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )
        return panel, artwork

    CONTENT_TINT = ft.LinearGradient(
        begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
        colors=['#80000000', '#99000000', '#b3000000'],
        stops=[0, .52, 1],
    )

    def content_panel(self, content, *, left=0, top=0, tint=None):
        """Full-bleed blurred key art behind a tab, aligned with the chrome.

        `left`/`top` are the content area's origin in the window, so this image
        continues the title bar and sidebar artwork without a seam. The panel
        is registered like the chrome panels, so version changes and window
        resizes keep it in sync."""
        artwork = ft.Image(
            src=self.source, width=self.width, height=self.height,
            left=-left, top=-top, fit=ft.BoxFit.COVER,
            cache_width=640, gapless_playback=True, filter_quality=ft.FilterQuality.LOW,
            exclude_from_semantics=True, data="tab-backdrop",
        )
        self.images.append(artwork)
        layers = [
            artwork,
            ft.Container(left=0, top=0, right=0, bottom=0,
                         gradient=tint if tint is not None else self.CONTENT_TINT,
                         ignore_interactions=True),
            ft.Container(content, left=0, top=0, right=0, bottom=0),
        ]
        return ft.Container(ft.Stack(layers, fit=ft.StackFit.EXPAND),
                            clip_behavior=ft.ClipBehavior.HARD_EDGE, expand=True)

    def place_content(self, left, top):
        with thread_safe_ui.TREE_LOCK:
            for artwork in self.images:
                if artwork.data == "tab-backdrop" and (artwork.left, artwork.top) != (-left, -top):
                    artwork.left, artwork.top = -left, -top
                    thread_safe_ui.refresh(artwork)

    def set_version(self, version, *, frost=None):
        source = frost or version_art.key_art_blurred_src(version)
        if source == self.source:
            return
        with thread_safe_ui.TREE_LOCK:
            self.source = source
            for artwork in self.images:
                artwork.src = source
        for artwork in self.images:
            thread_safe_ui.refresh(artwork)

    def resize(self, width, height):
        if width < 160 or height < 160 or (width, height) == (self.width, self.height):
            return
        with thread_safe_ui.TREE_LOCK:
            self.width, self.height = width, height
            for artwork in self.images:
                artwork.width, artwork.height = width, height
        for artwork in self.images:
            thread_safe_ui.refresh(artwork)
