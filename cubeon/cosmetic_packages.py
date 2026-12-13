"""Validated, data-only store models using Cubeon's existing box/feather format."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import re
import tempfile
import os
import threading
import shutil
import statistics

from PIL import Image
from .paths import CUBEON_HOME
from .atomicio import write_json

DIRECTORY = Path(CUBEON_HOME) / "cosmetics-store"
MIME = "application/vnd.cubeon.cosmetic+json"
KIND_SLOTS = {"pet": "shoulder", "wing": "back", "head": "head", "feet": "feet", "aura": "aura"}
MAX_BYTES = 2 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 24 * 1024
MAX_GAME_CATALOG_BYTES = 8 * 1024 * 1024
_THUMBNAIL = ".thumbnail.png"  # Outside the model texture filename schema.
_LOCK = threading.RLock()
_NAME = re.compile(r"[a-z0-9_-]+\.png")
_ITEM_ID = re.compile(r"store_[a-f0-9]{32}")


def normalize_wing_attachment(item):
    """Move the legacy collection onto the built-in Giant wing attachment.

    Keep source texels and the X-strip curve grid. Bring layered roots against
    the back, compensating tip curl as the bundled Giant generator does.
    Other authored rigs and already-normalized revisions remain untouched.
    """
    boxes, feathers = item.get("boxes", []), item.get("feathers", [])
    if (item.get("wing_attachment") == "giant" or item.get("slot") != "back"
            or not item.get("wing_flare") or not feathers or not boxes
            or any(box.get("motion") != "wing" or not box.get("mirror")
                   or box.get("pivot") != [1, 3, 2.5] for box in boxes)):
        return item
    item = copy.deepcopy(item)
    boxes, feathers = item["boxes"], item["feathers"]
    shift_y = 2 - statistics.median(guide["start"][1] for guide in feathers)
    layers = sorted({box["origin"][2] for box in boxes})
    root_depth = {depth: 2.125 + index / 64 for index, depth in enumerate(layers)}
    curls = [0.0] * len(feathers)
    for box in boxes:
        old_depth = box["origin"][2]
        box["origin"][1] += shift_y
        box["origin"][2] = root_depth[old_depth]
        box["pivot"] = [2, 2, 2.25]
        feather = box.get("feather", -1)
        if 0 <= feather < len(feathers):
            curls[feather] = max(curls[feather], old_depth - root_depth[old_depth])
    for index, guide in enumerate(feathers):
        guide["start"][1] += shift_y
        guide["end"][1] += shift_y
        guide["curl"] = guide.get("curl", 0) + curls[index]
    item["wing_attachment"] = "giant"
    return item


_ARCHIVE_WING_HINGES = {
    "cubeon-pack-bat-wings": (1, 4, 3),
    "cubeon-pack-butterfly-wings": (1.25, 2.5, 3),
    "cubeon-pack-cubeonclient-wings": (1, 2, 3.5),
    "cubeon-pack-fairy-wings": (1, 4, 2),
    "cubeon-pack-heaven-wings": (1, 3.85, 3),
    "cubeon-pack-phoenix-wings": (1, 4, 2),
    "cubeon-pack-scifi-wings": (1.25, 1.5, 3.9),
}


_COLLECTION_PETS = frozenset({
    "cubeon-amber-honey-bee", "cubeon-amethyst-moon-bunny",
    "cubeon-emerald-pond-frog", "cubeon-rose-petal-axolotl",
    "cubeon-ruby-ember-fox", "cubeon-sapphire-scarf-penguin",
    "cubeon-sunny-pocket-chick", "cubeon-jade-cloud-dragon", "cubeon-lantern-pilot",
})


def normalize_pet_attachment(item):
    """Repair the original collection's detached details and shoulder fit.

    Apply at the installed-manifest boundary too: cached Store revisions keep
    their identity and artwork while the game mirror receives the repaired rig.
    Other creators' models keep their authored scale, pivots and motion.
    """
    source = item.get("store_id", item.get("id"))
    if (item.get("slot") != "shoulder" or not isinstance(source, str) or source not in _COLLECTION_PETS
            or item.get("pet_rig") == 2 or not item.get("boxes")):
        return item
    item = copy.deepcopy(item)
    boxes = item["boxes"]
    root = next((b.get("pivot", [0, 0, 0]) for b in boxes
                 if b.get("motion") in ("body", "hover_body")), [0, 0, 0])
    neck = next((b.get("pivot", root) for b in boxes
                 if b.get("motion") in ("head", "hover_head")), root)
    airborne = source in ("cubeon-amber-honey-bee", "cubeon-jade-cloud-dragon")
    for box in boxes:
        motion = box.get("motion")
        if source == "cubeon-rose-petal-axolotl" and motion == "float":
            box.update(motion="head", pivot=list(neck))
        elif source == "cubeon-amber-honey-bee" and motion == "float":
            box.update(motion="hover_body", pivot=list(root))
        elif source == "cubeon-lantern-pilot" and motion in (None, "none", "float", "hover_body"):
            box.update(motion="body", pivot=list(root))
        elif not airborne and motion in ("hover_head", "hover_body"):
            box["motion"] = motion.removeprefix("hover_")
    if source in ("cubeon-jade-cloud-dragon", "cubeon-lantern-pilot"):
        # Preserve the complete sculpted coil, but fit it beside the head.
        old_head, new_head, scale = ([-8, -8, -1], [-9.5, -4, -.75], .25) if airborne else (
            [-9.5, -.5, 0], [-7.5, 0, 0], .5)
        for box in boxes:
            for key in ("origin", "pivot"):
                if key in box:
                    box[key] = [round(new_head[k] + (box[key][k] - old_head[k]) * scale, 6)
                                for k in range(3)]
            box["size"] = [size * scale for size in box["size"]]
            # Keep the very same texel rectangles after scaling model units.
            box["px"] *= round(1 / scale)
    else:
        # Wide gills/eyes need clearance during a glance, including the outer
        # skin layer. Seat the remaining pets on the shoulder's top plane.
        dx = -1.125 if source == "cubeon-rose-petal-axolotl" else (
            -.375 if source == "cubeon-emerald-pond-frog" else 0)
        bottom = max(b["origin"][1] + b["size"][1] for b in boxes)
        dy = -bottom if not airborne else -.375 - bottom
        for box in boxes:
            for key in ("origin", "pivot"):
                if key in box:
                    box[key] = [box[key][0] + dx, box[key][1] + dy, box[key][2]]
    item["pet_rig"] = 2
    return item


def normalize_archive_motion(item):
    """Use the existing client rigs for the first, static cubeon-pack revisions."""
    item_id = item.get("store_id", "")
    boxes = item.get("boxes", [])
    if (not isinstance(item_id, str) or not item_id.startswith("cubeon-pack-")
            or not boxes or any(box.get("motion") not in (None, "", "none") for box in boxes)):
        return item
    hinge = _ARCHIVE_WING_HINGES.get(item_id)
    updated = []
    for box in boxes:
        x, y, _ = box["origin"]
        width, height, _ = box["size"]
        if hinge and item.get("slot") == "back":
            if x < 0 < x + width:
                # A central clasp or strap remains attached to the torso.
                updated.append(box)
            elif item_id == "cubeon-pack-scifi-wings":
                # The original halves have different contours. Bank each at
                # its own hinge while retaining its own source texture.
                pivot = [-hinge[0] if x < 0 else hinge[0], *hinge[1:]]
                updated.append(dict(box, motion="wing", pivot=pivot))
            elif x >= 0:
                # The client's left and right flaps come from its mirror rig.
                updated.append(dict(box, motion="wing", pivot=list(hinge), mirror=True))
        elif item.get("slot") == "back" and item_id.endswith("-backpack"):
            updated.append(dict(box, motion="pack", pivot=[0, 2, 2.25]))
        elif item_id == "cubeon-pack-funny-hat" and y + height <= -11:
            updated.append(dict(box, motion="aura", pivot=[0, -11.25, 0]))
        elif item_id == "cubeon-pack-snorkel-face" and y + height < -9.75:
            updated.append(dict(box, motion="float"))
        else:
            updated.append(box)
    return dict(item, boxes=updated) if updated and updated != boxes else item


def _vector(value, length, bound=256):
    if (not isinstance(value, list) or len(value) != length or
            any(type(n) not in (int, float) or not math.isfinite(n) or abs(n) > bound for n in value)):
        raise ValueError("Invalid model coordinates.")
    return value


def validate(package):
    """Reject scripts, paths, oversized meshes and invalid texture/UV data."""
    if not isinstance(package, dict) or package.get("schema") != 1 or package.get("kind") not in KIND_SLOTS:
        raise ValueError("Use a Cubeon pet, wing, headwear, footwear or aura model package.")
    item, textures = package.get("item"), package.get("textures")
    if not isinstance(item, dict) or not isinstance(textures, dict) or not 1 <= len(textures) <= 4:
        raise ValueError("Model packages need an item and PNG textures.")
    decoded = {}
    for name, value in textures.items():
        if not _NAME.fullmatch(name) or not isinstance(value, str) or len(value) > MAX_BYTES * 2:
            raise ValueError("Model textures must be simple PNG filenames.")
        try:
            data = base64.b64decode(value, validate=True)
            with Image.open(io.BytesIO(data)) as image:
                if image.format != "PNG" or max(image.size) > 2048:
                    raise ValueError("Use PNG model textures up to 2048 pixels.")
                image.verify()
            decoded[name] = data
        except (OSError, ValueError) as error:
            raise ValueError("Invalid model PNG texture.") from error

    def model(entry, flat=False):
        slot = KIND_SLOTS[package["kind"]]
        if not isinstance(entry, dict) or entry.get("slot") != slot or entry.get("texture") not in decoded:
            raise ValueError("The model slot must match its cosmetic kind.")
        with Image.open(io.BytesIO(decoded[entry["texture"]])) as image:
            if (entry.get("tex_w"), entry.get("tex_h")) != image.size:
                raise ValueError("Model texture dimensions do not match its PNG.")
        if "orbital_burst" in entry and (slot != "aura" or type(entry["orbital_burst"]) is not bool):
            raise ValueError("Only auras can opt into an orbital burst.")
        if "head_gather" in entry and (slot != "aura" or type(entry["head_gather"]) is not bool
                                       or entry["head_gather"] and entry.get("orbital_burst") is not True):
            raise ValueError("Head gathering requires an aura with an orbital burst.")
        glow = entry.get("emissive_texture")
        if "soft_glow" in entry and (type(entry["soft_glow"]) is not bool
                                     or entry["soft_glow"] and glow is None):
            raise ValueError("Soft glow requires an emissive atlas.")
        if glow is not None:
            if not isinstance(glow,str) or not _NAME.fullmatch(glow) or glow not in decoded:
                raise ValueError("Missing model glow texture.")
            with Image.open(io.BytesIO(decoded[glow])) as image:
                if image.size != (entry["tex_w"], entry["tex_h"]):
                    raise ValueError("Glow textures must use the model's atlas layout.")
        boxes = entry.get("boxes")
        if not isinstance(boxes, list) or not 1 <= len(boxes) <= 2048:
            raise ValueError("Models need 1–2048 boxes.")
        for box in boxes:
            if not isinstance(box, dict):
                raise ValueError("Invalid model box.")
            _vector(box.get("origin"), 3)
            size = _vector(box.get("size"), 3, 128)
            uv = _vector(box.get("uv"), 2, 2048)
            px = box.get("px")
            if min(size) <= 0 or min(uv) < 0 or type(px) is not int or not 1 <= px <= 32:
                raise ValueError("Invalid model size or UV scale.")
            if uv[0] + 2 * (size[0] + size[2]) * px > entry["tex_w"] or uv[1] + (size[1] + size[2]) * px > entry["tex_h"]:
                raise ValueError("Model UVs extend outside the texture.")
            if "pivot" in box:
                _vector(box["pivot"], 3)
            motion = box.get("motion", "")
            if motion not in ("", "none", "body", "head", "wing", "pack", "float", "aura",
                              "hover_body", "hover_head", "orbit", "orbit_wing_left", "orbit_wing_right", "left_leg", "right_leg"):
                raise ValueError("Unknown model animation group.")
            if (slot == "feet") != (motion in ("left_leg", "right_leg")):
                raise ValueError("Footwear boxes must identify their left or right leg.")
            if "faces" in box and (not isinstance(box["faces"], list) or not set(box["faces"]) <= {"front", "back", "left", "right", "top", "bottom"}):
                raise ValueError("Invalid box faces.")
        feathers = entry.get("feathers", [])
        if not isinstance(feathers, list) or len(feathers) > 16:
            raise ValueError("Wings allow up to sixteen feather guides.")
        for feather in feathers:
            _vector(feather.get("start"), 2)
            _vector(feather.get("end"), 2)
            for key, default, limit in (("width", 1, 128), ("curve", 0, 256), ("curl", 0, 8), ("tilt", 0, .5)):
                number = feather.get(key, default)
                if type(number) not in (int, float) or not math.isfinite(number) or abs(number) > limit or (key == "width" and number <= 0):
                    raise ValueError("Invalid feather guide.")
        if not flat and entry.get("flat") is not None:
            model(entry["flat"], True)
    model(item)
    return decoded


def encode(package):
    validate(package)
    data = json.dumps(package, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        raise ValueError("Model packages must be at most 2 MB.")
    return data


def read(payload):
    if len(payload) > MAX_BYTES:
        raise ValueError("Model package is too large.")
    try:
        package = json.loads(payload)
        validate(package)
        return package
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
        raise ValueError("Invalid Cubeon model package.") from error


def _installed_manifest(manifest, *, normalize=True):
    try:
        item = json.loads(manifest.read_text())
        if (item.get("id") != manifest.parent.name or not _ITEM_ID.fullmatch(item["id"])
                or manifest.parent.is_symlink()):
            return None
        for model in (item, item.get("flat")):
            if not model:
                continue
            for key in ("texture", "emissive_texture"):
                name = model.get(key)
                if key == "emissive_texture" and not name:
                    continue
                if not _NAME.fullmatch(name or "") or not (manifest.parent / name).is_file():
                    return None
            model["_store_directory"] = str(manifest.parent)
        return normalize_pet_attachment(normalize_archive_motion(normalize_wing_attachment(item))) if normalize else item
    except (OSError, ValueError, AttributeError, KeyError):
        return None


def installed_items():
    return [item for manifest in sorted(DIRECTORY.glob("store_*/item.json"))
            if (item := _installed_manifest(manifest)) is not None]


def _revision_id(metadata):
    return "store_" + hashlib.sha256((metadata["id"] + metadata["sha256"]).encode()).hexdigest()[:32]


def installed(item):
    # Store ownership checks need only this revision, not every installed mesh.
    value = _installed_manifest(DIRECTORY / _revision_id(item) / "item.json")
    return value if value and value.get("store_id") == item["id"] and value.get("store_sha256") == item["sha256"] else None


def has_installed(item):
    """Check this revision's files without copying/normalizing its game mesh."""
    value = _installed_manifest(DIRECTORY / _revision_id(item) / "item.json", normalize=False)
    return bool(value and value.get("store_id") == item["id"]
                and value.get("store_sha256") == item["sha256"])


