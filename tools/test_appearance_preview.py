"""Offline camera, per-pixel occlusion, and preview frame lifecycle checks."""
import inspect
import copy
import math
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _sandbox_home
_sandbox_home.isolate()

import flet as ft
import msgpack
from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch
from flet.messaging.protocol import configure_encode_object_for_msgpack
from PIL import Image, ImageChops
from cubeon import skins
from cubeon.theme import hint_message
from cubeon import cosmetics
from cubeon.appearance import CharacterModel, Face, RenderCancelled, render_faces
from ui.appearance_preview import AppearancePreview, RENDER_SIZE, render_frame
from ui.settings_tab import SECTIONS
from _fuzz_common import every_control, walk
import app_driver

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'ok' if condition else 'FAIL'}   {label}")


model = CharacterModel(skins.default_base_skin())
frames = [model.render(yaw, pitch) for yaw, pitch in ((0, 0), (45, 10), (90, 0), (180, 0), (270, 0), (45, 75), (45, -75))]
check("the default character has real geometry from every direction", all(frame.getbbox() for frame in frames))
check("side and rear views keep both legs, not an empty skin sheet", all(frame.getbbox()[3] > 380 for frame in frames[:5]))
check("the rear uses different texture faces, not a mirrored front image",
      frames[3].tobytes() != frames[0].transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes()
      and len({frame.tobytes() for frame in frames}) >= 5)
check("all camera frames stay bounded and transparent", all(frame.size == (320, 440) and frame.mode == "RGBA" for frame in frames))
slim = CharacterModel(skins.default_base_skin(), slim=True).render(0, 0)
check("slim skins use narrower arm geometry", slim.getbbox()[2] - slim.getbbox()[0] < frames[0].getbbox()[2] - frames[0].getbbox()[0])
legacy = CharacterModel(skins.default_base_skin().crop((0, 0, 64, 32))).render(180, 0)
check("legacy 64x32 skins have a complete rear view", legacy.getbbox()[3] > 380)

wing_item = cosmetics.get("back_ember_wings")
giant = CharacterModel(skins.default_base_skin(), cosmetics_faces=cosmetics.preview_faces(wing_item))
giant_frames = [giant.render(yaw, pitch) for yaw, pitch in
                ((0, 10), (45, 10), (90, 10), (180, 10), (270, 10), (45, 75), (45, -75))]
check("giant V3 wings fit inside the preview throughout the orbit",
      all(frame.getbbox() and min(frame.getbbox()[:2]) >= 10
          and frame.getbbox()[2] <= 310 and frame.getbbox()[3] <= 430 for frame in giant_frames))
scales = []
for yaw in range(0, 360, 30):
    face = next(face for face in giant.project(yaw, 10)
                if abs(face.vertices[2][1] - face.vertices[0][1]) > 1)
    scales.append(round(abs((face.points[2][1] - face.points[0][1])
                            / (face.vertices[2][1] - face.vertices[0][1])), 6))
check("turning giant wings keeps one fixed camera scale", len(set(scales)) == 1)
visible_textures = {index: face.texture for index, face in enumerate(giant.faces) if face.texture.getbbox()}
reference_points = giant.project(25, 10, detail=False)
low_points = giant.project(25, 10, size=RENDER_SIZE, padding=12, detail=False, textures=visible_textures)
check("low-resolution fitting keeps the original scale and visible surfaces",
      [face.index for face in low_points] == [face.index for face in reference_points]
      and all(abs(low * 2 - high) < .000001
              for small, full in zip(low_points, reference_points)
              for low_point, high_point in zip(small.points, full.points)
              for low, high in zip(low_point, high_point)))

# Launcher turntables use the generated cutout texture; the full feather mesh
# remains the default for geometry/game comparisons above.
for theme in ("ember", "frost", "leaf", "void", "aurora"):
    item = cosmetics.get(f"back_{theme}_wings")
    original = copy.deepcopy(item)
    cfg = {"active_back_item": item["id"], "hide_cubeon_cape": True}
    compact = CharacterModel.from_config(cfg)
    check(f"{theme}: launcher Giant wings add only four cutout faces",
          len(compact.faces) == len(model.faces) + 4)
    check(f"{theme}: simplifying keeps the full catalogue and choice intact",
          item == original and cfg["active_back_item"] == item["id"])
    check(f"{theme}: compressed wings remain visible throughout rotation",
          all(compact.render(yaw, 10).getbbox() for yaw in (0, 45, 90, 180, 270)))
    small_item = cosmetics.get(f"back_{theme}_wings_small")
    check(f"{theme}: Small wings keep their original geometry",
          len(cosmetics.preview_faces(small_item, simplify=True)) == len(cosmetics.preview_faces(small_item)))
