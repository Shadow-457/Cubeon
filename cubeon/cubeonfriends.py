"""
Ships the "Cubeon Client" Fabric mod (source lives in the cubeon_client repo) into the active
Fabric profile before launch, so the Cubeon button shows up in Minecraft's
menus without the player ever installing anything. (Shipped as "Cubeon Friends"
until the rename; see LEGACY_JAR_GLOBS.)

The mod is built once per Minecraft bracket at dev time (see assets/brackets.json
and tools/build_mod_jars.py). Fabric fetches enabled releases through the public
Neon delivery service, with verified cached and bundled builds for offline use.
At launch we put
the jar matching the version being launched into the global mods store (one
physical copy, shared by every profile that wants it) and link it into the
per-(mc_version, loader) mod profile - the same folder sync_mods_to_game()
copies from - so it lands in the game's mods directory like any other mod,
using the exact bracket's verified bytes without a Modrinth client download.

Why one jar per Minecraft version: two reasons, and the second is new.

The hard one is a namespace change. Minecraft up to 1.21.11 ships obfuscated, so
a Fabric mod's compiled references live in Yarn names that loom remaps to
intermediary; 26.x ships unobfuscated and its references are plain names. Fabric
remaps nothing at runtime, so no single jar can hold both.

The other is the HUD. Merging the Cubeon Client HUD in brought per-era rendering code that
tracks Minecraft's own GUI classes closely - closer than the Cubeon button ever
did. Each JAR is scoped to its tested release series. assets/brackets.json is the
table shared by the launcher and Gradle build.

Fabric API is required for the HUD and the launcher installs it alongside this
jar; the mod only *recommends* it, so a missing API costs the HUD and never the
game.

Fail-safe throughout: no jar, an unsupported version, or a copy error just means
the in-game button is absent - it never blocks a launch. The one thing this
module is *not* lax about is leaving a stale jar behind: two copies of the mod in
one mods folder is a duplicate-mod-id crash, and a 1.20-era jar in a 1.16 profile
is a crash on class load. Both are cleaned up even when nothing gets installed.
"""

import glob
import hashlib
import json
import os
import re
import sys
import zipfile