def remove(item_id):
    """Delete one local downloaded revision; never bundled art or Neon data."""
    if not isinstance(item_id, str) or not _ITEM_ID.fullmatch(item_id):
        raise ValueError("Only downloaded cosmetics can be deleted.")
    with _LOCK:
        folder = DIRECTORY / item_id
        if folder.is_symlink() or folder.resolve().parent != DIRECTORY.resolve():
            raise ValueError("Invalid downloaded cosmetic directory.")
        if not folder.exists():
            return False
        manifest = json.loads((folder / "item.json").read_text())
        if manifest.get("id") != item_id:
            raise ValueError("The downloaded cosmetic metadata is invalid.")
        shutil.rmtree(folder)
        from . import cosmetics
        cosmetics.invalidate_cache()
        return True


def cached_thumbnail(item_id, *, pet_rig=False):
    """Read the small PNG stored with this installed revision."""
    if not _ITEM_ID.fullmatch(item_id):
        return None
    try:
        name = ".thumbnail-pet-v2.png" if pet_rig else _THUMBNAIL
        with (DIRECTORY / item_id / name).open("rb") as source:
            data = source.read(MAX_THUMBNAIL_BYTES + 1)
        if len(data) > MAX_THUMBNAIL_BYTES:
            return None
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or max(image.size) > 128:
                return None
            image.verify()
        return data
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def cache_thumbnail(item_id, data, *, pet_rig=False):
    """Keep a thumbnail for an older download after a cache hit or a render."""
    if not _ITEM_ID.fullmatch(item_id) or not 0 < len(data) <= MAX_THUMBNAIL_BYTES:
        return
    with _LOCK:
        folder = DIRECTORY / item_id
        if folder.is_symlink() or not (folder / "item.json").is_file():
            return
        try:
            name = ".thumbnail-pet-v2.png" if pet_rig else _THUMBNAIL
            with tempfile.TemporaryDirectory(prefix=".thumbnail-", dir=folder) as temporary:
                stage = Path(temporary) / name
                stage.write_bytes(data)
                os.replace(stage, folder / name)
        except OSError:
            pass  # The thumbnail can still be shown this session.