pet = cosmetics.get("shoulder_ember_fox")
pet_model = CharacterModel.from_config({"active_shoulder_item": pet["id"], "hide_cubeon_cape": True})
check("the lightweight turntable preserves shoulder pets",
      len(pet_model.faces) == len(model.faces) + len(cosmetics.preview_faces(pet)))

# The outer atlas must remain separate from the base and have texel walls,
# including around holes. These use the real turntable rasteriser.
layer_sheet = skins.default_base_skin()
# The bundled Steve is a real skin with clothing in its outer atlas. Build
# an explicitly bare fixture before adding the isolated relief texels below.
for region in ((32, 0, 64, 16), (16, 32, 40, 48), (40, 32, 56, 48),
               (48, 48, 64, 64), (0, 32, 16, 48), (0, 48, 16, 64)):
    layer_sheet.paste((0, 0, 0, 0), region)
for y in range(64):
    for x in range(64):
        if layer_sheet.getpixel((x, y))[3]:
            layer_sheet.putpixel((x, y), (20, 40, 240, 255))
bare_sheet = layer_sheet.copy()
for x, y in ((41, 11), (21, 39), (45, 39), (53, 55), (5, 39), (5, 55)):
    layer_sheet.putpixel((x, y), (240, 40, 20, 255))
source_bytes = layer_sheet.tobytes()
layer_model = CharacterModel(layer_sheet)
layer_textures = {i: face.texture for i, face in enumerate(layer_model.faces)}
layer_frame = render_frame(layer_model.project(0, 0), layer_textures, supersample=1)
for label, point in (("hat", (129, 82)), ("jacket", (129, 168)),
                     ("right sleeve", (87, 168)), ("left sleeve", (219, 168)),
                     ("right trouser", (131, 300)), ("left trouser", (175, 300))):
    red, green, blue, alpha = layer_frame.getpixel(point)
    check(f"the raised {label} samples its own outer-layer atlas", red > 180 and blue < 40 and alpha == 255)
check("constructing the voxel model preserves the original skin sheet", layer_sheet.tobytes() == source_bytes)
base_front = next(face for face in layer_model.faces
                  if face.normal == (0, 0, 1) and face.vertices[0] == (-4, 32, 4))
check("the base texture retains its pixels underneath the raised hat",
      base_front.texture.tobytes() == bare_sheet.crop((8, 8, 16, 16)).tobytes())
red, green, blue, alpha = layer_frame.getpixel((143, 82))
check("a transparent outer texel exposes the opaque base", blue > 180 and red < 40 and alpha == 255)

edge_sheet = bare_sheet.copy()
edge_sheet.putpixel((40, 11), (240, 40, 20, 255))
edge_model = CharacterModel(edge_sheet)
edge_frame = render_frame(edge_model.project(0, 0), {i: f.texture for i, f in enumerate(edge_model.faces)}, 1)
check("a raised edge texel protrudes beyond the base silhouette",
      edge_frame.getpixel((112, 82))[0] > 180 and CharacterModel(bare_sheet).render(0, 0).getpixel((112, 82))[3] == 0)
relief_frame = edge_model.render(35, 10)
relief_reds = {red for count, (red, green, blue, alpha) in relief_frame.getcolors(320 * 440)
              if red > 100 and green < 50 and blue < 50 and alpha == 255}
check("turning reveals shaded side walls on individual skin pixels", len(relief_reds) >= 2)
check("empty outer layers add no geometry", len(CharacterModel(bare_sheet).faces) == 36)
check("fully opaque layers merge their caps and hide internal voxel walls",
      len(CharacterModel(Image.new("RGBA", (64, 64), "white")).faces) == 72)

# Detailed skin masks can generate thousands of tiny voxel walls. Interaction
# keeps the same raised texture caps and depth tests, then restores the walls.
interactive = layer_model.project(0, 0, detail=False)
interactive_frame = render_faces(interactive)
check("interactive geometry keeps every raised skin cap and base pixel",
      all(interactive_frame.getpixel(point) == layer_frame.getpixel(point)
          for point in ((129, 82), (143, 82), (129, 168), (87, 168), (219, 168), (131, 300), (175, 300)))
      and all(not layer_model.faces[face.index].detail for face in interactive))
