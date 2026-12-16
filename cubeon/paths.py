"""
Every on-disk location Cubeon touches, in one place.

Keeping paths centralized (instead of scattered across mods/skins/server
modules) means there's exactly one definition of "where the profile mods
folder is" - which matters a lot here, since the #1 class of "mods just
don't load" bugs in the old code came from different functions building
that path slightly differently.
"""
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

APP_NAME = "Cubeon"

# The project's home, used as the contact hint in our User-Agent (see
# user_agent below). Hardcoded rather than derived from the git remote so the
# shipped binary doesn't depend on a .git directory being present.
PROJECT_URL = "https://github.com/cubeon-dev/cubeon_launcher"


def app_version() -> str:
    """The running launcher's version, e.g. "1.0.2".

    `updater.py` now contains only release version metadata. Packaging and
    release tools stamp its literal APP_VERSION assignment, so this stays the
    single source of truth for installers and request identification.
    """
    try:
        from .updater import APP_VERSION
        return APP_VERSION
    except Exception:  # missing version metadata must not break every request
        log.warning("app_version() unavailable", exc_info=True)
        return "0.0.0"


def user_agent(project: str = "launcher") -> str:
    """The one User-Agent string Cubeon identifies itself with, ever.

    Modrinth's API docs require a "uniquely-identifying User-Agent" (a
    library-only agent like `okhttp/4.9.3` gets traffic blocked) and recommend
    contact info so they can REACH US before blocking. Their tiers:

        Bad:  okhttp/4.9.3
        Good: project_name
        Better: github_username/project_name/1.56.0
        Best:  github_username/project_name/1.56.0 (contact@launcher.com)

    This builds the Best shape. It used to be spelled out as a hardcoded
    literal in eight places, which had already drifted: three said
    "Cubeon/cubeon/1.0" (no contact), three said "Cubeon-launcher/1.0
    (https://github.com/cubeon)" pointing at a github.com/cubeon that does not
    exist (the real repo is cubeon-dev/cubeon_launcher), and every one of them hardcoded
    a stale "1.0" instead of the actual version. One function, one shape.

    `project` names the calling subsystem, e.g. "modrinth" or "cosmetics
    gallery" - it is the human-readable middle of the parenthesised hint.
    """
    return f"{APP_NAME}/{app_version()} ({project}; {PROJECT_URL})"


def modrinth_headers(project: str = "modrinth") -> dict[str, str]:
    """Headers for any Modrinth request (api.modrinth.com AND cdn.modrinth.com).

    Modrinth asks for the identifying agent on the CDN image fetches too, which
    is why the mod-art downloaders share this rather than rolling their own.
    """
    return {"User-Agent": user_agent(project)}