def install(payload, metadata, *, thumbnail=None):
    package = read(payload)
    if package["kind"] != metadata["kind"]:
        raise ValueError("The downloaded model kind changed.")
    if hashlib.sha256(payload).hexdigest() != metadata["sha256"]:
        raise ValueError("The downloaded model checksum changed.")
    with _LOCK:
        existing = installed(metadata)
        if existing:
            return existing
        # Versioned ids preserve equipped older revisions and cannot replace bundled art.
        item = copy.deepcopy(package["item"])
        item_id = _revision_id(metadata)
        item.update(id=item_id, name=metadata["name"], blurb=metadata["description"],
                    store_id=metadata["id"], store_sha256=metadata["sha256"])
        textures = validate(package)
        if item.get("flat"):
            item["flat"].update(id=item_id, name=metadata["name"])
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".import-", dir=DIRECTORY) as temporary:
            stage = Path(temporary) / item_id
            stage.mkdir()
            for name, data in textures.items():
                (stage / name).write_bytes(data)
            if thumbnail is not None:
                (stage / _THUMBNAIL).write_bytes(thumbnail)
            write_json(str(stage / "item.json"), item)
            os.replace(stage, DIRECTORY / item_id)
        from . import cosmetics
        cosmetics.invalidate_cache()
        return installed(metadata)