check("settled geometry restores the voxel side walls",
      any(face.detail for face in layer_model.faces)
      and len(layer_model.project(35, 10)) > len(layer_model.project(35, 10, detail=False)))
import threading
cancel = threading.Event()
cancel.set()
try:
    render_faces(layer_model.project(0, 0), cancel=cancel)
    cancelled = False
except RenderCancelled:
    cancelled = True
check("an obsolete detailed render stops before rasterizing more faces", cancelled)

slim_layers = CharacterModel(layer_sheet, slim=True)
slim_layer_frame = render_frame(slim_layers.project(0, 0), {i: f.texture for i, f in enumerate(slim_layers.faces)}, 1)
check("both Alex sleeves retain their outer pixels on three-pixel arms",
      all(slim_layer_frame.getpixel(point)[0] > 180 for point in ((99, 168), (221, 168))))
legacy_layers = CharacterModel(layer_sheet.crop((0, 0, 64, 32)))
legacy_layer_frame = render_frame(legacy_layers.project(0, 0), {i: f.texture for i, f in enumerate(legacy_layers.faces)}, 1)
check("legacy skins extrude the hat without inventing jacket or sleeve layers",
      legacy_layer_frame.getpixel((129, 82))[0] > 180
      and legacy_layer_frame.getpixel((129, 168))[2] > 180
      and len(legacy_layers.faces) == len(edge_model.faces))

# Cape "None" hides the shared Cubeon cape in the preview too, so the 3D box
# and the game agree (offline shows vanilla Steve/Alex with no cape).
import tempfile
with tempfile.TemporaryDirectory() as _cape_dir:
    _default_cape = os.path.join(_cape_dir, "cubeon-cape.png")
    Image.new("RGBA", (64, 32), (0, 0, 0, 0)).save(_default_cape)
    _bare = CharacterModel(skins.default_base_skin())
    _shown = CharacterModel.from_config(
        {"username": "tester"}, default_cape_path=_default_cape)
    _hidden = CharacterModel.from_config(
        {"username": "tester", "hide_cubeon_cape": True},
        default_cape_path=_default_cape)
    shown_cape = [face for face in _shown.faces if face.joint == "cape"]
    check("the shared cape is segmented for cloth motion by default",
          len(shown_cape) > 6
          and {face.cape_segment for face in shown_cape if face.cape_segment is not None}
          == {0, 1, 2, 3})
    check("Cape None removes the shared cape from the preview",
          len(_hidden.faces) == len(_bare.faces))

crossing = CharacterModel(skins.default_base_skin())
crossing.faces = [
    Face(((-4, 20, -3), (4, 20, 3), (-4, 12, -3)), (0, 0, 1), Image.new("RGBA", (8, 8), "red")),
    Face(((-4, 20, 0), (4, 20, 0), (-4, 12, 0)), (0, 0, 1), Image.new("RGBA", (8, 8), "blue")),
]
depth_frame = crossing.render(0, 0)
check("crossing surfaces depth-test each pixel, not each whole face",
      depth_frame.getpixel((138, 220))[2] > 200 and depth_frame.getpixel((182, 220))[0] > 200)
crossing.faces.reverse()
check("opaque occlusion is independent of face submission order", crossing.render(0, 0).tobytes() == depth_frame.tobytes())
live_crossing = render_frame(crossing.project(0, 0), {i: f.texture for i, f in enumerate(crossing.faces)}, 1)
check("cached turntable frames also depth-test crossing surfaces per pixel", live_crossing.tobytes() == depth_frame.tobytes())

transparent_model = CharacterModel(bare_sheet)
transparent_model.faces = [
    Face(((-4, 20, 3), (4, 20, 3), (-4, 12, 3)), (0, 0, 1), Image.new("RGBA", (8, 8), (240, 0, 0, 128))),
    Face(((-4, 20, 0), (4, 20, 0), (-4, 12, 0)), (0, 0, 1), Image.new("RGBA", (8, 8), (0, 0, 240, 255))),
    Face(((-4, 20, -3), (4, 20, -3), (-4, 12, -3)), (0, 0, 1), Image.new("RGBA", (8, 8), (0, 240, 0, 128))),
]
transparent_frame = render_frame(transparent_model.project(0, 0), {i: f.texture for i, f in enumerate(transparent_model.faces)}, 1)
red, green, blue, alpha = transparent_frame.getpixel((160, 220))
check("translucent outer pixels blend over the base and hide rear layers",
      90 < red < 120 and green == 0 and 90 < blue < 120 and alpha == 255)
