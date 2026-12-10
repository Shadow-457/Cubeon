"""
Custom skin uploads - stores user-supplied skin PNGs locally and renders
a real front-view body preview from the actual pixels (no external API).

IMPORTANT: because this launcher uses offline/cracked auth (no Mojang
session), vanilla Minecraft has no server to fetch a custom skin from -
the game always shows the built-in Steve/Alex model for offline players.
Getting an uploaded skin to show up in-game therefore requires the
client-side CustomSkinLoader (CSL) mod, which cubeon/csl.py installs
automatically at launch.

Two separate mechanisms, and the difference matters:

  * LocalSkin (this module) - CSL reads
    .minecraft/CustomSkinLoader/LocalSkin/skins/<USERNAME>.png. Works with
    no network, but per CSL's own docs "LocalSkin won't be seen by others",
    so it only changes what *you* see.
  * The network identity API (this module too) - what makes other Cubeon
    players see each other's *skins*. The Worker
    (worker/cubeon-skins.js) anchors every skin to this machine's persistent
    public_uuid (auth_key.json), while the in-game username is just an
    ephemeral pointer: Username -> UUID -> skin texture. Writes are
    authorized with the machine's private secret_token as a Bearer header -
    the Worker stores only its SHA-256 - so knowing someone's public UUID is
    not enough to hijack their skin. Two calls:
      POST /api/heartbeat  {username, uuid}  -> claims/verifies UUID ownership,
                                              repoints <username> at it
      POST /api/skin       {uuid, model,
                            skin(base64)}    -> publishes the composed sheet
    _publish_skin() below fires both, write-frugally. See
    docs/phase1-skins-capes.md. (That doc now lives under agents/, at
    agents/docs/phase1-skins-capes.md.)

So the LocalSkin sync here still runs - it's what shows a player their OWN
skin instantly and offline, even before any upload lands - and the composed
sheet is ALSO published to the network so friends see it too. The LocalSkin
filename must be exactly <USERNAME>.png or CSL ignores it. Choosing "None"
writes the built-in Steve sheet (not an empty file) so it also overrides a
previously published Worker skin on this screen; the Worker copy is left
untouched because it has no delete route.

One thing to know if you touch this: writing the file is necessary but not
sufficient. CSL queries Mojang (priority 100) *before* LocalSkin (710), and
Mojang resolves skins by username even for offline players - so without the
ExtraList entry cubeon/csl.py registers, a user whose name matches a real
premium account would silently get that account's skin instead of this file.
"""
import logging

import base64
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import uuid

# `requests` costs ~97ms to import; this module is on the startup path but
# only touches the network when the user browses/downloads. Lazy so the
# window appears sooner - `requests.get(...)` call sites are unchanged.
from .lazy import LazyModule
requests = LazyModule("requests")
from PIL import Image

from .paths import (
    SKINS_DIR, SKINS_META_PATH, CSL_LOCAL_SKINS_DIR, CUBEON_HOME,
)
from .config import save_config, stable_secret, stable_uuid
from . import csl

_VALID_SKIN_SIZES = {(64, 64), (64, 32)}


# --- Base-skin composition ---------------------------------------------------
# The sheet that should currently be in-game: the active custom skin, or a
# bundled Steve default so an otherwise-vanilla player still gets the
# shared Cubeon cape via CSL. (This used to live in cubeon/cosmetics.py and
# bake a pixel hat on top; hats were removed - 2026-09-16.)

# Match capes.py's asset resolution in source and PyInstaller builds.
_DEFAULT_STEVE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "assets", "skins", "steve.png")


from .paths import instance_csl_path

def default_base_skin() -> Image.Image:
    """Minecraft's bundled classic-arm Steve texture, as an independent sheet."""
    with Image.open(_DEFAULT_STEVE_PATH) as sheet:
        return sheet.convert("RGBA")


def _base_skin_for(cfg) -> Image.Image:
    """The active custom skin if there is one on disk, else the built-in
    default."""
    filename = cfg.get("active_skin")
    if filename:
        path = os.path.join(SKINS_DIR, filename)
        if os.path.isfile(path):
            try:
                with Image.open(path) as sheet:
                    return sheet.convert("RGBA")
            except OSError:
                pass
    return default_base_skin()


def compose_skin(cfg) -> Image.Image:
    """The full skin sheet that should currently be in-game: the active
    skin, or the built-in default Steve when none is set."""
    return _base_skin_for(cfg)


# --- Network identity + skin publishing -------------------------------------
# Timeout kept short: publishing runs on a background thread that must never
# outlive interest in it, and a hung upload should die quietly, not linger.
_NET_TIMEOUT = 8.0
_HEARTBEAT_URL = csl.CUBEON_API_BASE + "/api/heartbeat"
_UPLOAD_URL = csl.CUBEON_API_BASE + "/api/skin"
_REPORT_URL = csl.CUBEON_API_BASE + "/report"

# Records the last state we successfully pushed (username + uuid + content
# hash + model + API base). It lives in its OWN file, deliberately NOT in
# config.json: the publish runs on a background thread, and writing config
# from there would race the main thread's save_config(). Its whole job is
# write-frugality - free-tier KV writes are the scarce resource - so this
# marker turns "sync on every launch" into "only push what actually changed":
# a rename costs one heartbeat, a new PNG costs one upload, and an unchanged
# launch costs nothing.
_PUBLISH_STATE_PATH = os.path.join(CUBEON_HOME, "skin_net.json")