def sync_game(cfg, game_dir, *, mc_version=None, version_id=None, preload=False):
    """Stage the model data and texture resources read at Minecraft startup."""
    from . import cosmetics, game_options, packformat
    selected = {item_id for slot in KIND_SLOTS.values()
                if isinstance(item_id := cfg.get(f"active_{slot}_item"), str)}
    entries = [item for item in cosmetics.items() if item.get("_store_directory")
               and (preload or item["id"] in selected)]
    # The existing client loads this catalogue once. Give equipped items priority
    # if the local library exceeds its file size limit.
    entries.sort(key=lambda item: item["id"] not in selected)
    game = Path(game_dir)
    pack = game / "resourcepacks" / "cubeon-store"
    textures = pack / "assets/cubeon-client/textures/cosmetics"
    if not entries and not pack.exists() and not (game / "config/cubeon-store.json").exists():
        return
    options = game / "options.txt"
    packs = []
    if options.is_file():
        for line in options.read_text(encoding="utf-8").splitlines():
            if line.startswith("resourcePacks:"):
                packs = json.loads(line.partition(":")[2])
    if not isinstance(packs, list) or any(not isinstance(value, str) for value in packs):
        raise ValueError("The instance resource pack selection is invalid.")
    if entries:
        textures.mkdir(parents=True, exist_ok=True)
    catalog = {"items": [], "anchors": cosmetics.ANCHORS}
    models = catalog["items"]
    compact = (",", ":")
    remaining = MAX_GAME_CATALOG_BYTES - len(json.dumps(catalog, separators=compact))
    for original in entries:
        item = copy.deepcopy(original)
        directory = Path(item.pop("_store_directory"))
        files = []
        for model in (item, item.get("flat")):
            if not model:
                continue
            model.pop("_store_directory", None)
            stem = item["id"] + ("_flat" if model is not item else "")
            for key, suffix in (("texture", ".png"), ("emissive_texture", "_glow.png")):
                if model.get(key):
                    files.append((directory / model[key], textures / (stem + suffix)))
                    model[key] = stem + suffix
        cost = len(json.dumps(item, separators=compact)) + 1
        if cost > remaining:
            if item["id"] in selected:
                raise ValueError("The equipped Store cosmetics exceed Minecraft's catalogue limit.")
            continue
        for source, path in files:
            data = source.read_bytes()
            if path.is_file() and path.read_bytes() == data:
                continue
            fd, temporary = tempfile.mkstemp(prefix=".texture-", dir=textures)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        remaining -= cost
        models.append(item)
    from .versions import resolve_mc_version
    version_id = version_id or cfg.get("last_version")
    mc_version = mc_version or resolve_mc_version(version_id or "")
    fmt = packformat.resource_format_for(mc_version, version_id) or 15
    section = {"description": "Downloaded Cubeon cosmetics", "pack_format": fmt}
    if fmt >= packformat.SUPPORTED_FORMATS_DEPRECATED_SINCE:
        section.update(min_format=fmt, max_format=fmt)
    elif fmt >= packformat.SUPPORTED_FORMATS_SINCE:
        section["supported_formats"] = [fmt, fmt]
    if models:
        write_json(str(pack / "pack.mcmeta"), {"pack": section})
    write_json(str(game / "config/cubeon-store.json"), catalog, indent=None, separators=compact)
    if not models:
        if "file/cubeon-store" in packs:
            packs = [name for name in packs if name != "file/cubeon-store"]
            game_options._set_options(str(options), {"resourcePacks": json.dumps(packs)}, "Cosmetics", allow_missing=True)
    elif "file/cubeon-store" not in packs:
        packs.append("file/cubeon-store")
        game_options._set_options(str(options), {"resourcePacks": json.dumps(packs)}, "Cosmetics", allow_missing=True)
        if not options.is_file() or not any(
                line.startswith("resourcePacks:")
                and "file/cubeon-store" in json.loads(line.partition(":")[2])
                for line in options.read_text(encoding="utf-8").splitlines()):
            raise OSError("Could not enable the downloaded cosmetics resource pack.")
    wanted_textures = {model[key] for item in models for model in (item, item.get("flat")) if model
                       for key in ("texture", "emissive_texture") if model.get(key)}
    if textures.is_dir():
        for path in textures.iterdir():
            if (re.fullmatch(r"store_[a-f0-9]{32}(?:_flat)?(?:_glow)?\.png", path.name)
                    and path.name not in wanted_textures and (path.is_file() or path.is_symlink())):
                path.unlink()