transparent_model.faces.reverse()
check("translucent skin blending is independent of face submission order",
      transparent_model.render(0, 0).tobytes() == transparent_frame.tobytes())

# Luminous masks share the base surface's depth but bypass directional shading.
# An opaque foreground must also block their bloom at its source.
glowing = CharacterModel(bare_sheet)
glow_vertices = ((-4, 20, 0), (4, 20, 0), (-4, 12, 0))
glow_texture = Image.new("RGBA", (8, 8), (240, 180, 80, 255))
glow_texture.info["cubeon_emissive"] = True
glowing.faces = [Face(glow_vertices, (0, 0, 1), glow_texture.copy())]
unlit = glowing.render(0, 0)
glowing.faces[0].texture.info.clear()
shaded = glowing.render(0, 0)
check("emissive details stay at full brightness while ordinary textures are shaded",
      unlit.getpixel((160, 220)) == (240, 180, 80, 255)
      and shaded.getpixel((160, 220))[0] < 240)
glowing.faces.append(Face(glow_vertices, (0, 0, 1), glow_texture))
check("coplanar luminous masks draw over their base surface",
      glowing.render(0, 0).getpixel((160, 220)) == unlit.getpixel((160, 220)))
glow_frame = glowing.render(0, 0)
check("visible luminous pixels add a subtle halo beyond their silhouette",
      glow_frame.getpixel((112, 220))[3] > 0 and shaded.getpixel((112, 220))[3] == 0)
foreground = Face(((-5, 21, 2), (5, 21, 2), (-5, 11, 2)),
                  (0, 0, 1), Image.new("RGBA", (10, 10), "blue"))
glowing.faces.append(foreground)
covered = glowing.render(0, 0)
glowing.faces = [foreground]
check("opaque foregrounds hide the luminous source and its preview halo",
      covered.tobytes() == glowing.render(0, 0).tobytes())

cape_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "capes", "cubeon_cape.png")
with Image.open(cape_path) as source:
    cape_model = CharacterModel(skins.default_base_skin(), cape=source)
cape_front = cape_model.render(0, 0)
difference = ImageChops.difference(frames[0].convert("RGB"), cape_front.convert("RGB"))
masked_difference = ImageChops.multiply(difference, frames[0].getchannel("A").convert("RGB"))
check("the cape cannot paint through the opaque front of the character", masked_difference.getbbox() is None)
check("the cape is visible on the character's back", cape_model.render(180, 0).getpixel((160, 220)) != frames[3].getpixel((160, 220)))

idle_frames = [{face.index: face.points for face in cape_model.project(145, 10, idle_phase=phase, cape_pitch=14)}
               for phase in (0, math.pi / 2)]
changed_joints = {cape_model.faces[index].joint for index in idle_frames[0].keys() & idle_frames[1].keys()
                  if idle_frames[0][index] != idle_frames[1][index]}
check("idle moves the head, shoulders, and cape while the rest of the player stays planted",
      changed_joints == {"head", "left_arm", "right_arm", "cape"})
check("the cape swatch reuses the equipped model's rear texture", cape_model.cape_art in
      [face.texture for face in cape_model.faces if face.joint == "cape" and face.normal[2] == -1])

def correct_orbit_occlusion(yaw, pitch):
    # The native UI displays a single raster frame. Verify its actual depth
    # renderer across the orbit, including intersections that no whole-face
    # painter ordering can resolve.
    faces = cape_model.project(yaw, pitch)
    return render_faces(faces).tobytes() == render_faces(list(reversed(faces))).tobytes()


check("cape and body depth tests stay independent of face submission across the orbit",
      all(correct_orbit_occlusion(yaw, pitch) for yaw in range(0, 360, 15) for pitch in (-60, -20, 0, 20, 60)))

stage = AppearancePreview({"active_skin": "older.png"})
check("drag rotation uses one stable scene",
      stage.gesture.content is stage.scene and type(stage.gesture).__name__ == "GestureDetector" and callable(stage.gesture.on_pan_update))