def _default_minecraft_dir() -> str:
    """Cubeon's own private game folder, ~/.cubeon_minecraft on every OS.

    This used to be the standard shared .minecraft (mll's
    get_minecraft_directory) so versions/mods/saves were shared with
    TLauncher, the vanilla launcher, and every mod loader installer. That
    sharing is exactly the collision this replaces: another launcher's
    install or update could wipe/replace folders Cubeon was actively using,
    and Cubeon's per-launch mods sync was stomping folders other launchers
    read. Now everything Minecraft-related Cubeon touches lives under one
    private root it owns outright.

    CUBEON_GAME_DIR, when set, wins over the default - the test suite uses
    it to point every cubeon module at a throwaway directory without
    touching a real HOME.
    """
    override = os.environ.get("CUBEON_GAME_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return str(Path.home() / ".cubeon_minecraft")


MINECRAFT_DIR = _default_minecraft_dir()
MODS_DIR = os.path.join(MINECRAFT_DIR, "mods")

# The visible global mod store: ONE physical, human-named copy of every mod
# jar Cubeon has ever installed, browsable by the user like any folder
# (sodium-fabric-0.9.2.jar, not a hash). Profiles link into it instead of
# holding their own bytes, so a mod already in the store is reused by every
# other profile/instance with no network and no duplicate download.
#
# This deliberately lives OUTSIDE MODS_DIR: the game folder's mods/ is wiped
# and rebuilt from the active profile at every launch, so the store must be a
# sibling the sync never touches.
GLOBAL_MODS_DIR = os.path.join(MINECRAFT_DIR, "global_mods")

# Resource packs and shaders now follow the SAME model as mods: a real copy
# lives in the global content store, the (version, loader) profile holds a
# link to it, and the game folder is a staging area rebuilt at every launch
# from the active profile.
#
# These two folders are what the GAME reads. They are staging, exactly like
# MODS_DIR: sync_content_to_game() empties what Cubeon staged and re-links the
# active profile's packs here before the game starts, which is what finally
# makes packs and shaders change when the user changes instance. A file the
# user drops in here by hand is adopted into the profile being played (never
# deleted), so nothing anyone placed manually can go missing.
RESOURCEPACKS_DIR = os.path.join(MINECRAFT_DIR, "resourcepacks")
SHADERPACKS_DIR = os.path.join(MINECRAFT_DIR, "shaderpacks")

# The visible global content store - the packs/shaders equivalent of
# GLOBAL_MODS_DIR: one human-named copy of each pack per content type, with
# profiles linking into it. Deliberately OUTSIDE the two staging folders
# above, for the same reason the mod store is: the launch sync rebuilds those.
GLOBAL_CONTENT_DIR = os.path.join(MINECRAFT_DIR, "global_content")

# ---------------------------------------------------------------------------
# Per-instance game folders (what --gameDir points at)
# ---------------------------------------------------------------------------
# Minecraft keeps worlds (saves/), mod configs (config/, options.txt), the
# server list and everything else the player changes relative to --gameDir.
# Cubeon passed ONE game dir for every install, so every instance showed the
# same world list and the same configs: changing a video setting in 1.21 also
# changed it for 1.8.9, and a world created in one instance was "the" world in
# all of them.
#
# Each install now gets its own folder under INSTANCES_GAME_DIR, created on
# first launch (see game_dir_for). The folders that are deliberately SHARED -
# the staged mods/, the staged resourcepacks/ and shaderpacks/, and the
# CustomSkinLoader config plus the screenshot/crash folders the launcher reads
# - are linked into it, so the launch sync, the skin setup, the gallery and
# the crash report reader keep their single existing path. Everything the GAME
# itself writes is per instance.
#
# If a link cannot be created (a filesystem with no symlink/junction support)
# the launch falls back to the shared MINECRAFT_DIR: the old behaviour, never
# a half-separated instance.
INSTANCES_GAME_DIR = os.path.join(MINECRAFT_DIR, "instances")
ACTIVE_INSTANCE_PATH = os.path.join(INSTANCES_GAME_DIR, "active.json")
_INSTANCE_MARKER = ".cubeon-instance.json"
_ADOPTED_MARKER = ".cubeon-adopted"

# Linked from MINECRAFT_DIR into every instance folder. Not "config" or
# "saves": those are exactly what must differ per instance.
SHARED_GAME_LINKS = ("mods", "resourcepacks", "shaderpacks", "CustomSkinLoader",
                     "screenshots", "crash-reports")

# Moved out of the shared root into the first instance folder that is created,
# so the world/config the player already had does not vanish on update.
LEGACY_PER_INSTANCE = ("saves", "config", "options.txt", "servers.dat")

# Real folders in every instance (never links): the things that must not be
# shared. Created up front so the player sees them when browsing the folder.
INSTANCE_ONLY_DIRS = ("saves", "config")


CUBEON_HOME = str(Path.home() / ".cubeon_launcher")
CONFIG_PATH = os.path.join(CUBEON_HOME, "config.json")
CACHE_DIR = os.path.join(CUBEON_HOME, "cache")

# Java runtimes Cubeon downloads and manages itself, one folder per major
# version (runtimes/17, runtimes/21, ...). A system Java always wins over
# these - they exist so a machine with NO JDK can still install and play
# without going to adoptium.net by hand. Kept out of the game folder so a
# runtime is never mistaken for game content, and out of `bin/` (which holds
# helper tools) so "what is this 200 MB folder" has one obvious answer.
RUNTIMES_DIR = os.path.join(CUBEON_HOME, "runtimes")

SKINS_DIR = os.path.join(CUBEON_HOME, "skins")
SKINS_META_PATH = os.path.join(SKINS_DIR, "skins.json")

CAPES_DIR = os.path.join(CUBEON_HOME, "capes")

# CustomSkinLoader (the client-side skin mod Cubeon installs) - these are the
# real on-disk locations from CSL's own docs. Note there is no "config/"
# component and the folder is capitalized; getting this wrong means CSL
# silently never sees the file, which is exactly the bug this replaced.
#   .minecraft/CustomSkinLoader/LocalSkin/{skins,capes,elytras}/<USERNAME>.png
# CSL also reads extra skin-source definitions out of ExtraList/, which is the
# supported way to register a skin server without rewriting the user's own
# CustomSkinLoader.json.
#
# IMPORTANT: LocalSkin textures are visible only to the local player - CSL's
# docs state "LocalSkin won't be seen by others". Making other players see a
# skin requires the network skin API (see agents/docs/phase1-skins-capes.md).
CSL_DIR = os.path.join(MINECRAFT_DIR, "CustomSkinLoader")
CSL_CONFIG_PATH = os.path.join(CSL_DIR, "CustomSkinLoader.json")
CSL_LOCAL_SKINS_DIR = os.path.join(CSL_DIR, "LocalSkin", "skins")
CSL_LOCAL_CAPES_DIR = os.path.join(CSL_DIR, "LocalSkin", "capes")
CSL_EXTRALIST_DIR = os.path.join(CSL_DIR, "ExtraList")

PFP_DIR = os.path.join(CUBEON_HOME, "profile")

SERVERS_DIR = os.path.join(CUBEON_HOME, "servers")

# Helper executables Cubeon downloads rather than bundles. Kept out of the
# app directory so a Cubeon reinstall or update doesn't force a re-download,
# and out of .minecraft so it's never mistaken for a mod.
BIN_DIR = os.path.join(CUBEON_HOME, "bin")

# Mod profiles - each (mc_version, loader) combo gets its own mods folder,
# so "installed" is always literally true for what's currently selected
# instead of being guessed/version-matched after the fact.
#
# Profiles now hold LINKS into GLOBAL_MODS_DIR (one real copy of each mod,
# shared by every profile that wants it), plus per-jar .cubeon.json sidecars.
# Jars that predate the store still sit here as plain files and keep working.
PROFILES_DIR = os.path.join(CUBEON_HOME, "mod_profiles")

MOD_META_SUFFIX = ".cubeon.json"
PROFILE_META_FILENAME = "_profile.json"

# Per-instance sidecar written INSIDE a version folder. It records the mod
# profile key that instance owns, so two installs of the same (mc_version,
# loader) pair - most importantly an isolated modpack next to a hand-built
# Fabric profile - never share a mods folder. Installs without this file keep
# the legacy shared (mc_version, loader) profile.
INSTANCE_META_FILENAME = "_cubeon_instance.json"


def ensure_disk_space(dest_dir: str, needed_bytes: int, what: str = "download") -> None:
    """Refuse a big download/copy when the destination drive is obviously too
    full, with a human sentence instead of a half-written file and a cryptic
    OSError deep in the install.

    A 10% margin is added on top of `needed_bytes` because archives extract,
    servers grow worlds, and "exactly enough" is how partial installs happen.
    Unmeasurable volumes (or a missing dir) stay silent - this is a guard,
    not a gate.
    """
    import shutil
    try:
        directory = os.path.abspath(os.path.expanduser(dest_dir or os.getcwd()))
        while not os.path.isdir(directory):
            parent = os.path.dirname(directory)
            if parent == directory:
                return
            directory = parent
        free = shutil.disk_usage(directory).free
    except OSError:
        return
    needed = int(needed_bytes * 1.1) + 64 * 1024 * 1024
    if free < needed:
        mb = lambda b: max(1, b // (1024 * 1024))
        raise RuntimeError(
            f"Not enough disk space for the {what}: it needs about "
            f"{mb(needed_bytes)} MB, but only {mb(free)} MB is free. "
            f"Free up some space and try again.")


def ensure_dirs() -> None:
    """Creates every directory Cubeon needs up front, so no module has to
    remember to os.makedirs() its own corner before first use.

    Never raises. This runs at import time, which means an exception here
    happens before there is any window to show it in - the user would get a
    console traceback and a launcher that doesn't open, over something as
    recoverable as one unwritable folder. Each feature already fails with its
    own specific message when its directory is missing, and that message is
    vastly more useful than a stack trace at startup.
    """
    for d in (
        CUBEON_HOME, CACHE_DIR, SKINS_DIR,
        CAPES_DIR, PFP_DIR, SERVERS_DIR, BIN_DIR, RUNTIMES_DIR,
    ):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as ex:
            log.warning("couldn't create %s (%s) - features needing it will "
                        "report their own error", d, ex.__class__.__name__)


ensure_dirs()


# ---------------------------------------------------------------------------
# Per-instance game folders (see the INSTANCES_GAME_DIR comment above)
# ---------------------------------------------------------------------------

def _instance_slug(version_id: str) -> str:
    """A folder name for an install id. Kept readable (the user browses it),
    never empty, never a path separator, and never "." / ".."."""
    raw = str(version_id or "").strip()
    slug = "".join(c if (c.isalnum() or c in "._-") else "_" for c in raw)
    slug = slug.strip("._-") or "default"
    return slug[:80]


def _read_marker(path: str) -> dict:
    try:
        import json
        with open(os.path.join(path, _INSTANCE_MARKER), "r",
                  encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _link_dir(name: str, target: str) -> bool:
    """Make `target/name` point at `MINECRAFT_DIR/name`.

    symlink first; on Windows a directory junction (mklink /J) needs no
    administrator rights, which os.symlink does. A hardlink is impossible for
    a directory, so a filesystem that supports neither gets False and the
    caller falls back to the shared folder.
    """
    source = os.path.join(MINECRAFT_DIR, name)
    link = os.path.join(target, name)
    try:
        os.makedirs(source, exist_ok=True)
    except OSError:
        return False
    if os.path.islink(link):
        if os.path.realpath(link) == os.path.realpath(source):
            return True                  # idempotent: already linked
        # A symlink holds no data, so re-pointing ours is safe even if a
        # stale/broken one was left behind by an interrupted first run.
        try:
            os.unlink(link)
        except OSError:
            return False
    elif os.path.isdir(link):
        # A real folder can only be the user's own. Replace an empty one (an
        # interrupted attempt); keep a populated one rather than delete it.
        try:
            if os.listdir(link):
                log.warning("%s already exists as a real folder in the "
                            "instance - leaving it", name)
                return True
            os.rmdir(link)
        except OSError:
            return False
    try:
        os.symlink(source, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name == "nt":
        try:
            import subprocess
            completed = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link, source],
                capture_output=True, timeout=15)
            if completed.returncode == 0 and os.path.isdir(link):
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    log.warning("couldn't link %s into the instance game folder - using the "
                "shared game folder for this instance", name)
    return False


def _adopt_legacy_state(target: str) -> None:
    """Move the player's pre-instance-folder world/config into the FIRST
    instance folder ever created.

    Before this change every install shared MINECRAFT_DIR/saves, config,
    options.txt and servers.dat. Leaving them there would make them invisible
    to every instance (they'd each start empty), i.e. the update would look
    like it deleted the player's world. Moving (not copying) keeps the
    gigabytes single, and only the first install to launch adopts them - the
    instance the player goes on to play, which is the same instance they were
    playing before the update.
    """
    marker = os.path.join(INSTANCES_GAME_DIR, _ADOPTED_MARKER)
    if os.path.exists(marker):
        return
    try:
        os.makedirs(INSTANCES_GAME_DIR, exist_ok=True)
    except OSError:
        return
    for name in LEGACY_PER_INSTANCE:
        source = os.path.join(MINECRAFT_DIR, name)
        dest = os.path.join(target, name)
        if not os.path.exists(source):
            continue
        if os.path.exists(dest):
            # The empty saves/ or config/ this instance was just given is not
            # "the player's data" - only then may the old contents take its
            # place. Anything already in it belongs to this instance.
            try:
                if not (os.path.isdir(dest) and not os.listdir(dest)):
                    continue
                os.rmdir(dest)
            except OSError:
                continue
        try:
            os.replace(source, dest)     # same volume: instant, atomic rename
        except OSError:
            try:
                import shutil
                if os.path.isdir(source):
                    shutil.move(source, dest)
                else:
                    shutil.copy2(source, dest)
                    os.remove(source)
            except OSError:
                # A locked options.txt (game still running) is not a reason to
                # fail the launch: it simply stays shared for this one file.
                log.warning("couldn't move the shared %s into the instance "
                            "folder", name, exc_info=True)
    # Written only once the pass is done: a crash mid-move must not mark the
    # migration complete while files are still in the shared root. A retry is
    # harmless - whatever already moved is skipped by the dest check above.
    try:
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write("legacy world/config moved into the first instance folder\n")
    except OSError:
        pass


def game_dir_for(version_id: "str | None", *, create: bool = True) -> str:
    """The --gameDir for one install.

    Returns MINECRAFT_DIR when there is no install id or when the filesystem
    refused the shared links - both mean "behave exactly like before this
    feature". `create=False` returns where a launch WOULD put it and creates
    nothing: a read-only caller (the import UI asking "is this world already
    in that instance?") must not create folders or trigger the one-time
    adoption, which would hand the player's world to an instance they never
    launched. Registered instances fail closed on damaged storage metadata;
    they must never fall back to the shared folder.
    """
    if version_id == "cubeon-rust-26.3":
        from .rust_engine import game_dir
        return game_dir(create=create)
    if not version_id:
        return MINECRAFT_DIR
    from . import storage
    if create:
        storage.assert_writable()
    direct = storage.game_dir(version_id, create=create)
    if direct:
        return direct
    slug = _instance_slug(version_id)
    path = os.path.join(INSTANCES_GAME_DIR, slug)
    if os.path.isdir(path):
        marker = _read_marker(path)
        known = marker.get("version_id")
        if known and known != version_id:
            # Two ids that sanitize the same ("a b" / "a_b"): keep them apart.
            import hashlib
            suffix = hashlib.sha1(str(version_id).encode("utf-8")).hexdigest()[:8]
            path = os.path.join(INSTANCES_GAME_DIR, f"{slug}-{suffix}")
        if os.path.isdir(path):
            if create:
                # Retry a migration an earlier crash left half-done; a
                # completed one is a single existence check.
                _adopt_legacy_state(path)
                for name in INSTANCE_ONLY_DIRS:
                    os.makedirs(os.path.join(path, name), exist_ok=True)
            return path
    if not create:
        return path
    try:
        os.makedirs(path, exist_ok=True)
        try:
            from .atomicio import write_json
            write_json(os.path.join(path, _INSTANCE_MARKER),
                       {"version_id": version_id})
        except OSError:
            pass
        for name in SHARED_GAME_LINKS:
            if not _link_dir(name, path):
                return MINECRAFT_DIR    # never launch half-separated
        _adopt_legacy_state(path)
        for name in INSTANCE_ONLY_DIRS:
            os.makedirs(os.path.join(path, name), exist_ok=True)
        return path
    except OSError:
        log.warning("couldn't create the game folder for %s - using the "
                    "shared one", version_id, exc_info=True)
        return MINECRAFT_DIR


def running_game_dir(state, supplied: str | None) -> str | None:
    """Match an in-game request to the directory of its running instance."""
    if not isinstance(supplied, str) or not supplied:
        return None
    requested = os.path.normcase(os.path.realpath(supplied))
    sessions = state.get("running_sessions")
    records = (sessions.items() if sessions is not None
               else ((state.get("running_version"), {}),))
    for version_id, record in records:
        if version_id:
            expected = record.get("game_dir") or game_dir_for(version_id, create=False)
            if os.path.normcase(os.path.realpath(expected)) == requested:
                return expected
    return None


def set_active_game_dir(path: str) -> None:
    """Remember the instance that is being played.

    Launcher features that act on "your worlds/configs" (import, backup, P2P
    asset sharing) have no version in hand; they mean the instance you are
    playing, which is the last one launched.
    """
    try:
        from .atomicio import write_json
        write_json(ACTIVE_INSTANCE_PATH, {"game_dir": os.path.abspath(path)})
    except OSError:
        log.debug("couldn't record the active instance", exc_info=True)


def active_game_dir() -> str:
    """The game folder of the instance being played (or MINECRAFT_DIR before
    the first launch). Read-only and cheap: one small JSON."""
    try:
        import json
        with open(ACTIVE_INSTANCE_PATH, "r", encoding="utf-8") as fh:
            path = (json.load(fh) or {}).get("game_dir")
        if path:
            from . import storage
            value = storage.registry()
            for vid, ident in value["instances"].items() if value else ():
                try:
                    ident = storage._name(ident)
                except ValueError:
                    continue
                folder = storage.root() / "instances" / ident
                if Path(path).absolute().is_relative_to(folder.absolute()):
                    # The current folder still belongs to its registered
                    # instance even if its manifest was deleted. Validate it
                    # before returning a path that skin/world writers use.
                    return storage.game_dir(vid)
            for vid, meta, _profile in storage.instance_profiles(skip_damaged=True):
                if meta.get("legacy_game_dir") == path or path in meta.get("previous_game_dirs", []):
                    return storage.game_dir(vid)
            if os.path.isdir(path):
                return path
    except (OSError, ValueError):
        pass
    return MINECRAFT_DIR


def instance_csl_path(legacy_path: str) -> str:
    """Resolve live skin writes to the running instance, including after selection changes."""
    from . import storage
    if not storage.enabled():
        return legacy_path
    storage.assert_writable()
    relative = os.path.relpath(legacy_path, CSL_DIR)
    if relative.startswith(".."):
        return legacy_path
    active = active_game_dir()
    base = os.path.join(active, "CustomSkinLoader")
    if active == MINECRAFT_DIR:
        base = os.path.join(CUBEON_HOME, "skin-mirror")
    return os.path.join(base, relative)

