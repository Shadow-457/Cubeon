"""
Custom cape uploads - stores user-supplied cape images locally, renders a
preview of the cape's visible face, and syncs the active cape into
CustomSkinLoader's LocalSkin/capes folder so it can show up in-game.

This is the cape counterpart to cubeon/skins.py and follows that module's
shape deliberately (same validate -> add -> set-active -> sync flow), so
the two read the same and the Profile/skin UI can drive them with one
pattern.

HOW A CAPE REACHES THE GAME (and who wins)
Same mechanism as local skins: Cubeon writes the active cape to
    .minecraft/CustomSkinLoader/LocalSkin/capes/<USERNAME>.png
which the CubeonLocalSkin source reads - registered by cubeon/csl.py with a
load-order contract that puts it AHEAD of the Worker API, so:

    custom cape set    -> your upload wins the cape slot
    no custom cape     -> the bundled Cubeon cape shows locally, even offline

That ordering is entirely a csl.py concern (see the ORDER CONTRACT comment
above EXTRALIST_ENTRIES there); this module only stores the file and puts it
where CSL can find it.

Other players receive a small still of the selected cape through the existing
CustomSkinLoader profile. The local player's texture retains its resolution
and animation.

FLEXIBLE INPUT (2026-09-07)
Any image Pillow can read is accepted (PNG/JPEG/WebP/GIF/BMP...). The file
only has to be a real, decodable image; shape is not a precondition:

  * Already cape-shaped (2:1, power-of-two width) -> kept as-is, up to 1024x512.
  * Flat animations are fitted to the outer face with an opaque black backing
    and edges. Flat stills use both faces. The artwork and frame count determine
    the available resolution.

"""
import json
import io
import os
from functools import lru_cache
import re
import shutil
import uuid
import tempfile
import threading

from math import isqrt

from PIL import Image

from .paths import CAPES_DIR, CSL_LOCAL_CAPES_DIR
from .config import save_config

# PyInstaller preserves the package's __file__ under _MEIPASS; its parent
# contains bundled assets in both the AppImage and standalone layouts.
_DEFAULT_CAPE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "assets", "capes", "cubeon_cape.png")

# Metadata lives inside CAPES_DIR (no separate paths.py constant needed) - the
# same {"filename", "name"} record list skins.py keeps, minus the slim flag
# (that's a skin-model concept; capes have no arm width).
CAPES_META_PATH = os.path.join(CAPES_DIR, "capes.json")
BUILTIN_CAPES_DIR = os.path.join(os.path.dirname(_DEFAULT_CAPE_PATH), "builtin")

# Vanilla capes are 64x32. Modern "HD" capes keep the same 2:1 layout scaled
# up to a power-of-two width, so accept those too - the preview/sync math is
# ratio-relative and handles any of them.
_VALID_CAPE_WIDTHS = {64, 128, 256, 512, 1024}
_MAX_CAPE_WIDTH = max(_VALID_CAPE_WIDTHS)
PEER_CAPE_WIDTH = 128

# Hard input limit. Real capes are tiny; anything past this is either a
# camera photo or an accident, and both are better rejected than decoded.
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_ANIMATION_FRAMES = 500
MAX_SOURCE_PIXELS = 16_000_000
MAX_DECODED_PIXELS = 64_000_000
MAX_ANIMATION_PIXELS = 16 * 1024 * 1024
MAX_ANIMATION_BYTES = 32 * 1024 * 1024
_MAX_PREVIEW_PIXELS = 1_500_000
_LOCK = threading.RLock()



from .paths import instance_csl_path