jobs, loads, paints = [], [], []


class QueuedThread:
    def __init__(self, target, args=(), **kwargs):
        self.target = lambda: target(*args)

    def start(self):
        jobs.append(self.target)


def load_model(cfg, default_cape_path, cosmetics_dir=None):
    loads.append(dict(cfg))
    if cfg.get("active_skin") == "older.png":
        stage.cfg["active_skin"] = "newest.png"
        stage.refresh(invalidate=True)
        stage.turn(30)
    return CharacterModel(skins.default_base_skin())


# Camera/mesh geometry is checked above. These fixtures focus on lifecycle
# and the real Flet patch size without rasterising sixty full-size images.
with patch("ui.appearance_preview.threading.Thread", QueuedThread), \
     patch("ui.appearance_preview.render_frame", return_value=Image.new("RGBA", RENDER_SIZE, "white")) as raster, \
     patch.object(CharacterModel, "from_config", side_effect=load_model), \
     patch("ui.appearance_preview.thread_safe_ui.refresh", side_effect=paints.append):
    stage.refresh(invalidate=True)
    check("loading starts one background asset worker", len(jobs) == 1)
    jobs.pop(0)()
    check("a stale asset load never replaces the selected skin",
          len(loads) == 2 and loads[-1]["active_skin"] == "newest.png" and len(stage._frames) == 1)
    check("opening renders only the visible angle and makes rotation ready",
          raster.call_count == 1 and "Drag to rotate" in stage.note.value)
    check("opening uses the low-resolution canvas without a second render",
          raster.call_args.kwargs["size"] == RENDER_SIZE and not stage._running)
    check("the asset worker exits once frames are ready", not stage._running)
    stage.turn(30)
    check("an uncached turn requests one worker without a glide thread", len(jobs) == 1)
    jobs.pop(0)()
    check("the rotation button changes the camera", stage.yaw == 85)
    stage.reset()
    if jobs:
        jobs.pop(0)()
    check("reset restores the camera without remounting the scene",
          stage.yaw == 25 and stage.pitch == 10 and stage.gesture.content is stage.scene)
    encode = configure_encode_object_for_msgpack(BaseControl)
    for angle in (0, 30, 90, 180, 270, 330):
        stage._set_yaw(angle)
        if jobs:
            jobs.pop(0)()
    check("unvisited camera angles remain unrendered", len(stage._frames) < 15)
    image_id = id(stage.image)
    render_count = raster.call_count
    cached_sources = dict(stage._frames)
    initial, _added, _removed = ObjectPatch.from_diff(None, stage.scene, BaseControl)
    msgpack.packb(initial.to_message(), default=encode)
    patch_sizes = []
    for angle in (0, 30, 90, 180, 270, 330):
        stage._set_yaw(angle)
        changes, added, removed = ObjectPatch.from_diff(stage.scene, stage.scene, BaseControl)
        encoded = msgpack.packb(changes.to_message(), default=encode)
        patch_sizes.append(len(encoded))
        check(f"orbit {angle}: one gapless image stays visible", stage.image.visible
              and stage.image.gapless_playback and stage.image.opacity == 1)
        check(f"orbit {angle}: the image control never remounts", id(stage.image) == image_id and not added and not removed)
    check("cached rotation starts no render workers", not jobs and raster.call_count == render_count
          and cached_sources == dict(stage._frames))
    check("rotation patches remain bounded", max(patch_sizes) < 80000)
    from types import SimpleNamespace
    point = lambda x, y: SimpleNamespace(local_position=SimpleNamespace(x=x, y=y))
    stage._drag_start(point(100, 100))
    old_source = stage.image.src
    for x in range(110, 310, 5):
        stage._drag_update(point(x, 115))
        check("drag keeps the displayed skin until another frame is ready",
              stage.image.visible and stage.image.src == old_source and id(stage.image) == image_id)
    check("rapid drag requests coalesce into one worker", len(jobs) == 1)
    jobs.pop(0)()
    check("drag follows the latest yaw and pitch", stage._shown == stage._camera_key() and stage.pitch == 16)
    check("drag keeps the low-resolution canvas", raster.call_args.kwargs["size"] == RENDER_SIZE)
    drag_render_count = raster.call_count
    stage._drag_end()
    check("release keeps the cached image without expensive refinement",
          not jobs and raster.call_count == drag_render_count and stage.image.visible and id(stage.image) == image_id)

    # A pointer update landing mid-render must not discard every completed
    # interactive frame. The next request still follows the latest position.
    stage._drag_start(point(100, 100))
    stage._drag_update(point(140, 120))
    completed = []
    initial_key = stage._camera_key()
    def moving_render(*args, **kwargs):
        if not completed:
            stage._drag_update(point(180, 120))
        completed.append(stage._camera_key())
        return Image.new("RGBA", RENDER_SIZE, "red" if len(completed) == 1 else "blue")
    frame_keys = []
    def capture_frame(control):
        if control is stage.image:
            frame_keys.append(stage._shown)
    with patch("ui.appearance_preview.render_frame", side_effect=moving_render), \
         patch("ui.appearance_preview.thread_safe_ui.refresh", side_effect=capture_frame):
        jobs.pop(0)()
    check("continuous input paints completed frames instead of starving the preview",
          initial_key in frame_keys and frame_keys[-1] == stage._camera_key()
          and len(completed) == 2)
    stage._drag_end()
    if jobs:
        jobs.pop(0)()

    # Starting another drag interrupts an obsolete render, retaining its image.
    cancelled_render = threading.Event()
    stage._render_cancel = cancelled_render
    stage._drag_start(point(100, 100))
    check("starting a drag interrupts an obsolete background render", cancelled_render.is_set())
    stage._render_cancel = None
    stage._drag_end()
    before_resize = raster.call_count
    stage.resize(180)
    check("a narrow viewport fits the entire model without rendering", stage.scene.width <= 180
          and stage.image.width == stage.scene.width and raster.call_count == before_resize)
    for index in range(90):
        stage.pitch = (index % 15 - 7) * 5
        stage._set_yaw(index * 13)
        if jobs:
            jobs.pop(0)()
    check("orbit cache stays bounded across yaw and pitch", len(stage._frames) <= 64 and len(stage.scene.controls) == 3 and not stage.skeleton.visible)


