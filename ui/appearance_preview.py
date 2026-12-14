"""A drag orbit with a gapless image, bounded cache, and native idle motion."""
from collections import OrderedDict
from io import BytesIO
import logging
import math
import os
import threading
import weakref

import flet as ft
from PIL import Image, features

from cubeon.appearance import CharacterModel, RenderCancelled, render_faces
from cubeon import motion, thread_safe_ui
from cubeon.theme import RADIUS, TEXT_DIM, hover_hint
from ui.content_states import skeleton_block
from ui.content_tiles import GLASS_EDGE, GLASS_FIELD

STAGE_W, STAGE_H = 320, 440
RENDER_SIZE = (160, 220)
STEPS = 360
SUPERSAMPLE = 1
HOME_YAW, PITCH = 25.0, 10.0
MAX_FRAMES = 64
IDLE_FRAMES = 72
IDLE_FRAME_MS = 42
MAX_IDLE_CLIPS = 2
WARDROBE_CAPE_PITCH = 14


def render_frame(faces, textures, supersample=SUPERSAMPLE, *, size=(STAGE_W, STAGE_H), cancel=None):
    """Keep the reference renderer's skin-layer and transparent-texel depth tests."""
    return render_faces(faces, textures, size=size, supersample=supersample, cancel=cancel)


def _png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


def _encode_idle(frames):
    if not features.check("webp"):
        from cubeon.capes import _gif_bytes
        return _gif_bytes(frames, [IDLE_FRAME_MS] * len(frames), 0)
    buffer = BytesIO()
    frames[0].save(buffer, format="WEBP", save_all=True, append_images=frames[1:],
                   duration=IDLE_FRAME_MS, loop=0, lossless=True, method=0)
    return buffer.getvalue()


EMPTY_FRAME = _png(Image.new("RGBA", (1, 1)))