def _load_capes_meta() -> dict:
    if os.path.exists(CAPES_META_PATH):
        try:
            with open(CAPES_META_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {"capes": []}  # list of {"filename", "name"}


def _save_capes_meta(meta: dict) -> None:
    from .atomicio import write_json
    write_json(CAPES_META_PATH, meta)


def _is_cape_sheet(w: int, h: int) -> bool:
    return w >= 64 and w == h * 2 and (w & (w - 1)) == 0


def _frame_sheet_size(w: int, h: int, frame_count: int) -> tuple[int, int]:
    """Choose one sheet resolution for the whole animation."""
    if _is_cape_sheet(w, h):
        if w > _MAX_CAPE_WIDTH:
            raise ValueError("Cape sheets can be up to 1024×512.")
        preferred = w
    else:
        preferred = next(
            (width for width in sorted(_VALID_CAPE_WIDTHS)
             if w <= 10 * (width // 64) and h <= 16 * (width // 64)),
            _MAX_CAPE_WIDTH,
        )
    for width in sorted(_VALID_CAPE_WIDTHS, reverse=True):
        if width <= preferred and frame_count * width * (width // 2) <= MAX_ANIMATION_PIXELS:
            return width, width // 2
    raise ValueError("Choose an animation with fewer frames.")


def _black_backing(sheet: Image.Image) -> None:
    n = sheet.width // 64
    for bounds in ((12, 1, 22, 17), (0, 1, 1, 17), (11, 1, 12, 17),
                   (1, 0, 11, 1), (11, 0, 21, 1)):
        sheet.paste((0, 0, 0, 255), tuple(value * n for value in bounds))


def _to_cape_sheet(img: Image.Image, size: tuple[int, int], *, black_back=False) -> Image.Image:
    img = img.convert("RGBA")
    w, h = img.size
    if _is_cape_sheet(w, h):
        return img if img.size == size else img.resize(size, Image.Resampling.BOX)

    sheet = Image.new("RGBA", size)
    n = size[0] // 64
    panel_w, panel_h = 10 * n, 16 * n
    scale = min(panel_w / w, panel_h / h)
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    fitted = img.resize((tw, th), Image.LANCZOS if scale < 1 else Image.NEAREST)
    x, y = (panel_w - tw) // 2, (panel_h - th) // 2
    sheet.paste(fitted, (n + x, n + y))
    if black_back:
        _black_backing(sheet)
    else:
        sheet.paste(fitted, (12 * n + x, n + y))
    return sheet


def validate_cape_file(path: str) -> tuple[bool, str]:
    """Checks the file is something we can turn into a cape.

    Deliberately liberal: ANY decodable image is valid (see module docstring
    - non-cape shapes are auto-fitted, not rejected). The only failures are
    "not an image", "unreadable", and "absurdly large".
    """
    try:
        _decode_cape(path)
        return True, ""
    except ValueError as error:
        return False, str(error)


def _decode_cape(path):
    """Decode composited frames before publishing any library files."""
    try:
        if os.path.getsize(path) > MAX_SOURCE_BYTES:
            raise ValueError("That file is too large (over 8 MB).")
        with Image.open(path) as source:
            pixels = source.width * source.height
            if pixels > MAX_SOURCE_PIXELS:
                raise ValueError("Choose an image with fewer than 16 million pixels.")
            count = source.n_frames if source.format in {"GIF", "PNG", "WEBP"} else 1
            # APNG may contain a separate fallback image outside the animation.
            start = int(source.format == "PNG" and bool(source.info.get("default_image")))
            frame_count = count - start
            if frame_count < 1:
                raise ValueError("That cape has no readable frames.")
            if frame_count > MAX_ANIMATION_FRAMES:
                raise ValueError(f"A cape can have up to {MAX_ANIMATION_FRAMES} frames.")
            size = _frame_sheet_size(source.width, source.height, frame_count)
            black_back = frame_count > 1 and not _is_cape_sheet(source.width, source.height)
            if pixels * count > MAX_DECODED_PIXELS:
                raise ValueError("Choose a shorter animation or one with smaller source frames.")
            frames, durations = [], []
            loop = source.info.get("loop") if frame_count > 1 else None
            if source.format != "GIF" and loop:
                # The manifest stores GIF repeat counts. APNG and WebP count plays.
                loop = loop - 1 or None
            if loop is not None and not 0 <= loop <= 65535:
                raise ValueError("Choose an animation with at most 65,535 repeats.")
            for index in range(start, count):
                source.seek(index)
                frames.append(_to_cape_sheet(source, size, black_back=black_back))
                durations.append(max(10, min(655350, round(source.info.get("duration", 100) or 100))))
            return frames, durations, loop, black_back
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("Couldn't read that cape image.") from error


def _write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".cubeon-cape-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _png_bytes(image):
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def _gif_bytes(frames, durations, loop):
    indexed = []
    for frame in frames:
        picture = frame.convert("RGB").quantize(colors=255)
        picture.putpalette(picture.getpalette()[:765] + [0, 0, 0])
        picture.paste(255, mask=frame.getchannel("A").point(lambda alpha: 255 if alpha < 128 else 0))
        indexed.append(picture)
    output = io.BytesIO()
    indexed[0].save(output, "GIF", save_all=True, append_images=indexed[1:],
                    duration=durations, disposal=2, transparency=255, background=255, optimize=False,
                    **({"loop": loop} if loop is not None else {}))
    return output.getvalue()


def _animation_files(path, frames, durations, loop, layout):
    width, height = frames[0].size
    atlas = Image.new("RGBA", (width, height * len(frames)))
    for index, frame in enumerate(frames):
        atlas.paste(frame, (0, index * height))
    files = {path: _png_bytes(frames[0]), path + ".frames.png": _png_bytes(atlas),
             path + ".gif": _gif_bytes(frames, durations, loop),
             path + ".frames.json": json.dumps({"schema": 1, "count": len(frames),
                 "width": width, "height": height, "durations": durations, "loop": loop,
                 "layout": layout}).encode("utf-8")}
    if any(len(data) > MAX_ANIMATION_BYTES for data in files.values()):
        raise ValueError("Choose a shorter or simpler animation (each saved cape file must fit in 32 MB).")
    return files


def animation_info(filename):
    """Small validated manifest; frames stay on disk outside HTTP responses."""
    path = get_cape_path(filename) + ".frames.json"
    try:
        if os.path.islink(path) or os.path.getsize(path) > 64 * 1024:
            raise ValueError("That animated cape needs to be imported again.")
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise ValueError("That animated cape needs to be imported again.") from error
    if (not isinstance(data, dict) or data.get("schema") != 1
            or type(data.get("count")) is not int or not 2 <= data["count"] <= MAX_ANIMATION_FRAMES
            or type(data.get("width")) is not int or data["width"] not in _VALID_CAPE_WIDTHS
            or type(data.get("height")) is not int or data["height"] != data["width"] // 2
            or data["width"] * data["height"] * data["count"] > MAX_ANIMATION_PIXELS
            or not isinstance(data.get("durations"), list) or len(data["durations"]) != data["count"]
            or any(type(d) is not int or not 10 <= d <= 655350 for d in data["durations"])
            or data.get("loop") is not None and (type(data["loop"]) is not int or not 0 <= data["loop"] <= 65535)):
        raise ValueError("That animated cape needs to be imported again.")
    return data


def _legacy_flat_frame(frame):
    """Recognize the old flat importer by matching faces and empty padding."""
    n = frame.width // 64
    outer = frame.crop((n, n, 11 * n, 17 * n))
    inner = frame.crop((12 * n, n, 22 * n, 17 * n))
    if outer.tobytes() != inner.tobytes():
        return False
    alpha = frame.getchannel("A")
    unused = ((0, 0, 64, 1), (0, 17, 64, 32), (0, 1, 1, 17),
              (11, 1, 12, 17), (22, 1, 64, 17))
    return not any(alpha.crop(tuple(value * n for value in bounds)).getbbox() for bounds in unused)


def _repair_legacy_animation(filename, path):
    if is_builtin_cape(filename) or os.path.islink(path):
        return
    with _LOCK:
        info = animation_info(filename)
        if not info or "layout" in info:
            return
        entry = next((item for item in _load_capes_meta()["capes"]
                      if isinstance(item, dict) and item.get("filename") == filename), None)
        if not entry or entry.get("store_id"):
            return
        atlas_path = path + ".frames.png"
        if os.path.islink(atlas_path) or os.path.getsize(atlas_path) > MAX_ANIMATION_BYTES:
            return
        width, height = info["width"], info["height"]
        frames = []
        with Image.open(atlas_path) as atlas:
            if atlas.format != "PNG" or atlas.size != (width, height * info["count"]):
                return
            for i in range(info["count"]):
                frame = atlas.crop((0, i * height, width, (i + 1) * height)).convert("RGBA")
                if not _legacy_flat_frame(frame):
                    info["layout"] = "sheet"
                    _write_bytes(path + ".frames.json", json.dumps(info).encode("utf-8"))
                    return
                _black_backing(frame)
                frames.append(frame)
        files = _animation_files(path, frames, info["durations"], info.get("loop"), "black-back")
        with tempfile.TemporaryDirectory(prefix=".cape-backup-", dir=CAPES_DIR) as backup:
            originals = {}
            for index, file in enumerate(files):
                if os.path.islink(file) or os.path.getsize(file) > MAX_ANIMATION_BYTES:
                    return
                originals[file] = os.path.join(backup, str(index))
                shutil.copyfile(file, originals[file])
            written = []
            try:
                for file, data in files.items():
                    _write_bytes(file, data)
                    written.append(file)
            except OSError:
                for file in reversed(written):
                    os.replace(originals[file], file)
                raise


def list_custom_capes() -> list[dict]:
    with _LOCK:
        return _load_capes_meta()["capes"]


@lru_cache(maxsize=8)
def _builtin_catalogue(folder):
    try:
        path = os.path.join(folder, "catalog.json")
        if os.path.getsize(path) > 64 * 1024:
            return ()
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or data.get("schema") != 1:
            return ()
        entries = data.get("capes")
        if not isinstance(entries, list) or len(entries) > 64:
            return ()
        return tuple({"filename": entry["filename"], "name": entry["name"][:80],
                      "animated": entry.get("animated") is True, "builtin": True}
                     for entry in entries if isinstance(entry, dict)
                     and isinstance(entry.get("name"), str)
                     and isinstance(entry.get("filename"), str)
                     and re.fullmatch(r"builtin_[a-z0-9_]+\.png", entry["filename"]))
    except (OSError, ValueError):
        return ()


def list_builtin_capes() -> list[dict]:
    return [dict(entry) for entry in _builtin_catalogue(BUILTIN_CAPES_DIR)]


def is_builtin_cape(filename) -> bool:
    return any(entry["filename"] == filename for entry in list_builtin_capes())


def list_capes() -> list[dict]:
    builtins = list_builtin_capes()
    reserved = {entry["filename"] for entry in builtins}
    return builtins + [entry for entry in list_custom_capes()
                       if isinstance(entry, dict) and entry.get("filename") not in reserved]


def get_cape_path(filename: str) -> str:
    custom = get_custom_cape_path(filename)
    return os.path.join(BUILTIN_CAPES_DIR, filename) if is_builtin_cape(filename) else custom


def _peer_still(frame: Image.Image, *, black_back=False) -> bytes | None:
    width = min(frame.width, PEER_CAPE_WIDTH)
    sheet = frame.convert("RGBA")
    if width != frame.width:
        # Integer scaling keeps the Minecraft UV edges aligned.
        sheet = sheet.resize((width, width // 2), Image.Resampling.BOX)
    n = width // 64
    alpha = sheet.getchannel("A")
    faces = (1,) if black_back else (1, 12)
    if not any(alpha.crop((x * n, n, (x + 10) * n, 17 * n)).getbbox() for x in faces):
        return None
    sheet.info.clear()
    return _png_bytes(sheet)


def peer_cape_png(filename: str) -> bytes | None:
    """Return one visible, size-bounded frame for the multiplayer profile."""
    path = get_cape_path(filename)
    if os.path.islink(path) or os.path.getsize(path) > MAX_ANIMATION_BYTES:
        raise ValueError("Invalid cape file")
    try:
        info = animation_info(filename)
    except ValueError:
        info = None
    black_back = bool(info and info.get("layout") == "black-back")
    with Image.open(path) as first:
        if first.format != "PNG" or first.width not in _VALID_CAPE_WIDTHS or first.height * 2 != first.width:
            raise ValueError("Invalid cape sheet")
        result = _peer_still(first, black_back=black_back)
    if result is not None:
        return result

    if not info:
        return None
    atlas_path = path + ".frames.png"
    if os.path.islink(atlas_path) or os.path.getsize(atlas_path) > MAX_ANIMATION_BYTES:
        raise ValueError("Invalid cape atlas")
    height = info["height"]
    with Image.open(atlas_path) as atlas:
        if atlas.format != "PNG" or atlas.size != (info["width"], height * info["count"]):
            raise ValueError("Invalid cape atlas")
        for index in range(1, info["count"]):
            frame = atlas.crop((0, index * height, atlas.width, (index + 1) * height))
            result = _peer_still(frame, black_back=black_back)
            if result is not None:
                return result
    return None


def add_custom_cape(src_path: str, display_name: str, *, store_id: str | None = None,
                    store_sha256: str | None = None) -> dict:
    """Copies a validated image into CAPES_DIR as a real cape layout.

    Returns the new cape's metadata entry ({"filename", "name"}).
    """
    frames, durations, loop, black_back = _decode_cape(src_path)
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", display_name.strip())[:64] or "cape"
    filename = f"{safe_name}_{uuid.uuid4().hex[:8]}.png"
    os.makedirs(CAPES_DIR, exist_ok=True)
    dest = os.path.join(CAPES_DIR, filename)
    entry = {"filename": filename, "name": display_name.strip()[:80] or safe_name}
    width = frames[0].width
    if width > 64:
        entry["width"] = width
    if store_id is not None:
        if (not re.fullmatch(r"[a-z][a-z0-9_-]{2,63}", store_id) or
                not isinstance(store_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", store_sha256)):
            raise ValueError("Invalid store cape identity.")
        entry.update(store_id=store_id, store_sha256=store_sha256)
    if len(frames) > 1:
        files = _animation_files(dest, frames, durations, loop, "black-back" if black_back else "sheet")
        entry["animated"] = True
    else:
        files = {dest: _png_bytes(frames[0])}
    with _LOCK:
        try:
            for path, data in files.items():
                _write_bytes(path, data)
            meta = _load_capes_meta()
            meta["capes"].append(entry)
            _save_capes_meta(meta)
        except Exception:
            for path in files:
                if os.path.isfile(path):
                    os.remove(path)
            raise
    return entry


def delete_custom_cape(filename: str) -> None:
    if is_builtin_cape(filename):
        raise ValueError("Built-in capes cannot be deleted.")
    path = os.path.join(CAPES_DIR, filename)
    get_custom_cape_path(filename)  # validate before changing metadata
    with _LOCK:
        meta = _load_capes_meta()
        meta["capes"] = [c for c in meta["capes"] if c["filename"] != filename]
        _save_capes_meta(meta)
        for suffix in ("", ".frames.png", ".frames.json", ".gif"):
            try:
                os.remove(path + suffix)
            except FileNotFoundError:
                pass


def get_custom_cape_path(filename: str) -> str:
    if (not isinstance(filename, str) or not filename.endswith(".png")
            or filename.startswith(".") or any(c in filename for c in "/\\\x00")):
        raise ValueError("Choose a cape from your library.")
    return os.path.join(CAPES_DIR, filename)


def set_active_cape(cfg: dict, filename: str | None) -> None:
    if filename is not None:
        path = get_cape_path(filename)
        if not os.path.isfile(path) or os.path.islink(path):
            raise ValueError("That cape is no longer in your library.")
        info = animation_info(filename)
        entry = next((entry for entry in list_capes() if entry.get("filename") == filename), {})
        if entry.get("animated") and info is None:
            raise ValueError("That animated cape needs to be imported again.")
        if info:
            atlas = path + ".frames.png"
            try:
                if os.path.islink(atlas) or os.path.getsize(atlas) > MAX_ANIMATION_BYTES:
                    raise ValueError("Invalid animation atlas")
                with Image.open(atlas) as image:
                    if image.format != "PNG" or image.size != (info["width"], info["height"] * info["count"]):
                        raise ValueError("Invalid animation atlas")
                    image.verify()
            except (OSError, ValueError) as error:
                raise ValueError("That animated cape needs to be imported again.") from error
    _set_selection(cfg, {"active_cape": filename, "hide_cubeon_cape": False})


def set_hide_cubeon_cape(cfg: dict, hide: bool) -> None:
    """The Cape pane's "None": hide the shared cape on THIS player's screen.

    A custom cape always wins when one is selected, so choosing None clears it.
    The transparent LocalSkin cape takes priority in this client's CSL load
    order. The existing public cape stays visible to other players.
    """
    changes = {"hide_cubeon_cape": bool(hide)}
    if hide:
        changes["active_cape"] = None
    _set_selection(cfg, changes)


def _set_selection(cfg, changes):
    """A failed configuration save restores the prior cape and owned mirrors."""
    with _LOCK:
        keys = ("active_cape", "hide_cubeon_cape", "csl_synced_cape_name")
        before = {key: cfg[key] for key in keys if key in cfg}
        mirrors = {}
        folder = instance_csl_path(CSL_LOCAL_CAPES_DIR)
        for name in (cfg.get("username"), cfg.get("csl_synced_cape_name")):
            if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_]{3,16}", name):
                path = os.path.join(folder, name + ".png")
                if os.path.isfile(path):
                    with open(path, "rb") as stream:
                        mirrors[path] = stream.read()
                else:
                    mirrors[path] = None
        try:
            cfg.update(changes)
            sync_local_cape_to_csl(cfg)
            save_config(cfg)
        except Exception:
            for key in keys:
                if key in before:
                    cfg[key] = before[key]
                else:
                    cfg.pop(key, None)
            for path, data in mirrors.items():
                if data is None:
                    if os.path.isfile(path):
                        os.remove(path)
                else:
                    _write_bytes(path, data)
            raise
        if cfg.get("manage_skin_mod", True) and not cfg.get("hide_cubeon_cape"):
            from .skins import _publish_skin_async
            _publish_skin_async(cfg)


def sync_local_cape_to_csl(cfg: dict) -> None:
    """Mirrors the active cape into CustomSkinLoader's LocalSkin/capes folder
    as <USERNAME>.png - the exact path CSL's LocalSkin source reads.

    Call this whenever the active cape *or* the username changes: offline
    accounts are keyed off the username, so a rename means CSL looks up a
    different file. Best-effort - a failure here must never block an upload.
    Uses its own cfg bookkeeping key (csl_synced_cape_name) so it never
    collides with the skin sync's csl_synced_name.

    When ``hide_cubeon_cape`` is on (and no custom cape is selected) this writes
    a fully transparent cape instead. CSL's LocalSkin source is ahead of the
    Worker source, so the transparent cape wins the slot and the shared Cubeon
    cape disappears from this player's screen only.

    The default cape is bundled too: this player's cape must not depend on a
    successful heartbeat or remote texture download. Friends still use the API.
    """
    username = (cfg.get("username") or "").strip()
    filename = cfg.get("active_cape")
    hide = bool(cfg.get("hide_cubeon_cape"))
    previous = cfg.get("csl_synced_cape_name")
    use_default = not (filename or hide) and cfg.get("manage_skin_mod", True)

    # Clean up the file we last wrote if the name changed (a rename would
    # otherwise strand <OLDNAME>.png) or there's nothing to wear anymore. Only
    # ever remove a name this launcher recorded writing, so a cape the user
    # dropped into LocalSkin by hand is never clobbered.
    if previous and (previous != username or not (filename or hide or use_default)):
        _remove_local_cape(previous)
        cfg["csl_synced_cape_name"] = None

    if not username:
        return

    try:
        os.makedirs(instance_csl_path(CSL_LOCAL_CAPES_DIR), exist_ok=True)
        dest = os.path.join(instance_csl_path(CSL_LOCAL_CAPES_DIR), f"{username}.png")
        if filename:
            src = get_cape_path(filename)
            if not os.path.isfile(src):
                return
            try:
                _repair_legacy_animation(filename, src)
            except (OSError, ValueError):
                pass  # An old preview can still provide a usable still.
            with open(src, "rb") as source:
                _write_bytes(dest, source.read())
        elif hide:
            _write_bytes(dest, _png_bytes(_transparent_cape_sheet()))
        elif use_default:
            # Respect a cape placed here by hand, just as the skin mirror does.
            if previous != username and os.path.isfile(dest):
                return
            with open(_DEFAULT_CAPE_PATH, "rb") as source:
                data = source.read()
            try:
                with open(dest, "rb") as current:
                    unchanged = current.read() == data
            except FileNotFoundError:
                unchanged = False
            if not unchanged:
                # Publish a complete texture; CSL can read while sync runs.
                import tempfile
                fd, tmp = tempfile.mkstemp(prefix=".cubeon-cape-", suffix=".tmp",
                                           dir=instance_csl_path(CSL_LOCAL_CAPES_DIR))
                try:
                    with os.fdopen(fd, "wb") as output:
                        output.write(data)
                    os.replace(tmp, dest)
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
        else:
            return
        cfg["csl_synced_cape_name"] = username
    except OSError:
        pass


def _transparent_cape_sheet() -> Image.Image:
    """A vanilla-sized, fully transparent cape sheet: the "no cape" texture."""
    return Image.new("RGBA", (64, 32), (0, 0, 0, 0))


def _remove_local_cape(username: str) -> None:
    try:
        path = os.path.join(instance_csl_path(CSL_LOCAL_CAPES_DIR), f"{username}.png")
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def render_cape_preview(filename: str, out_path: str, scale: int = 10) -> str:
    """Renders the visible back face of the cape as a crisp pixel-art preview.

    In the 64x32 cape layout the outer back panel is the 10x16 region at
    (1,1). HD capes scale that layout by width/64, so the crop is computed
    relative to the sheet's own resolution and always grabs the same panel.
    """
    src_path = get_cape_path(filename)
    info = animation_info(filename)
    if info:
        scale = min(scale, max(1, isqrt(_MAX_PREVIEW_PIXELS // (160 * info["count"]))))
        with Image.open(src_path + ".frames.png") as source:
            frames = []
            n = info["width"] // 64
            for index in range(info["count"]):
                y = index * info["height"]
                back = source.crop((n, y + n, 11 * n, y + 17 * n)).convert("RGBA")
                frames.append(back.resize((10 * scale, 16 * scale), Image.Resampling.NEAREST))
        _write_bytes(out_path, _gif_bytes(frames, info["durations"], info["loop"]))
        return out_path
    with Image.open(src_path) as img:
        img = img.convert("RGBA")
        n = max(1, img.width // 64)  # HD scale factor (1 for a vanilla 64x32)
        back = img.crop((1 * n, 1 * n, 11 * n, 17 * n))
        back = back.resize((10 * scale, 16 * scale), Image.NEAREST)
        back.save(out_path)
    return out_path