from .paths import CUBEON_HOME
from . import global_mod_cache

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resource_path(*parts: str) -> str:
    """Find a bundled resource in source, PyInstaller onedir, or AppImage."""
    candidates = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, *parts))
    if getattr(sys, "frozen", False):
        exe = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend((os.path.join(exe, *parts), os.path.join(exe, "_internal", *parts)))
    appdir = os.environ.get("APPDIR")
    if appdir:
        candidates.extend((os.path.join(appdir, "usr", "bin", *parts),
                           os.path.join(appdir, "usr", "bin", "_internal", *parts)))
    candidates.extend((os.path.join(_REPO, *parts),
                       os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[0]


JAR_GLOB = "cubeon-client-*.jar"
# The mod shipped as "Cubeon Friends" (cubeon-friends-*.jar) before it grew into
# the Cubeon Client. A profile set up by one of those launchers still has that
# jar, and the rename changed the mod id, so Fabric would happily load BOTH -
# two Cubeon buttons, two bridges, two pollers. Every cleanup pass therefore
# checks legacy candidates as well as current ones.
LEGACY_JAR_GLOBS = ("cubeon-friends-*.jar",)
CLIENT_JAR_PREFIXES = ("cubeon-client-", "cubeon-friends-")
_MC_VERSION_RE = re.compile(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)*(?![A-Za-z0-9]*[A-Za-z])")
_matrix_cache: dict | None = None
BRACKETS_FILE = _resource_path("assets", "brackets.json")


def _matrix() -> dict:
    """The parsed bracket table, or an empty one if it can't be read."""
    global _matrix_cache
    if _matrix_cache is None:
        try:
            with open(BRACKETS_FILE, encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict) or not isinstance(data.get("brackets"), list):
                data = {}
        except (OSError, ValueError):
            data = {}
        _matrix_cache = data
    return _matrix_cache




def parse_mc_version(text: str | None) -> tuple[int, int, int] | None:
    """A comparable (major, minor, patch) from a version string, or None.

    Takes the *last* version-looking number in the string on purpose: callers
    sometimes hand us a profile id like "fabric-loader-0.16.9-1.21.4", where the
    first number is the loader's. Snapshots ("25w06a") contain no version number
    at all and correctly yield None - there is no bracket for them.
    """
    if not text:
        return None
    text = re.split(r"-(?:forge|fabric|quilt|neoforge)(?:-|$)", str(text), maxsplit=1, flags=re.I)[0]
    text = re.sub(r"-(?:pre|rc)-?\d+$", "", text, flags=re.I)
    matches = _MC_VERSION_RE.findall(text)
    if not matches:
        return None
    parts = [int(p) for p in matches[-1].split(".")]
    while len(parts) < 3:
        parts.append(0)
    return parts[0], parts[1], parts[2]


def pick_bracket(mc_version: str | None) -> dict | None:
    """The bracket whose range contains mc_version, or None if unsupported."""
    version = parse_mc_version(mc_version)
    if version is None:
        return None
    for bracket in _matrix().get("brackets", []):
        low = parse_mc_version(bracket.get("min"))
        high = parse_mc_version(bracket.get("below"))
        if low is None or version < low:
            continue
        if high is None or version < high:
            return bracket
    return None


def client_support_status(mc_version: str | None, loader: str | None) -> str | None:
    """Version capability for UI labels, independent of the client's toggle.

    Use the shipped bracket matrix without reading or hashing any mod JARs.
    The native and legacy Forge ports are beta implementations.
    """
    if mc_version == "cubeon-rust-26.3":
        loader = "rust"
    version = parse_mc_version(mc_version)
    if (loader == "rust" and version == (26, 3, 0)) or (loader == "forge" and version == (1, 8, 9)):
        return "beta"
    if loader in ("fabric", "quilt") and pick_bracket(mc_version) is not None:
        supported = _matrix().get("client_v2", {}).get("supported_versions", [])
        return "supported" if version in {parse_mc_version(v) for v in supported} else "beta"
    return None


def jar_name(bracket: dict, *, version: str | None = None) -> str:
    pattern = _matrix().get("jar_name", "cubeon-client-{version}+mc{key}.jar")
    return (pattern
            .replace("{version}", version or str(_matrix().get("mod_version", "1.0.0")))
            .replace("{key}", str(bracket.get("key", ""))))


def mod_stamp(mc_version: str | None, loader: str | None = None) -> str:
    """Short sha256 of the jar find_jar() would install - the freshness
    fingerprint served on GET /friends.

    The running mod fingerprints its own jar the same way and compares: a
    mismatch means the launcher on disk is newer than the mod in the game,
    i.e. the player forgot to restart Minecraft after updating Cubeon. Cached
    per (path, mtime) so the once-a-second poll doesn't re-hash the file.
    """
    path = find_jar(mc_version, loader=loader)
    if not path:
        return ""
    try:
        stamp_key = (path, os.path.getmtime(path))
    except OSError:
        return ""
    cached = _mod_stamp_cache.get(stamp_key)
    if cached is not None:
        return cached
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    except OSError:
        return ""
    stamp = h.hexdigest()[:8]
    _mod_stamp_cache.clear()   # keep at most one - the current jar
    _mod_stamp_cache[stamp_key] = stamp
    return stamp


_mod_stamp_cache: dict = {}


def _jar_info(path, loader="fabric", *, v2_descriptor=None):
    try:
        stat = os.stat(path)
        key = (path, loader, v2_descriptor, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns)
        if key in _jar_info_cache:
            return _jar_info_cache[key]
        with open(path, "rb") as fh:
            if fh.read(4) != b"PK\x03\x04":
                return None
            fh.seek(0)
            digest = hashlib.sha256(fh.read()).digest()
        with zipfile.ZipFile(path) as jar:
            if loader == "forge":
                rows = json.loads(jar.read("mcmod.info"))
                if not isinstance(rows, list) or not any(
                    isinstance(row, dict) and row.get("modid") == "cubeonclient"
                    and row.get("mcversion") == "1.8.9" for row in rows
                ) or "fabric.mod.json" in jar.namelist():
                    return None
                entry = jar.read("com/cubeon/forge/CubeonForge.class")
                if entry[:4] != b"\xca\xfe\xba\xbe" or int.from_bytes(entry[6:8], "big") > 52:
                    return None
            else:
                metadata = json.loads(jar.read("fabric.mod.json"))
                if v2_descriptor:
                    version, minecraft, required = v2_descriptor
                    if (metadata["id"] != "cubeon-client" or metadata["version"] != version
                            or metadata["depends"]["minecraft"] != minecraft
                            or any(entry not in jar.namelist() for entry in required)):
                        return None
            stamp = max(item.date_time for item in jar.infolist())
        result = (digest, stamp)
        if len(_jar_info_cache) >= 16:
            _jar_info_cache.pop(next(iter(_jar_info_cache)))
        _jar_info_cache[key] = result
        return result
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return None


_jar_info_cache = {}


def _full_v2_version(bracket, spec):
    key = bracket["key"]
    return spec.get("full_ports", {}).get(key) or (
        spec.get("version") if key == spec.get("full_bracket") else None)


def _find_v2_bundle(bracket, *, include_port=True):
    from . import client_delivery
    remote = client_delivery.cached(bracket)
    if remote and include_port:
        return remote
    spec = _matrix().get("client_v2", {})
    full_version = _full_v2_version(bracket, spec)
    version_order = (full_version if include_port else None, spec.get("version"))
    for version in dict.fromkeys(version_order):
        if not version:
            continue
        required = ("cubeon-client-v2.ui.mixins.json",)
        if version == full_version:
            required += ("net/cubeonclient/hud/gui/screens/ClickGUIScreen.class",)
        path = _resource_path("assets", "jars", "client-v2", jar_name(bracket, version=version))
        descriptor = (f"{version}+mc{bracket['key']}", bracket["depends"], required)
        if _jar_info(path, v2_descriptor=descriptor):
            return path
    return None


def find_jar(mc_version: str | None, loader: str | None = None, *, prefer_v2=True) -> str | None:
    """Find the client JAR for the exact Minecraft bracket and loader.

    Fabric prefers the validated private bundle when it was built. Packaged
    launchers then prefer their validated public bundle. Source checkouts can use
    a newer locally built JAR. A valid cache can supply a missing or damaged
    bundle, and source checkouts also have the Gradle output as a fallback.
    """
    loader = loader or ("forge" if "forge" in str(mc_version).lower() and "neoforge" not in str(mc_version).lower() else "fabric")
    if loader == "forge":
        if parse_mc_version(mc_version) != (1, 8, 9):
            return None
        name = "cubeon-client-forge-1.8.9.jar"
    elif loader in ("fabric", "quilt"):
        bracket = pick_bracket(mc_version)
        if bracket is None:
            return None
        if loader == "fabric" and prefer_v2 and (v2 := _find_v2_bundle(bracket)):
            return v2
        name = jar_name(bracket)
    else:
        return None
    cache = os.path.join(CUBEON_HOME, "cache", name)
    bundles = (_resource_path("assets", "jars", name), os.path.join(_REPO, "assets", "jars", name))
    gradle_output = os.path.join(_REPO, "mod", "build", "libs", name)
    if getattr(sys, "frozen", False):
        # Reproducible JARs can have ZIP timestamps older than the cache.
        candidates = (*bundles, cache, gradle_output)
    else:
        candidates = (cache, *bundles, gradle_output)
    valid = [(path, info) for path in dict.fromkeys(candidates)
             if (info := _jar_info(path, loader)) is not None]
    if not valid:
        return None
    path, info = valid[0]
    if path == cache:
        bundled = next(((p, i) for p, i in valid if p in bundles), None)
        if bundled and info[0] != bundled[1][0] and info[1] <= bundled[1][1]:
            return bundled[0]
    return path


def _remove_other_jars(profile_dir: str, keep: str | None, *, loader=None, strict=False) -> None:
    """Deletes every Cubeon Client jar in the profile except `keep`."""
    for pattern in (JAR_GLOB, *LEGACY_JAR_GLOBS):
        for path in glob.glob(os.path.join(profile_dir, pattern)):
            name = os.path.basename(path)
            if name == keep or not _is_client_jar(profile_dir, name, loader, filename_fallback=True):
                continue
            try:
                os.remove(path)
            except OSError:
                if strict:
                    raise


def _is_client_jar(profile_dir, name, loader=None, *, filename_fallback=False):
    from .mods import is_cubeon_client_mod, read_mod_metadata
    metadata = read_mod_metadata(os.path.join(profile_dir, name), loader) or {}
    return is_cubeon_client_mod(name if filename_fallback else None, mod_ids=(metadata.get("id"),))


def set_enabled(profile_dir, loader, enabled):
    if not profile_dir or not os.path.isdir(profile_dir):
        return 0
    from .mods import set_managed_mod_enabled

    def active_names():
        return (name for name in os.listdir(profile_dir) if name.endswith(".jar")
                and _is_client_jar(profile_dir, name, loader,
                                   filename_fallback=name.startswith(CLIENT_JAR_PREFIXES)))

    return set_managed_mod_enabled(
        profile_dir, ".cubeon-client-disabled.json", enabled, active_names,
        lambda name: _is_client_jar(profile_dir, name, loader))


def remove_installed(profile_dir: str | None, *, strict=False) -> None:
    """Remove Cubeon Client JARs; strict opt-out also finds renamed copies."""
    if not profile_dir:
        return
    _remove_other_jars(profile_dir, None, strict=strict)
    if strict and os.path.isdir(profile_dir):
        for name in os.listdir(profile_dir):
            if name.endswith(".jar") and _is_client_jar(profile_dir, name):
                os.remove(os.path.join(profile_dir, name))

def ensure_installed(mc_version: str | None, loader: str | None,
                     profile_dir: str | None = None, *, automatic: bool = False,
                     version_id: str | None = None, status_cb=None) -> bool:


    """Drops the right mod jar into the active (mc_version, loader) profile.

    Fabric and Quilt use the bracketed Fabric build. Forge 1.8.9 uses the
    exact Java 8/SRG legacy build; other Forge/NeoForge versions are unsupported.
    Automatic pack preparation uses an existing enabled copy without replacing
    it. Explicit installs from Mods retain the normal installation behavior.
    """
    if not profile_dir:
        return False
    from .mods import MOD_JAR_WRITE_LOCK, is_modpack_profile
    if automatic and is_modpack_profile(mc_version, loader, version_id, profile_dir=profile_dir):
        # The browse Install action remains explicit; automatic preparation
        # uses an existing pack copy without changing its pinned bytes/state.
        return os.path.isdir(profile_dir) and any(
            name.endswith(".jar") and _is_client_jar(profile_dir, name, loader)
            for name in os.listdir(profile_dir))
    from . import storage
    storage.assert_writable()
    storage.reconcile_mod_removals(profile_dir, loader)
    supported = loader in ("fabric", "quilt") or (loader == "forge" and parse_mc_version(mc_version) == (1, 8, 9))
    if not mc_version or not supported:
        # A profile that switched away from Fabric must not keep the jar: the
        # game would either ignore it or, on Forge, fail to read it.
        if os.path.isdir(profile_dir):
            _remove_other_jars(profile_dir, None, loader=loader)
        return False

    # A restored, renamed client already supplies the mod ID. Adding the
    # bundled file alongside it can give the loader duplicate entrypoints.
    names = os.listdir(profile_dir) if os.path.isdir(profile_dir) else []
    renamed = [name for name in names
               if name.endswith((".jar", ".jar.disabled")) and not name.startswith(CLIENT_JAR_PREFIXES)
               and _is_client_jar(profile_dir, name, loader)]
    if any(name.endswith(".jar") for name in renamed):
        return True
    if automatic:
        def matches_client(name):
            return _is_client_jar(profile_dir, name, loader, filename_fallback=True)

        has_named_client = any(name.endswith(".jar") and name.startswith(CLIENT_JAR_PREFIXES)
                               and matches_client(name)
                               for name in names)
        if not has_named_client and (renamed or storage.managed_removed(
                profile_dir, CLIENT_JAR_PREFIXES, matches_name=matches_client)):
            return False

    if loader == "fabric" and (delivery_bracket := pick_bracket(mc_version)):
        from . import client_delivery
        try:
            client_delivery.fetch(delivery_bracket, status_cb, force=not automatic)
        except (OSError, ValueError, RuntimeError):
            import logging
            logging.getLogger(__name__).warning("Client delivery unavailable; using a verified local build")
    src = find_jar(mc_version, loader=loader)
    bracket = pick_bracket(mc_version) if loader == "fabric" else None
    v2 = _matrix().get("client_v2", {})
    full_v2 = False
    if src and bracket:
        try:
            with zipfile.ZipFile(src) as archive:
                full_v2 = "net/cubeonclient/hud/gui/screens/ClickGUIScreen.class" in archive.namelist()
        except (OSError, zipfile.BadZipFile):
            pass
    if full_v2 and not _prepare_full_v2_runtime(src, mc_version, version_id, status_cb):
        src = _find_v2_bundle(bracket, include_port=False) if bracket["key"] in v2.get("full_ports", {}) else None
        if not src:
            src = find_jar(mc_version, loader=loader, prefer_v2=False)
    name = os.path.basename(src) if src else None
    try:
        with MOD_JAR_WRITE_LOCK:
            os.makedirs(profile_dir, exist_ok=True)
            if name:
                stem, extension = os.path.splitext(name)
                index = 1
                while os.path.lexists(os.path.join(profile_dir, name)) and not _is_client_jar(
                        profile_dir, name, loader, filename_fallback=True):
                    index += 1
                    name = f"{stem}.bundled-{index}{extension}"
            _remove_other_jars(profile_dir, name, loader=loader)
            if not src:
                return False
            # Reuse the same bundle bytes from the store across profiles.
            global_mod_cache.put_file(src, os.path.join(profile_dir, name))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Fabric API: the one thing the merged mod cannot draw its HUD without
# ---------------------------------------------------------------------------
# The HUD half of Cubeon Client is built on Fabric API (HudRenderCallback,
# HudElementRegistry, KeyBindingHelper), and Fabric API is a *mod*, not part of
# the loader - a Fabric profile without it simply has not got those classes and
# the HUD cannot load. The mod declares it under "recommends" so that a profile
# that ends up without it still gets the Cubeon button and only loses the HUD,
# but "ends up without it" should not be the normal case. So the launcher
# installs it in ordinary profiles through the mod store, from Modrinth,
# best-effort. Modpacks keep their selected API; a missing API is an explicit
# Mods install so automatic setup cannot change the author's library graph.
FABRIC_API_SLUG = "fabric-api"


def _looks_like_fabric_api(mod: dict) -> bool:
    """Identify the full API rather than one of its nested modules."""
    identity = str(mod.get("mod_id") or "").casefold()
    if identity:
        return identity in {"fabric-api", "quilted_fabric_api"}
    return (mod.get("slug") == FABRIC_API_SLUG or mod.get("project_id") == "P7dR8mSH"
            or str(mod.get("display_name") or "").casefold() == "fabric api"
            or any(re.match(r"^fabric[- ]api[- ]\d", str(mod.get(field) or "").casefold())
                   for field in ("display_name", "filename")))


def fabric_api_installed(mc_version: str | None, loader: str | None,
                         version_id: str | None = None, *,
                         assume_installed_on_error: bool = True) -> bool:
    """Whether Fabric API is already in this instance's mod profile."""
    if not mc_version or loader not in ("fabric", "quilt"):
        return False
    try:
        from .mods import list_mods
        return any(mod.get("enabled", True) and _looks_like_fabric_api(mod)
                   for mod in list_mods(mc_version, loader, version_id=version_id))
    except Exception:
        # Best-effort: unreadable profile means "don't know", and the caller
        # should not download on top of a copy it failed to see.
        return assume_installed_on_error


def _prepare_full_v2_runtime(src, mc_version, version_id, status_cb):
    """Check the full client's hard dependencies before replacing a working JAR."""
    try:
        if version_id:
            from .mod_loaders import _fabric_library_version
            from .mods import read_mod_metadata
            from .versions import _load_version_json, version_folder

            profile = _load_version_json(version_folder(version_id), f"{version_id}.json") or {}
            installed = parse_mc_version(_fabric_library_version(profile))
            requirement = (read_mod_metadata(src, "fabric") or {}).get("depends", {}).get("fabricloader")
            minimum = parse_mc_version(requirement) if isinstance(requirement, str) else None
            if installed and minimum and installed < minimum:
                if status_cb:
                    status_cb("Using the compatibility client for this Fabric Loader version.")
                return False

        if fabric_api_installed(mc_version, "fabric", version_id, assume_installed_on_error=False):
            return True
        ensure_fabric_api(mc_version, "fabric", status_cb=status_cb, version_id=version_id)
        return fabric_api_installed(mc_version, "fabric", version_id, assume_installed_on_error=False)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return False


def ensure_fabric_api(mc_version: str | None, loader: str | None,
                      status_cb=None, version_id: str | None = None) -> str:
    """Best-effort install of Fabric API for this profile.

    Runs from the launch path, so it reports rather than raises: a dead network
    or a Modrinth outage must cost the player the HUD, never the launch. Returns
    a short human-readable detail string. Packs never download a missing API
    automatically; an explicit Client install may also need API from Mods.
    """
    if not mc_version or loader not in ("fabric", "quilt"):
        return ""

    if fabric_api_installed(mc_version, loader, version_id):
        return "Fabric API already installed"
    from .mods import is_modpack_profile, list_mods
    if any(not mod.get("enabled", True) and _looks_like_fabric_api(mod)
           for mod in list_mods(mc_version, loader, version_id=version_id)):
        return "Fabric API is disabled. Enable it in Mods → Installed to use cosmetics."
    if is_modpack_profile(mc_version, loader, version_id):
        return "Fabric API is not included in this modpack; install it in Mods if needed"

    try:
        from .mods import (LAUNCH_LOOKUP_ATTEMPTS, LAUNCH_LOOKUP_TIMEOUT,
                           download_mod, get_mod_download)
        # Always ask Modrinth for the "fabric" build: it is what Quilt loads
        # too, and Modrinth lists no separate quilt file for it. The launch
        # path gets one short attempt (LAUNCH_LOOKUP_*), not the 3-try policy
        # that costs 34 s before Minecraft starts when the route is dead.
        file_info = get_mod_download(FABRIC_API_SLUG, mc_version=mc_version,
                                     loader="fabric",
                                     timeout=LAUNCH_LOOKUP_TIMEOUT,
                                     attempts=LAUNCH_LOOKUP_ATTEMPTS)
    except Exception as ex:
        return f"couldn't reach Modrinth ({ex.__class__.__name__})"

    if not file_info:
        return f"no Fabric API build for {mc_version}"

    if status_cb:
        status_cb("Installing Fabric API (the HUD needs it)")
    try:
        download_mod(file_info["url"], file_info["filename"],
                     slug=FABRIC_API_SLUG, mc_version=mc_version, loader=loader,
                     hashes=file_info.get("hashes"), version_id=version_id)
    except Exception as ex:
        return f"download failed ({ex.__class__.__name__})"
    return f"installed Fabric API {file_info.get('version_number')}"