class AppearancePreview:
    def __init__(self, cfg, assets_dir=None, page=None, *, render_size=RENDER_SIZE,
                 include_cosmetics=True):
        self.cfg = cfg
        self.render_size = render_size
        self.include_cosmetics = include_cosmetics
        assets_dir = assets_dir or os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")
        self.default_cape_path = os.path.join(assets_dir, "capes", "cubeon_cape.png")
        self.cosmetics_dir = os.path.join(assets_dir, "cosmetics")
        self.yaw, self.pitch = HOME_YAW, PITCH
        self._lock = threading.RLock()
        self._generation = 0
        self._pending = None
        self._running = False
        self._frames = OrderedDict()
        self._frames_generation = -1
        self._model = None
        self._textures = {}
        self._requested_step = None
        self._shown = None
        self._revision = 0
        self._shown_revision = -1
        self._target_key = self._camera_key()
        self._render_cancel = None
        self._drag = None
        self._idle_enabled = False
        self._rendering_idle = False
        self._idle_clips = OrderedDict()
        self._still_frame = EMPTY_FRAME
        self._skin_view = True
        self._page = page
        self._available_width = STAGE_W
        self._display_scale = 1.0
        if page is not None:
            previews = getattr(page, "_cubeon_appearance_previews", None)
            if previews is None:
                previews = page._cubeon_appearance_previews = weakref.WeakSet()
            previews.add(self)
        self.image = ft.Image(
            src=EMPTY_FRAME, width=STAGE_W, height=STAGE_H,
            fit=ft.BoxFit.FILL, gapless_playback=True,
            filter_quality=ft.FilterQuality.LOW, data="appearance-image",
        )
        self.cape_image = ft.Image(src=EMPTY_FRAME, width=34, height=54, fit=ft.BoxFit.CONTAIN,
                                   filter_quality=ft.FilterQuality.LOW, gapless_playback=True)
        self.cape_swatch = ft.Container(
            self.cape_image, right=0, top=0, padding=5, border_radius=RADIUS,
            bgcolor=GLASS_FIELD, border=ft.Border.all(1, GLASS_EDGE), visible=False,
            tooltip=hover_hint("Equipped cape"), data="appearance-cape-swatch",
        )
        self.shadow = ft.Container(
            left=STAGE_W / 2 - 42, top=STAGE_H - 30, width=84, height=10,
            border_radius=42, bgcolor="#22000000",
            shadow=ft.BoxShadow(blur_radius=16, spread_radius=2, color="#55000000"),
        )
        # Match the standing character silhouette without remounting its image.
        self._skeleton_parts = [(126, 54, 68, 68), (121, 130, 78, 132),
                                (85, 130, 28, 132), (207, 130, 28, 132),
                                (121, 270, 35, 132), (164, 270, 35, 132)]
        self.skeleton = ft.Stack([
            skeleton_block(w, h, left=x, top=y)
            for x, y, w, h in self._skeleton_parts
        ], width=STAGE_W, height=STAGE_H, data="appearance-loading")
        self.scene = ft.Stack([self.shadow, self.image, self.skeleton], width=STAGE_W, height=STAGE_H,
                              clip_behavior=ft.ClipBehavior.NONE, data="appearance-model")
        self.note = ft.Text("Loading preview…", size=11, color=TEXT_DIM, text_align=ft.TextAlign.CENTER)
        self.note.tooltip = hover_hint("Drag to rotate, use the arrows to turn, or reset to center.")
        self.gesture = ft.GestureDetector(
            content=self.scene, data="appearance-orbit", mouse_cursor=ft.MouseCursor.GRAB,
            drag_interval=16,
            on_pan_start=self._drag_start,
            on_pan_update=self._drag_update, on_pan_end=self._drag_end,
        )
        self.viewport = ft.Container(
            content=self.gesture, height=STAGE_H, alignment=ft.Alignment.CENTER,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            on_size_change=self._resize_event,
        )
        self.control = ft.Column([
            self.viewport,
            ft.Row([
                ft.IconButton(ft.Icons.ARROW_BACK_ROUNDED, icon_size=18, tooltip=hover_hint("Rotate left"),
                              on_click=lambda event: self._turn_click(event, -30)),
                ft.IconButton(ft.Icons.RESTART_ALT_ROUNDED, icon_size=18, tooltip=hover_hint("Reset view"),
                              on_click=self._reset_click),
                ft.IconButton(ft.Icons.ARROW_FORWARD_ROUNDED, icon_size=18, tooltip=hover_hint("Rotate right"),
                              on_click=lambda event: self._turn_click(event, 30)),
            ], alignment=ft.MainAxisAlignment.CENTER, spacing=8),
            self.note,
        ], spacing=4, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.resize(STAGE_W, repaint=False)

    def _step_for(self, yaw):
        return int(round((yaw % 360) / (360 / STEPS))) % STEPS

    def _camera_key(self, step=None):
        step = self._step_for(self.yaw) if step is None else step
        pitch = round(self.pitch)
        return step if pitch == PITCH else (step, pitch)

    def _set_yaw(self, yaw):
        self._set_camera(yaw)

    def _set_camera(self, yaw, pitch=None):
        with self._lock:
            self.yaw = yaw % 360
            if pitch is not None:
                self.pitch = max(-35, min(35, float(pitch)))
            key = self._camera_key()
        self._show(key)

    def _show(self, key):
        """Keep the last image visible while requesting the latest camera angle."""
        start = False
        data = None
        with self._lock:
            if key != self._target_key:
                self._target_key = key
                self._revision += 1
                self._requested_step = None
                if self._render_cancel is not None and self._drag is None:
                    self._render_cancel.set()
            if self._frames_generation == self._generation:
                data = self._frames.get(key)
            if data is not None:
                self._frames.move_to_end(key)
            if data is None:
                if self._model is not None or self._pending is not None:
                    self._requested_step = key
                    if not self._running:
                        self._running = True
                        start = True
            generation = self._generation
            revision = self._revision
        if data is not None:
            self._publish(generation, key, data, revision)
        else:
            self._sync_idle()
        if start:
            self._start_worker()

    def _publish(self, generation, key, data, revision):
        with thread_safe_ui.TREE_LOCK, self._lock:
            if generation != self._generation or revision < self._shown_revision:
                return
            # During motion, present completed frames while the next is rendering.
            # Rejecting every frame behind the pointer would freeze a busy drag.
            if key != self._camera_key() and self._drag is None:
                return
            if self._still_frame is data:
                self._shown_revision = revision
                return
            # One image, one fixed rectangle, no hiding the old frame. Flutter's
            # gapless playback retains its decoded image until the new one is ready.
            first = self._shown is None
            self._still_frame = data
            self._shown = key
            self._shown_revision = revision
            if first:
                self.skeleton.visible = False
                self.note.value = "Drag to rotate"
        self._sync_idle()
        if first:
            thread_safe_ui.refresh(self.skeleton)
            thread_safe_ui.refresh(self.note)

    def set_skin_view(self, visible):
        with thread_safe_ui.TREE_LOCK, self._lock:
            self._skin_view = visible
            show = visible and self.cape_image.src is not EMPTY_FRAME
            if show != self.cape_swatch.visible:
                self.cape_swatch.visible = show
                thread_safe_ui.refresh(self.cape_swatch)

    def _publish_cape(self, generation, art):
        if self.include_cosmetics:
            return
        preview_art = getattr(self._model, "cape_preview_art", None)
        if preview_art is not None:
            art = preview_art
        data = EMPTY_FRAME if art is None or not art.getbbox() else _png(art.resize((40, 64), Image.Resampling.NEAREST))
        with thread_safe_ui.TREE_LOCK, self._lock:
            if generation != self._generation:
                return
            self.cape_image.src = data
            self.cape_swatch.visible = self._skin_view and data is not EMPTY_FRAME
        thread_safe_ui.refresh(self.cape_swatch)

    def set_idle_motion(self, enabled):
        with self._lock:
            self._idle_enabled = enabled
        self._sync_idle()

    def _idle_key(self):
        if (self._idle_enabled and self._drag is None and motion.transforms()
                and self._frames_generation == self._generation and self._shown == self._target_key
                and self._shown in self._frames):
            return self._shown

    def _sync_idle(self):
        start = False
        with thread_safe_ui.TREE_LOCK, self._lock:
            key = self._idle_key()
            clip = self._idle_clips.get(key)
            if key is None:
                if self._rendering_idle and self._render_cancel is not None:
                    self._render_cancel.set()
            elif key in self._idle_clips:
                self._idle_clips.move_to_end(key)
            elif not self._running:
                self._running = start = True
            source = clip or self._still_frame
            repaint = self.image.src is not source
            if repaint:
                self.image.src = source
        if repaint:
            thread_safe_ui.refresh(self.image)
        if start:
            self._start_worker()

    def turn(self, degrees):
        with self._lock:
            self._drag = None
        self._set_yaw(self.yaw + float(degrees))

    def _turn_click(self, event, degrees):
        ft.context.disable_auto_update()
        self.turn(degrees)

    def _reset_click(self, event):
        ft.context.disable_auto_update()
        self.reset(event)

    def reset(self, event=None):
        with self._lock:
            self._drag = None
        self._set_camera(HOME_YAW, PITCH)

    def _drag_start(self, event):
        ft.context.disable_auto_update()
        position = event.local_position
        with self._lock:
            self._drag = (position.x, position.y, self.yaw, self.pitch)
            if self._render_cancel is not None:
                self._render_cancel.set()
        with thread_safe_ui.TREE_LOCK:
            self.gesture.mouse_cursor = ft.MouseCursor.GRABBING
        self._sync_idle()
        thread_safe_ui.refresh(self.gesture)

    def _drag_update(self, event):
        # An uncached camera request paints later from the worker. Otherwise
        # Flet auto-updates the whole launcher after every pointer event.
        ft.context.disable_auto_update()
        with self._lock:
            if self._drag is None:
                return
            x, y, yaw, pitch = self._drag
            position = event.local_position
            if not (math.isfinite(position.x) and math.isfinite(position.y)):
                return
            next_pitch = max(-35, min(35, pitch + (position.y - y) * .4))
        self._set_camera(yaw + (position.x - x) * .65, next_pitch)

    def _drag_end(self, event=None):
        ft.context.disable_auto_update()
        with self._lock:
            self._drag = None
            key = self._camera_key()
        with thread_safe_ui.TREE_LOCK:
            self.gesture.mouse_cursor = ft.MouseCursor.GRAB
        self._show(key)
        self._sync_idle()
        thread_safe_ui.refresh(self.gesture)

    def resize(self, width, repaint=True):
        """Scale existing image geometry; a resize never rerenders the skin."""
        if not width or width <= 0 or not math.isfinite(width):
            return
        height = max(220, (getattr(self._page, "height", None) or 680) - 240)
        scale = min(1, width / STAGE_W, height / STAGE_H)
        with thread_safe_ui.TREE_LOCK, self._lock:
            if self._available_width == width and self._display_scale == scale:
                return
            self._available_width, self._display_scale = width, scale
            self.scene.width, self.scene.height = STAGE_W * scale, STAGE_H * scale
            self.image.width, self.image.height = self.scene.width, self.scene.height
            self.skeleton.width, self.skeleton.height = self.scene.width, self.scene.height
            for part, (x, y, w, h) in zip(self.skeleton.controls, self._skeleton_parts):
                part.left, part.top, part.width, part.height = x * scale, y * scale, w * scale, h * scale
            self.viewport.height = self.scene.height
            self.shadow.left, self.shadow.top = (STAGE_W / 2 - 42) * scale, (STAGE_H - 30) * scale
            self.shadow.width, self.shadow.height = 84 * scale, 10 * scale
        if repaint:
            thread_safe_ui.refresh(self.viewport)

    def _resize_event(self, event):
        ft.context.disable_auto_update()
        self.resize(event.width)

    def refresh(self, *, invalidate=False):
        start = False
        with self._lock:
            if invalidate or not self._frames and not self._running:
                if self._render_cancel is not None:
                    self._render_cancel.set()
                self._generation += 1
                self._shown_revision = -1
                self._pending = (self._generation, dict(self.cfg))
                self._requested_step = self._camera_key()
                if not self._running:
                    self._running = True
                    start = True
            key = self._camera_key()
            loaded = bool(self._frames)
        if loaded:
            self._show(key)
        if start:
            with thread_safe_ui.TREE_LOCK, self._lock:
                if self._shown is None:
                    self.skeleton.visible = True
                    self.note.value = "Loading preview…"
            thread_safe_ui.refresh(self.skeleton)
            thread_safe_ui.refresh(self.note)
            self._start_worker()

    def _start_worker(self):
        threading.Thread(target=self._load, daemon=True, name="ux-appearance-assets").start()

    def _render_image(self, model, textures, key, cancel, idle_phase=None):
        step, pitch = key if isinstance(key, tuple) else (key, PITCH)
        faces = model.project(step * 360 / STEPS, pitch, size=self.render_size, detail=False,
                              padding=self.render_size[0] * .075, textures=textures,
                              idle_phase=idle_phase, cape_pitch=0 if self.include_cosmetics else WARDROBE_CAPE_PITCH)
        return render_frame(faces, textures, size=self.render_size, cancel=cancel)

    def _render_idle(self, model, textures, key, cancel):
        frames = [self._render_image(model, textures, key, cancel,
                                     math.tau * index / IDLE_FRAMES)
                  for index in range(IDLE_FRAMES)]
        if cancel.is_set():
            raise RenderCancelled()
        return _encode_idle(frames)

    def _load(self):
        while True:
            with self._lock:
                request, key = self._pending, self._requested_step
                self._pending = self._requested_step = None
                idle = request is None and key is None
                if idle:
                    key = self._idle_key()
                    if key is None or key in self._idle_clips:
                        self._running = False
                        return
                generation = self._generation
                revision = self._revision
            try:
                if request is not None:
                    generation, cfg = request
                    if self.include_cosmetics:
                        model = CharacterModel.from_config(cfg, self.default_cape_path, self.cosmetics_dir)
                    else:
                        model = CharacterModel.from_config(cfg, self.default_cape_path, include_cosmetics=False)
                    textures = {index: face.texture
                                for index, face in enumerate(model.faces) if face.texture.getbbox()}
                    with self._lock:
                        if generation != self._generation:
                            continue
                        self._model, self._textures = model, textures
                        self._frames.clear()
                        self._idle_clips.clear()
                        self._frames_generation = generation
                        key = self._camera_key()
                        revision = self._revision
                    self._publish_cape(generation, model.cape_art)
                else:
                    model, textures = self._model, self._textures
                with self._lock:
                    if model is None or generation != self._generation or (idle and key != self._idle_key()):
                        continue
                    cancel = threading.Event()
                    self._render_cancel = cancel
                    self._rendering_idle = idle
                    cached = self._frames.get(key)
                if idle:
                    try:
                        clip = self._render_idle(model, textures, key, cancel)
                    except RenderCancelled:
                        raise
                    except Exception:
                        logging.getLogger(__name__).exception("Could not animate appearance preview")
                        clip = None
                    with self._lock:
                        if generation != self._generation or cancel.is_set():
                            continue
                        self._idle_clips[key] = clip
                        while len(self._idle_clips) > MAX_IDLE_CLIPS:
                            self._idle_clips.popitem(last=False)
                    self._sync_idle()
                    continue
                if cached is not None:
                    self._publish(generation, key, cached, revision)
                    continue
                frame = self._render_image(model, textures, key, cancel)
                if not frame.getchannel("A").getbbox():
                    raise ValueError("empty model")
                data = _png(frame)
                with self._lock:
                    if generation != self._generation:
                        continue
                    self._frames[key] = data
                    self._frames.move_to_end(key)
                    while len(self._frames) > MAX_FRAMES:
                        oldest = next(candidate for candidate in self._frames if candidate != self._camera_key())
                        self._frames.pop(oldest)
                self._publish(generation, key, data, revision)
            except RenderCancelled:
                continue
            except Exception:
                logging.getLogger(__name__).exception("Could not render appearance preview")
                with thread_safe_ui.TREE_LOCK, self._lock:
                    if generation != self._generation:
                        continue
                    self.skeleton.visible = False
                    self.note.value = "Couldn't load preview. Choose another skin or cape."
                thread_safe_ui.refresh(self.skeleton)
                thread_safe_ui.refresh(self.note)
            finally:
                with self._lock:
                    self._render_cancel = None
                    self._rendering_idle = False