driver = app_driver.build_headless()
driver.open_tab("profile")
switch = inspect.getclosurevars(driver.tabs()["profile"].on_click).nonlocals["switch_tab"]
cosmetics_root = inspect.getclosurevars(switch).nonlocals["_tab_views"]["profile"]
controls = list(walk(cosmetics_root))
check("Cosmetics mounts exactly one character preview", sum(control.data == "appearance-orbit" for control in controls) == 1)
check("Cosmetics keeps Skin and Cape, not Images", not any(getattr(control, "value", None) == "Images" for control in controls))
check("Cosmetics offers drag rotation and accessible rotation buttons",
      any(hint_message(getattr(c, "tooltip", None)) == "Rotate left" for c in controls)
      and any(hint_message(getattr(c, "tooltip", None)) == "Rotate right" for c in controls)
      and any(type(c).__name__ == "GestureDetector" and callable(c.on_pan_update) for c in controls))
check("Cosmetics has no global arm dropdown or separate Apply button",
      not any(getattr(c, "label", None) == "Arm model" for c in controls)
      and not any(getattr(c, "value", None) == "Apply model to active skin" for c in controls))
driver.open_tab("settings")
settings = next(control for control in every_control(driver.page) if callable(getattr(control, "select_section", None)))
panes = inspect.getclosurevars(settings.select_section).nonlocals["panes"]
check("Settings initially shows one section", sum(bool(pane.visible) for pane in panes.values()) == 1)
check("Settings has a pane for every named section", set(panes) == {key for key, icon, label in SECTIONS})
check("Screenshots has its own page outside the Settings section rail", 'images' not in panes and 'screenshots' not in panes)
settings.select_section("images")
tabs = inspect.getclosurevars(switch).nonlocals["_tab_views"]
active = inspect.getclosurevars(switch).nonlocals["active_tab"]
check("the legacy Images section opens the standalone screenshot gallery",
      active["value"] == "screenshots" and tabs["screenshots"].visible and not tabs["settings"].visible)
switch("settings")
settings.select_section("memory")
check("Memory selects the Game section and hides the gallery",
      panes["versions"].visible and not tabs["screenshots"].visible)
switch("play")
switch("settings")
check("returning to Settings keeps the selected section without showing screenshots",
      active["value"] == "settings" and panes["versions"].visible
      and not panes['appearance'].visible and not tabs["screenshots"].visible)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