# Failure backoff: when the Worker is unreachable or erroring (e.g. free-tier
# KV writes exhausted for the day), don't hammer it on the next sync. The
# cooldown is written into skin_net.json alongside the success state, so it
# survives restarts. Failures back off from ten minutes with jitter; quota
# exhaustion waits for the UTC refill and Retry-After is respected.
_PUBLISH_FAIL_COOLDOWN = 600.0


def _publish_on_cooldown(state: dict) -> bool:
    """True while a recent publish failure says 'don't try yet'."""
    until = state.get("retry_not_before", 0)
    try:
        import math
        return math.isfinite(float(until)) and float(until) > time.time()
    except (TypeError, ValueError):
        return False


def _load_skins_meta() -> dict:
    if os.path.exists(SKINS_META_PATH):
        try:
            with open(SKINS_META_PATH, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {"skins": []}  # list of {"filename", "name", "slim"}


def _save_skins_meta(meta: dict) -> None:
    # Atomic: a crash mid-write used to corrupt skins.json and lose every
    # registered custom skin (the loader falls back to {"skins": []}).
    from .atomicio import write_json
    write_json(SKINS_META_PATH, meta)


def validate_skin_file(path: str) -> tuple[bool, str]:
    """Checks the file is a real PNG with a valid Minecraft skin size."""
    try:
        with Image.open(path) as img:
            if img.format != "PNG":
                return False, "Skin must be a PNG file"
            if img.size not in _VALID_SKIN_SIZES:
                return False, f"Invalid skin size {img.size}, must be 64x64 (or legacy 64x32)"
        return True, ""
    except Exception:
        return False, "Couldn't read that file as an image"


def list_custom_skins() -> list[dict]:
    return _load_skins_meta()["skins"]


def add_custom_skin(src_path: str, display_name: str,
                    model: str | None = None) -> dict:
    """Copies a validated skin PNG and registers its arm model.

    ``model`` is ``"slim"`` for Alex/3px arms, ``"classic"`` for
    Steve/4px arms, or ``None``/``"auto"`` to use the PNG heuristic. The
    explicit values exist because the PNG format itself does not carry the
    player's model choice; edited skins can therefore be impossible to infer
    from transparency alone.
    """
    ok, err = validate_skin_file(src_path)
    if not ok:
        raise ValueError(err)

    requested_model = (model or "auto").strip().lower()
    if requested_model not in {"auto", "slim", "classic"}:
        raise ValueError("Skin arm model must be auto, slim, or classic")
    with Image.open(src_path) as img:
        slim = (requested_model == "slim" or
                (requested_model == "auto" and
                 img.size == (64, 64) and _detect_slim_model(img)))
        normalized = _repair_transparent_base(img, slim=slim)

    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", display_name.strip()) or "skin"
    filename = f"{safe_name}_{uuid.uuid4().hex[:8]}.png"
    dest = os.path.join(SKINS_DIR, filename)
    # Copy through the launcher cache directory atomically. CSL and the
    # preview worker can inspect this folder while an upload is finishing; a
    # direct copy exposed half-written PNGs and produced intermittent broken
    # previews/skins.
    tmp = dest + ".uploading"
    try:
        normalized.save(tmp, format="PNG")
        os.replace(tmp, dest)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise

    meta = _load_skins_meta()
    entry = {
        "filename": filename,
        "name": display_name.strip() or safe_name,
        "slim": slim,
        # Keep the explicit choice: an edited Alex PNG can have opaque spare
        # arm columns, so re-detecting it later would wrongly turn it classic.
        "model": requested_model,
    }
    meta["skins"].append(entry)
    _save_skins_meta(meta)
    return entry


def _repair_transparent_base(img: Image.Image, *, slim: bool = False) -> Image.Image:
    """Return a valid RGBA sheet with holes removed from base geometry.

    Minecraft permits transparent pixels in the outer hat/jacket layer and in
    unused pixels outside slim arm cube nets, but not in the required base
    faces. Passing those holes through makes the game render large black gaps
    (especially down the back and outer arm). Fill only the required base
    rectangles from the built-in Steve sheet; preserve every outer-layer and
    slim-reserved pixel exactly. This is a repair, not a crop or resize, so
    uploaded coordinates and model proportions remain intact.
    """
    sheet = img.convert("RGBA")
    if sheet.size not in _VALID_SKIN_SIZES:
        return sheet
    fallback = default_base_skin()
    legacy = sheet.size == (64, 32)
    # A cube net has top/bottom above four side faces. Include the back and
    # side faces too, while preserving unused atlas pixels and outer layers.
    parts = [(0, 0, 8, 8, 8), (16, 16, 8, 12, 4),
             (0, 16, 4, 12, 4), (40, 16, 3 if slim and not legacy else 4, 12, 4)]
    if not legacy:
        parts.extend([(16, 48, 4, 12, 4), (32, 48, 3 if slim else 4, 12, 4)])
    regions = []
    for u, v, width, height, depth in parts:
        regions.extend([(u + depth, v, u + depth + 2 * width, v + depth),
                        (u, v + depth, u + 2 * (depth + width), v + depth + height)])
    for x0, y0, x1, y1 in regions:
        for y in range(y0, min(y1, sheet.height)):
            for x in range(x0, min(x1, sheet.width)):
                if sheet.getpixel((x, y))[3] == 0:
                    sheet.putpixel((x, y), fallback.getpixel((x, y)))
    return sheet


def _detect_slim_model(img: Image.Image) -> bool:
    """Detect slim arms from the unused edges of both complete cube nets.

    Alex uses 3px front/back faces and 4px sides. x=47 and x=39 are real
    side pixels, not reserved columns. The unused base rectangles sit past
    the back faces and the two 3px-wide top/bottom faces. Fully opaque edited
    sheets remain ambiguous and need an explicit model choice.
    """
    try:
        rgba = img.convert("RGBA")
        if rgba.size != (64, 64):
            return False
        reserved = ((54, 20, 56, 32), (50, 16, 52, 20),
                    (46, 52, 48, 64), (42, 48, 44, 52))
        return all(rgba.getpixel((x, y))[3] == 0
                   for x0, y0, x1, y1 in reserved
                   for y in range(y0, y1) for x in range(x0, x1))
    except Exception:
        return False


def delete_custom_skin(filename: str) -> None:
    meta = _load_skins_meta()
    meta["skins"] = [s for s in meta["skins"] if s["filename"] != filename]
    _save_skins_meta(meta)
    path = os.path.join(SKINS_DIR, filename)
    if os.path.exists(path):
        os.remove(path)


def get_custom_skin_path(filename: str) -> str:
    return os.path.join(SKINS_DIR, filename)


def set_active_skin(cfg: dict, filename: str | None) -> None:
    cfg["active_skin"] = filename
    # Sync before saving: the sync records which name it wrote under in cfg,
    # and that bookkeeping needs to land in the same save.
    sync_local_skin_to_csl(cfg)
    save_config(cfg)


def set_skin_model(cfg: dict, filename: str, model: str) -> bool:
    """Change an already uploaded skin's arm model without re-uploading it."""
    wanted = (model or "auto").strip().lower()
    if wanted not in {"auto", "slim", "classic"}:
        raise ValueError("Skin arm model must be auto, slim, or classic")
    meta = _load_skins_meta()
    entry = next((s for s in meta.get("skins", [])
                  if s.get("filename") == filename), None)
    if entry is None:
        return False
    entry["model"] = wanted
    if wanted == "slim":
        entry["slim"] = True
    elif wanted == "classic":
        entry["slim"] = False
    else:
        try:
            with Image.open(get_custom_skin_path(filename)) as image:
                entry["slim"] = image.size == (64, 64) and _detect_slim_model(image)
        except OSError:
            entry["slim"] = False
    _save_skins_meta(meta)
    if cfg.get("active_skin") == filename:
        sync_local_skin_to_csl(cfg)
        save_config(cfg)
    return True


def sync_local_skin_to_csl(cfg: dict) -> None:
    """Mirrors the active skin into CustomSkinLoader's LocalSkin folder as
    <USERNAME>.png - the exact path and filename CSL looks for.

    Call this whenever the active skin *or* the username changes: offline
    accounts are keyed entirely off the username, so a rename means CSL is
    looking up a different file.

    Only the local player sees a LocalSkin texture (see this module's
    docstring). Best-effort throughout - a failure here must never block the
    upload flow.
    """
    username = (cfg.get("username") or "").strip()
    filename = cfg.get("active_skin")
    previous = cfg.get("csl_synced_name")
    if not username:
        return

    # Clean up the file we last wrote if the name changed (otherwise a rename
    # leaves <OLDNAME>.png behind). Only ever delete a name this launcher
    # recorded writing, so a skin the user dropped into LocalSkin by hand is
    # never clobbered.
    if previous and previous != username:
        _remove_local_skin(previous)
        cfg["csl_synced_name"] = None

    target = os.path.join(instance_csl_path(CSL_LOCAL_SKINS_DIR), f"{username}.png")
    wrote_local = False

    if filename:
        src = get_custom_skin_path(filename) if filename else None
        if src is not None and not os.path.isfile(src):
            src = None
        if src is not None:
            try:
                os.makedirs(instance_csl_path(CSL_LOCAL_SKINS_DIR), exist_ok=True)
                # The composed sheet is what lands in CSL: the active skin
                # (or the built-in default when none is set).
                sheet = compose_skin(cfg)
                tmp = target + ".uploading"
                sheet.save(tmp, format="PNG")
                os.replace(tmp, target)
                cfg["csl_synced_name"] = username
                wrote_local = True
            except OSError:
                try:
                    os.remove(os.path.join(instance_csl_path(CSL_LOCAL_SKINS_DIR),
                                           f"{username}.png.uploading"))
                except OSError:
                    pass
    else:
        # Skin "None" must actually look like vanilla Steve/Alex. Removing the
        # LocalSkin file is not enough: if this machine ever published a skin,
        # CSL would fall through to the Worker and show that old skin again.
        # Write the built-in Steve sheet instead - visually the vanilla model -
        # unless the file was hand-dropped and never ours (respect that).
        ours = previous == username or not os.path.isfile(target)
        if ours:
            try:
                os.makedirs(instance_csl_path(CSL_LOCAL_SKINS_DIR), exist_ok=True)
                tmp = target + ".uploading"
                default_base_skin().save(tmp, format="PNG")
                os.replace(tmp, target)
                cfg["csl_synced_name"] = username
                wrote_local = True
            except OSError:
                try:
                    os.remove(os.path.join(instance_csl_path(CSL_LOCAL_SKINS_DIR),
                                           f"{username}.png.uploading"))
                except OSError:
                    pass

    # CSL's model="auto" is unreliable for edited skins with opaque spare
    # arm columns. Write the active skin's explicit model into Cubeon's own
    # load-list entry before Minecraft starts. "None" is classic Steve, so it
    # must not inherit a slim model left over from the previous skin.
    if wrote_local and cfg.get("manage_skin_mod", True):
        try:
            csl.set_localskin_model(
                "slim" if filename and _active_skin_is_slim(filename)
                else "default")
        except Exception:
            logging.getLogger(__name__).debug("could not set local skin model", exc_info=True)

    # --- Network identity sync: ALWAYS (with a username) ---------------------
    # Even a vanilla player heartbeats once on first launch and once per
    # rename, because the heartbeat creates pointer:<name> -> <uuid> - and
    # that pointer is what makes serveProfile hand them the shared cape.
    # Without it, default-Steve players would be capeless (and worse,
    # indistinguishable from non-Cubeon players). Gated on the master skin-
    # mod opt-out, best-effort, pushed onto a background thread so a slow
    # request never delays a launch or a click. _publish_skin decides what
    # actually goes over the wire (heartbeat only vs heartbeat + upload).
    if cfg.get("manage_skin_mod", True):
        _publish_skin_async(cfg)


def _remove_local_skin(username: str) -> None:
    try:
        path = os.path.join(instance_csl_path(CSL_LOCAL_SKINS_DIR), f"{username}.png")
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Network publishing - making OTHER players see this skin
#
# The Worker (worker/cubeon-skins.js) anchors skins to this machine's
# persistent public_uuid, with the username as an ephemeral pointer. Writes
# are Bearer-authorized by stable_secret(); the Worker keeps only its hash,
# so a leaked public UUID alone lets nobody hijack anything.
# ---------------------------------------------------------------------------

def _composed_skin_png(cfg: dict) -> bytes:
    """The current sheet (active skin or default Steve) as PNG bytes - the exact image written to LocalSkin, so friends see what
    the player sees. Always 64x64 or legacy 64x32, which is precisely the
    dimensions the Worker's PNG guard accepts."""
    sheet = compose_skin(cfg)
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    return buf.getvalue()


def _compose_face_png(cfg: dict, size: int = 128) -> bytes | None:
    """The head crop of the current sheet (base layer + the sheet's own hat
    layer, alpha-composited) as an upscaled square PNG. This is the avatar the
    Worker serves at /faces/<name>.png (Discord presence, web). Never
    raises; returns None when composition fails so the upload just omits
    the face and the Worker falls back to the full sheet."""
    try:
        sheet = compose_skin(cfg).convert("RGBA")
        legacy = sheet.size == (64, 32)
        face = sheet.crop((8, 8, 16, 16))                     # base head front
        if not legacy:
            face = face.copy()
            face.alpha_composite(sheet.crop((40, 8, 48, 16)))  # hat layer
        face = face.resize((size, size), Image.NEAREST)
        buf = io.BytesIO()
        face.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _active_skin_is_slim(filename: str | None) -> bool:
    """Whether the active skin uses the 3px-arm slim (Alex) model.

    Re-read the PNG instead of trusting only the old metadata. Earlier builds
    could record ``slim=False`` before the model detector was fixed; trusting
    that stale flag made the network upload advertise a classic four-pixel arm
    for an Alex skin even though the image itself was slim.
    """
    if not filename:
        return False
    meta = _load_skins_meta()
    for entry in meta.get("skins", []):
        if entry.get("filename") == filename:
            explicit = entry.get("model")
            if explicit == "slim":
                return True
            if explicit == "classic":
                return False
            try:
                with Image.open(os.path.join(SKINS_DIR, filename)) as img:
                    detected = img.size == (64, 64) and _detect_slim_model(img)
                if bool(entry.get("slim")) != detected:
                    entry["slim"] = detected
                    entry.setdefault("model", "auto")
                    _save_skins_meta(meta)
                return detected
            except (OSError, ValueError):
                return bool(entry.get("slim"))
    return False


def name_contested() -> bool:
    """Whether the last successful heartbeat reported this username is
    ALSO claimed by a different Cubeon identity (name collision). Read by
    the UI to show a warning instead of a silent last-writer-wins mess."""
    return bool(_load_publish_state().get("name_contested"))


def _load_publish_state() -> dict:
    try:
        with open(_PUBLISH_STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


def _save_publish_state(state: dict) -> None:
    # Atomic: losing skin_net.json used to make the next launch re-upload the
    # skin (wasting scarce free-tier KV writes) or, worse, half-write the
    # retry cooldown and the identity half on different passes.
    try:
        from .atomicio import write_json
        write_json(_PUBLISH_STATE_PATH, state)
    except OSError:
        pass


def _record_publish_failure(state: dict, response=None) -> None:
    """Persist service backoff across launches without losing confirmed writes."""
    import random
    from .net import retry_after_seconds
    try:
        failures = max(0, min(6, int(state.get("failure_count", 0)))) + 1
    except (TypeError, ValueError, OverflowError):
        failures = 1
    delay = min(21600.0, _PUBLISH_FAIL_COOLDOWN * 2 ** (failures - 1))
    delay += random.uniform(0, delay * .2)
    if response is not None:
        delay = max(delay, min(86400, retry_after_seconds(getattr(response, "headers", {}).get("Retry-After"))))
        try:
            error = response.json().get("error")
        except Exception:
            error = None
        if error == "kv_write_budget_exhausted":
            # Daily quota refills at midnight UTC; clicks/restarts cannot refill it.
            delay = max(delay, 86400 - time.time() % 86400 + random.uniform(5, 60))
        elif error == "name_move_cooldown":
            delay = max(delay, 3600)
    state["failure_count"] = failures
    state["retry_not_before"] = time.time() + delay
    _save_publish_state(state)


_PUBLISH_LOCK = threading.Lock()
_ASYNC_LOCK = threading.Lock()
_ASYNC_PENDING = None
_ASYNC_RUNNING = False


def _post(url, **kwargs):
    """Reuse connections without automatically retrying quota-consuming writes."""
    from .net import _session
    return _session().post(url, **kwargs)


def _publish_skin(cfg: dict) -> None:
    with _PUBLISH_LOCK:
        _publish_skin_serial(cfg)


def _peer_cape_update(cfg, state, machine_uuid):
    if not cfg.get("manage_skin_mod", True) or cfg.get("hide_cubeon_cape"):
        return None
    previous = state.get("cape_publish", {})
    same_identity = (previous.get("uuid") == machine_uuid
                     and previous.get("base") == csl.CUBEON_API_BASE)
    filename = cfg.get("active_cape")
    if not filename and not (same_identity and (previous.get("hash") or previous.get("pending"))):
        return None
    from .capes import peer_cape_png
    try:
        png = peer_cape_png(filename) if filename else None
    except (OSError, ValueError, Image.DecompressionBombError):
        logging.getLogger(__name__).warning("Could not prepare the public cape", exc_info=True)
        return None
    digest = hashlib.sha256(png).hexdigest() if png else None
    if same_identity and not previous.get("pending") and previous.get("hash") == digest:
        return None
    return png, {"uuid": machine_uuid, "base": csl.CUBEON_API_BASE, "hash": digest}


def _publish_peer_cape(update, state, headers):
    png, record = update
    # An upload can commit even if the response is lost. Keep enough state
    # to retry it or clear that selection on the next sync.
    state["cape_publish"] = {**record, "pending": True}
    _save_publish_state(state)
    try:
        response = _post(
            record["base"] + "/api/cape",
            json={"uuid": record["uuid"], "cape": base64.b64encode(png).decode("ascii") if png else None},
            headers=headers, timeout=_NET_TIMEOUT,
        )
    except requests.RequestException:
        _record_publish_failure(state)
        return False
    if response.status_code in (404, 405):
        return False  # Older Workers still serve skins and the default cape.
    if response.status_code == 200:
        try:
            reply = response.json()
            if (isinstance(reply, dict) and reply.get("ok") is True
                    and "id" in reply and reply["id"] == record["hash"]):
                state["cape_publish"] = record
                return True
        except ValueError:
            pass
    _record_publish_failure(state, response)
    return False


def _publish_skin_serial(cfg: dict) -> None:
    """Pushes identity + skin to the Worker so other players see them.

    Runs on a background thread (see _publish_skin_async), so it owns all its
    own failure handling: it must never raise out of the thread and never block
    longer than _NET_TIMEOUT. Every outcome that isn't a clean success is
    swallowed - the player still sees their own skin locally regardless, so
    there's nothing actionable to surface from here.

    Updates are sent only when their inputs change:
      heartbeat  POST /api/heartbeat - repoints <username> at public_uuid.
                 Needed when the name or uuid differs from the last push.
                 Fires even for a vanilla player: the pointer it creates is
                 what makes serveProfile hand them the shared cape.
      upload     POST /api/skin - publishes the composed sheet against
                 public_uuid. Only ever fired for REAL content (a custom
                 skin or a hat). A default-Steve-no-hat player uploads
                 nothing - that would burn KV writes re-shipping Steve and
                 make serveProfile serve Steve-as-a-skin instead of a clean
                 cape-only profile.
      cape       POST /api/cape - publishes a bounded still of the selected
                 cape for other players, or restores the default.

    Both carry Authorization: Bearer <secret_token>. A 403 means this UUID is
    owned by another install's secret - swallowed; LocalSkin still shows this
    user their own skin.
    """
    try:
        username = (cfg.get("username") or "").strip()
        if not username:
            return

        state = _load_publish_state()

        # A recent failure (worker down, KV quota exhausted) means "don't
        # retry for a while" - syncs fire on every launch AND on every
        # username change, so without this a persistent outage turns into
        # a request storm against a Worker that can't serve us anyway.
        if _publish_on_cooldown(state):
            return

        machine_uuid = stable_uuid()
        secret = stable_secret()
        headers = {"Authorization": f"Bearer {secret}"}

        identity_changed = (
            state.get("username") != username
            or state.get("uuid") != machine_uuid
            or state.get("base") != csl.CUBEON_API_BASE
        )

        from .cosmetics import selection_payload
        cosmetics = selection_payload(cfg)
        cosmetics.pop("version")
        # The peer service accepts bundled IDs. Store models stay local until
        # a shared model-download protocol is available; still publish skin and
        # bundled selections when a downloaded item occupies another slot.
        cosmetics = {slot: None if value and value.startswith("store_") else value
                     for slot, value in cosmetics.items()}
        cosmetics.pop("feet", None)  # No bundled footwear in the peer protocol yet.
        cosmetics_changed = (state.get("uuid") != machine_uuid
                             or state.get("base") != csl.CUBEON_API_BASE
                             or state.get("cosmetics") != cosmetics)

        # Real content only. The sheet is composed (and hashed) lazily, so a
        # vanilla sync costs zero PIL work as well as zero upload bytes.
        has_custom = bool(cfg.get("active_skin"))
        if has_custom:
            png = _composed_skin_png(cfg)
            digest = hashlib.sha256(png).hexdigest()
            model = "slim" if _active_skin_is_slim(cfg.get("active_skin")) else "default"
            skin_changed = (
                state.get("hash") != digest
                or state.get("model") != model
                or state.get("uuid") != machine_uuid
                or state.get("base") != csl.CUBEON_API_BASE
                or state.get("face_version") != 1
            )
        else:
            skin_changed = False

        cape_update = _peer_cape_update(cfg, state, machine_uuid)
        if not identity_changed and not skin_changed and not cosmetics_changed and cape_update is None:
            return

        # 1. Heartbeat first: it claims ownership of the UUID (TOFU) and
        # points the current name at it. The upload route enforces the same
        # ownership check, so on a rename-only sync this one call is all the
        # backend needs.
        if identity_changed:
            try:
                resp = _post(
                    _HEARTBEAT_URL,
                    json={"username": username, "uuid": machine_uuid},
                    headers=headers,
                    timeout=_NET_TIMEOUT,
                )
            except requests.RequestException as error:
                logging.getLogger(__name__).warning("skin heartbeat failed: %s",
                                                     type(error).__name__)
                _record_publish_failure(state)  # offline - cool off, retry later
                return
            if resp.status_code != 200:
                logging.getLogger(__name__).warning("skin heartbeat failed: HTTP %s",
                                                     resp.status_code)
                # 403 = UUID owned by another secret: retrying can't help
                # either, so it gets the same cooldown. 429/5xx = transient
                # server trouble (429 name_move_cooldown = either this identity
                # moved names too recently, or the name being moved TO was
                # taken off someone else within the last hour - honest renames
                # are >1h apart, and a victim reclaiming their OWN name is
                # exempt server-side, so this never throttles that). Record
                # nothing BUT the cooldown so the next sync (post-cooldown)
                # retries.
                _record_publish_failure(state, resp)
                return
            # The Worker flags when a DIFFERENT identity held this name
            # recently (name collision). Persist it so the UI can warn; it
            # clears on the next uncontested success.
            try:
                acknowledgement = resp.json()
                contested = bool(acknowledgement.get("name_contested"))
            except Exception:
                acknowledgement = {}
                contested = False
            state.update({"username": username, "uuid": machine_uuid,
                          "base": csl.CUBEON_API_BASE,
                          "name_contested": contested})
            state.pop("retry_not_before", None)  # success clears cooldown
            _save_publish_state(state)
            # Only a confirmed brand-new identity can have no prior selection.
            # Old Workers, a lost marker or an existing identity still send clears.
            if acknowledgement.get("fresh_identity") is True and not any(cosmetics.values()):
                state["cosmetics"] = cosmetics
                cosmetics_changed = False
                _save_publish_state(state)

        # 2. Then the sheet itself, if it moved. Skipped entirely when only
        # the name changed (the texture under the UUID didn't) and when
        # there's no custom content to ship (never upload default Steve).
        if skin_changed:
            payload = {
                "uuid": machine_uuid,
                "model": model,
                "skin": base64.b64encode(png).decode("ascii"),
            }
            # Companion face avatar: the 8x8 head crop (hat layer included)
            # scaled to 128. The Worker can't crop PNGs, so it's rendered
            # here and rides in the same upload - one request, and the face
            # is content-addressed server-side (same face -> zero extra
            # writes on re-publish).
            face = _compose_face_png(cfg)
            if face:
                payload["face"] = base64.b64encode(face).decode("ascii")
            try:
                resp = _post(
                    _UPLOAD_URL, json=payload, headers=headers,
                    timeout=_NET_TIMEOUT,
                )
            except requests.RequestException as error:
                logging.getLogger(__name__).warning("skin upload failed: %s",
                                                     type(error).__name__)
                _record_publish_failure(state)
                return

            if resp.status_code == 200:
                state.update({"hash": digest, "model": model,
                              "face_version": 1,
                              "face_hash": hashlib.sha256(face).hexdigest() if face else None})
                state.pop("retry_not_before", None)
                _save_publish_state(state)
            else:
                logging.getLogger(__name__).warning("skin upload failed: HTTP %s",
                                                     resp.status_code)
                _record_publish_failure(state, resp)
                return
            # A non-200 leaves hash/model unrecorded so the next sync retries;
            # the identity half already saved above stays accurate as-is.
        # Publish the skin/face before optional cosmetic selections: a failed
        # cosmetic clear must not leave a selected skin private-only.
        if cosmetics_changed:
            try:
                resp = _post(
                    csl.CUBEON_API_BASE + "/api/cosmetics",
                    json={"uuid": machine_uuid, **cosmetics}, headers=headers,
                    timeout=_NET_TIMEOUT,
                )
                if resp.status_code == 200:
                    state["cosmetics"] = cosmetics
                    state.pop("retry_not_before", None)
                    _save_publish_state(state)
                else:
                    _record_publish_failure(state, resp)
                    return
            except requests.RequestException:
                _record_publish_failure(state)
                return
        if cape_update is not None and not _publish_peer_cape(cape_update, state, headers):
            return
        state.pop("failure_count", None)
        state.pop("retry_not_before", None)
        _save_publish_state(state)
    except Exception:
        # Backstop only. A daemon thread that raised would dump a traceback to
        # the console over a purely cosmetic, best-effort feature - but the
        # failure must not be invisible: log it (file log; console at WARNING).
        logging.getLogger(__name__).warning(
            "skin publish failed (best-effort, will retry on next sync)",
            exc_info=True)


def _publish_skin_async(cfg: dict) -> None:
    """Fire-and-forget _publish_skin on a daemon thread.

    Snapshots cfg first: a shallow copy is a safe point-in-time view here (every
    field the upload reads is an immutable str/None), so the background upload
    can't observe a half-mutated config while the caller goes on to
    save_config()."""
    global _ASYNC_PENDING, _ASYNC_RUNNING
    with _ASYNC_LOCK:
        _ASYNC_PENDING = dict(cfg)
        if _ASYNC_RUNNING:
            return
        _ASYNC_RUNNING = True
    def publish_latest():
        global _ASYNC_PENDING, _ASYNC_RUNNING
        while True:
            with _ASYNC_LOCK:
                snapshot = _ASYNC_PENDING
                _ASYNC_PENDING = None
                if snapshot is None:
                    _ASYNC_RUNNING = False
                    return
            _publish_skin(snapshot)
            with _ASYNC_LOCK:
                pending = _ASYNC_PENDING is not None
            if pending:
                # KV permits one write per key per second; rapid selection clicks
                # coalesce while this single publisher waits between attempts.
                time.sleep(1.1)
    threading.Thread(target=publish_latest, name="cubeon-skin-publish", daemon=True).start()


def report_skin(username: str, reason: str = "") -> bool:
    """Flags another player's published skin for moderation review.

    Synchronous (a deliberate user action with a yes/no outcome to show) but
    still best-effort - returns True only on a confirmed 200. The Worker just
    records the report for a human to review; it never auto-blocks, so this
    can't be weaponized as a remote censor button. See the Worker's
    handleReport()."""
    username = (username or "").strip()
    if not username:
        return False
    payload = {"username": username}
    if reason:
        payload["reason"] = reason
    try:
        resp = _post(_REPORT_URL, json=payload, timeout=_NET_TIMEOUT)
    except requests.RequestException:
        return False
    return resp.status_code == 200


def skin_mod_installed(mc_version: str | None, loader: str | None) -> bool:
    """Whether CustomSkinLoader is present in the active mod profile - used so
    the Skin section can tell the user the truth about whether their uploaded
    skin will actually show up in-game, instead of a generic disclaimer every
    time.

    Only CSL counts. SkinLayers3D is deliberately not treated as equivalent:
    it renders the 3D outer layer of a skin that's already loaded, it does not
    load custom skins at all, so accepting it would promise something that
    doesn't happen.
    """
    return csl.is_installed(mc_version, loader)


def render_local_skin_preview(filename: str, out_path: str, scale: int = 8,
                              src_path: str | None = None,
                              view: str = "front") -> str:
    """Composites a Minecraft-style full body preview from the uploaded skin.

    Front view, built from the real pixels: head, torso, arms, and legs at
    their actual Minecraft body-part proportions, each with its outer
    ("hat"/jacket/sleeve/pants) layer composited on top - that outer layer is
    what makes a skin with a hood, jacket, or baggy pants read correctly
    instead of showing the bare base layer underneath.

    `src_path` overrides where the sheet is read from (used by the gallery,
    whose skins live outside SKINS_DIR); `filename` is then only a name.

    `view` is "front" (default) or "back". The back view is a real 180° turn,
    not a cosmetic flip: the sheet's BACK-face regions are composited and the
    two sides trade places, so an asymmetric skin (one sleeve, a bag over one
    shoulder) reads the way it does in game. Turning a body half around is
    exactly what mirrors it, which is why the back render is the front
    render's mirror. Any other value means front.
    """
    src = src_path or get_custom_skin_path(filename)
    with Image.open(src) as sheet:
        sheet = sheet.convert("RGBA")
        legacy = sheet.size == (64, 32)
        # Preview workers read the saved choice without migrating/writing
        # metadata; a thumbnail must not race a user changing the arm model.
        model = "auto"
        if src_path is None:
            model = next((s.get("model", "auto") for s in list_custom_skins()
                          if s.get("filename") == filename), "auto")
        slim = (not legacy) and (model == "slim" or
                                 (model != "classic" and _detect_slim_model(sheet)))
        arm_w = 3 if slim else 4
        back = str(view).strip().lower() == "back"

        # A part's BACK face is a fixed number of pixels right of its front:
        # on a 1.8 sheet a box's four vertical faces read
        # right/front/left/back side by side, so head +16, body +12, limbs +8
        # (the same layout the front crops below are taken from). The legacy
        # 64x32 format defines NO back faces at all, so there the crops stay
        # on the front and the side swap further down carries the turn by
        # itself - which is also how the game shows those old sheets.
        def shift(dx):
            return dx if (back and not legacy) else 0

        def region(x, y, w, h):
            return sheet.crop((x, y, x + w, y + h))

        def face(x, y, w, h, dx):
            """A part's front face - or its back face, for a back view."""
            return region(x + shift(dx), y, w, h)

        def grow(img, factor):
            w, h = img.size
            return img.resize((w * factor, h * factor), Image.NEAREST)

        def stack(base, overlay):
            """Base layer with its outer layer alpha-composited on top."""
            out = base.convert("RGBA")
            out.alpha_composite(overlay.convert("RGBA"))
            return out

        # --- Base layer regions -------------------------------------------------
        head = face(8, 8, 8, 8, 16)
        torso = face(20, 20, 8, 12, 12)
        r_leg = face(4, 20, 4, 12, 8)
        r_arm = face(44, 20, arm_w, 12, arm_w + 4)
        if legacy:
            l_leg = face(4, 20, 4, 12, 8)
            l_arm = face(44, 20, arm_w, 12, 8)
        else:
            l_leg = face(20, 52, 4, 12, 8)
            # Front starts at x=36 for both models; the back moves one pixel
            # left for slim arms because its front face is only 3px wide.
            l_arm = face(36, 52, arm_w, 12, arm_w + 4)

        # --- Outer ("hat"/jacket/sleeve/pants) layer regions --------------------
        # On the legacy 64x32 layout there is no second skin layer at all.
        head_o = face(40, 8, 8, 8, 16)
        torso_o = face(20, 36, 8, 12, 12) if not legacy else None
        r_leg_o = face(4, 36, 4, 12, 8) if not legacy else None
        r_arm_o = face(44, 36, arm_w, 12, arm_w + 4) if not legacy else None
        l_leg_o = face(4, 52, 4, 12, 8) if not legacy else None
        l_arm_o = face(52, 52, arm_w, 12, arm_w + 4) if not legacy else None

        # Combine each part with its outer layer before scaling, so the
        # jacket/sleeve/pants pixels aren't lost to nearest-neighbor resize
        # doing it separately per layer.
        head = stack(head, head_o)
        if torso_o is not None:
            torso = stack(torso, torso_o)
        if r_leg_o is not None:
            r_leg = stack(r_leg, r_leg_o)
        if l_leg_o is not None:
            l_leg = stack(l_leg, l_leg_o)
        if r_arm_o is not None:
            r_arm = stack(r_arm, r_arm_o)
        if l_arm_o is not None:
            l_arm = stack(l_arm, l_arm_o)

        # The half turn itself: seen from behind, the character's left arm and
        # leg are on the VIEWER's left, so the two sides trade places. On a
        # legacy sheet both arms are the same crop, so this is a no-op there.
        if back:
            l_arm, r_arm = r_arm, l_arm
            l_leg, r_leg = r_leg, l_leg

        # --- Scale each part up at a shared pixel-art factor ---------------
        factor = 3
        head = grow(head, factor)          # 24x24
        torso = grow(torso, factor)        # 24x36
        r_leg = grow(r_leg, factor)        # 12x36
        l_leg = grow(l_leg, factor)        # 12x36
        r_arm = grow(r_arm, factor)        # arm_w*3 x36
        l_arm = grow(l_arm, factor)        # arm_w*3 x36

        arm_px = arm_w * factor
        canvas_w = arm_px * 2 + 24
        canvas_h = 24 + 36 + 36  # head + torso + legs, each already scaled
        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))

        head_x = (canvas_w - 24) // 2
        torso_x = head_x
        torso_y = 24
        canvas.paste(head, (head_x, 0), head)
        canvas.paste(l_arm, (torso_x - arm_px, torso_y), l_arm)
        canvas.paste(r_arm, (torso_x + 24, torso_y), r_arm)
        canvas.paste(torso, (torso_x, torso_y), torso)

        # Legs sit centered under the torso, side by side.
        leg_y = torso_y + 36
        canvas.paste(l_leg, (torso_x, leg_y), l_leg)
        canvas.paste(r_leg, (torso_x + 12, leg_y), r_leg)

        final = canvas.resize(
            (canvas.width * scale // factor, canvas.height * scale // factor),
            Image.NEAREST,
        )
        final.save(out_path)
    return out_path


def get_skin_face_url(username: str) -> str:
    # Cubeon's own faces endpoint (worker serveFace: the launcher-rendered
    # 8x8 head crop) not crafatar - crafatar only resolves Mojang accounts,
    # and Cubeon's users are offline/cracked, so crafatar 404'd and the
    # avatar rendered as an empty circle. The Worker resolves every claimed
    # Cubeon name; the UI falls back to a color chip when it can't.
    return csl.CUBEON_API_BASE + f"/faces/{username}.png"


def get_discord_face_url(username: str) -> str | None:
    """Return a public face URL for Discord RPC, preferring the immutable texture hash."""
    clean = (username or "").strip()
    if not clean:
        return None
    state = _load_publish_state()
    face = state.get("face_hash")
    if (state.get("base") == csl.CUBEON_API_BASE
            and str(state.get("username", "")).lower() == clean.lower()
            and isinstance(face, str) and re.fullmatch(r"[a-f0-9]{64}", face)):
        return csl.CUBEON_API_BASE + "/textures/" + face
    return get_skin_face_url(clean)
