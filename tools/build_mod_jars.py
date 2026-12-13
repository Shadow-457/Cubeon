"""
Builds one Cubeon Client jar per Minecraft version and puts them where the
launcher looks for them.

    python3 tools/build_mod_jars.py                 # every bracket (all 24)
    python3 tools/build_mod_jars.py 1.20.2          # just this one
    python3 tools/build_mod_jars.py --list          # show the matrix
    python3 tools/build_mod_jars.py --no-copy       # leave jars in mod/build/libs

Every bracket goes through Gradle and fabric-loom, and there is no longer a
second path. Remapping is the obvious reason for the obfuscated ones: 1.20-1.21.11
ship obfuscated, and their sources are written in Yarn names, which only loom can
turn into the intermediary references the real game needs. The 26.x brackets need
no remapping at all, but they do need Fabric API on the compile classpath (the
HUD is built on HudRenderCallback / HudElementRegistry / KeyBindingHelper), and
the API ships as a bundle of nested module jars - which javac cannot read and
loom can. So Gradle builds all 24, and the first build of each version needs a
network to fetch that Minecraft, its Yarn mappings and Fabric API.

Jars land in ~/.cubeon_launcher/cache/ and assets/jars/. A fresh build is
available the next time the launcher runs from source. Packaged launchers use
their bundled JAR when available. Every JAR is verified before being copied
because Fabric silently ignores JARs missing fabric.mod.json.

Gradle itself has to run on JVM 25 or newer (loom 1.18 needs it) while the mod
still emits Java 17 bytecode. This script finds a 25+ JDK and points JAVA_HOME at
it for the build, so the system gradle/wrapper can stay on whatever it likes.
"""
import argparse
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD_DIR = os.path.join(ROOT, "mod")
LIBS_DIR = os.path.join(MOD_DIR, "build", "libs")
BRACKETS = os.path.join(MOD_DIR, "brackets.json")
HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, ".cubeon_launcher", "cache")
# The distributable copy: every verified build also lands here, so the repo's
# assets folder is a self-contained shippable (a packaged launcher reads ONLY
# this location - see cubeonfriends.find_jar).
ASSETS_JARS = os.path.join(ROOT, "assets", "jars")
CLIENT_V2_DIR = Path(ROOT, "cubeon-client-v2")
CLIENT_V2_ASSETS = Path(ASSETS_JARS, "client-v2")
LOGO_ASSETS = {
    "assets/cubeon-client/icon.png": Path(ROOT, "assets/icon_128.png"),
    "assets/cubeon-client/textures/font/cubeon_client.png": Path(ROOT, "assets/icon_16.png"),
    "assets/cubeon-client/textures/gui/startup-logo.png": Path(ROOT, "assets/icon_32.png"),
}
STARTUP_LOGO_PIXELS = "assets/cubeon-client/textures/gui/startup-logo.argb"
VERIFIED_COSMETIC_TEXTURES = (
    *(f"back_{wing}_wings{size}.png" for wing in ("ember", "frost", "leaf", "void", "aurora")
      for size in ("", "_small", "_flat")),
    "aura_math.png",
)


def startup_logo_pixels():
    """Pack the original icon as 32 × 32 big-endian ARGB pixels for Java."""
    from PIL import Image

    with Image.open(Path(ROOT, "assets/icon_32.png")) as image:
        if image.size != (32, 32):
            raise ValueError("The startup logo must be 32 × 32 pixels")
        rgba = image.convert("RGBA").tobytes()
    return b"".join(bytes((rgba[index + 3],)) + rgba[index:index + 3] for index in range(0, len(rgba), 4))

# What a healthy jar must contain. The two resources are the whole reason the mod
# loads at all, the mixins are the one thing most likely to be missing if a
# compile half-failed, and the Cubeon Client classes prove the HUD overlay was layered in
# (a bracket whose overlays list is wrong still builds - it just builds without
# the HUD, and a missing com/cubeon/client/hud class is the only cheap way to see that).
REQUIRED_ENTRIES = ("fabric.mod.json",
                    "com/cubeon/client/chat/ChatStack.class",
                    "com/cubeon/client/ModFileCount.class",
                    "com/cubeon/client/mixin/ModMenuCountMixin.class",
                    "com/cubeon/client/hud/HudFeatures.class",
                    "com/cubeon/client/hud/ExtraHud.class",
                    "com/cubeon/client/hud/HudReadings.class",
                    "com/cubeon/client/ui/HudIcon.class",
                    "com/cubeon/client/mixin/AutoSprintMixin.class",
                    "com/cubeon/client/hud/FullBright.class",
                    "com/cubeon/client/hud/RemoveFog.class",
                    "com/cubeon/client/mixin/FullBrightLightmapMixin.class",
                    "com/cubeon/client/mixin/FullBrightOptionMixin.class",
                    "com/cubeon/client/mixin/ComboDamageMixin.class",
                    "com/cubeon/client/ChunkDistanceOptions.class",
                    "com/cubeon/client/mixin/ChunkDistanceOptionsMixin.class",
                    "com/cubeon/client/mixin/LocalSimulationDistanceMixin.class",
                    "com/cubeon/client/mixin/SodiumLegacyDistanceMixin.class",
                    "com/cubeon/client/mixin/SodiumDistanceMixin.class",
                    "com/cubeon/client/ui/FriendsPanel.class",
                    "com/cubeon/client/ui/ClientToasts.class",
                    "com/cubeon/client/hud/screen/FriendsChatScreen.class",
                    "com/cubeon/client/hud/screen/FriendsToastRenderer.class",
                    "com/cubeon/client/mixin/ChatStackMixin.class",
                    "cubeon-client.mixins.json",
                    "cubeon-client.freelook.mixins.json",
                    "com/cubeon/client/hud/Freelook.class",
                    "com/cubeon/client/hud/FreelookController.class",
                    "com/cubeon/client/mixin/FreelookCameraMixin.class",
                    "com/cubeon/client/mixin/FreelookScrollMixin.class",
                    "assets/cubeon-client/lang/en_us.json",
                    "assets/cubeon-client/icon.png",
                    "com/cubeon/client/CubeonClient.class",
                    "com/cubeon/client/WorldPlayers.class",
                    "com/cubeon/client/TabLogo.class",
                    "assets/cubeon-client/font/cubeon_client.json",
                    "assets/cubeon-client/textures/font/cubeon_client.png",
                    "com/cubeon/client/emotes/EmoteState.class",
                    "com/cubeon/client/emotes/EmotePose.class",
                    "com/cubeon/client/emotes/EmoteWheel.class",
                    "com/cubeon/client/emotes/EmoteFavorites.class",
                    "com/cubeon/client/emotes/EmoteClient.class",
                    "com/cubeon/client/mixin/EmoteModelMixin.class",
                    "com/cubeon/client/hud/screen/EmoteMenuScreen.class",
                    "com/cubeon/client/hud/screen/ClientUiFont.class",
                    "com/cubeon/client/hud/screen/ClientUiDraw.class",
                    "com/cubeon/client/hud/screen/CubeonHudMenuScreen.class",
                    "com/cubeon/client/hud/screen/MoveOverlayScreen.class",
                    "com/cubeon/client/ui/ClientUi.class",
                    "com/cubeon/client/ui/MenuUi.class",
                    "com/cubeon/client/ui/ClientTheme.class",
                    "com/cubeon/client/ui/ThemeMenu.class",
                    "com/cubeon/client/ui/HudMenu.class",
                    "com/cubeon/client/ui/SkinMenu.class",
                    "com/cubeon/client/skins/SkinLibrary.class",
                    "com/cubeon/client/skins/SkinPreview.class",
                    "com/cubeon/client/skins/CosmeticPreview.class",
                    "com/cubeon/client/skins/LiveSkin.class",
                    "com/cubeon/client/skins/RemoteSkins.class",
                    "com/cubeon/client/skins/RemoteSkins$Skin.class",
                    "com/cubeon/client/skins/RemoteSkinTexture.class",
                    "com/cubeon/client/skins/LiveCape.class",
                    "com/cubeon/client/skins/LiveCapeTexture.class",
                    "com/cubeon/client/skins/CapeFrames.class",
                    "com/cubeon/client/skins/CapeAnimation.class",
                    "com/cubeon/client/skins/LiveSkinTexture.class",
                    "com/cubeon/client/skins/CosmeticSkinTexture.class",
                    "com/cubeon/client/mixin/LiveSkinMixin.class",
                    "com/cubeon/client/hud/screen/SkinLibraryScreen.class",
    "com/cubeon/client/hud/screen/SkinNative.class",
    "com/cubeon/client/mixin/SkinTitleMenuMixin.class",
                    "com/cubeon/client/ui/HudEditorChrome.class",
                    "assets/cubeon-client/font/ui.json",
                    "assets/cubeon-client/font/ui.ttf",
                    "assets/cubeon-client/font/OFL-Inter.txt",
                    "assets/cubeon-client/textures/ui/rounded.png",
                    "assets/cubeon-client/textures/ui/rounded-rims.png",
                    "com/cubeon/client/mixin/OwnNameTagMixin.class",
                    "assets/cubeon-client/textures/ui/icons.png",
                    "assets/cubeon-client/textures/ui/wheel-8.png",
                    "com/cubeon/client/TabListTag.class",
                    "com/cubeon/client/mixin/PlayerTabOverlayMixin.class",
                    "com/cubeon/client/mixin/YggdrasilSessionServiceMixin.class",
                    "com/cubeon/client/hud/CubeonHudClient.class",
                    "com/cubeon/client/hud/CubeonHudKeybinds.class",
                    "com/cubeon/client/hud/CubeonHudConfig.class",
                    "com/cubeon/client/hud/CubeonHud.class",
                    "com/cubeon/client/hud/EnemyHealthBar.class",
                    "com/cubeon/client/hud/EnemyHealthBar$Pose.class",
                    "com/cubeon/client/hud/EnemyHealthRenderer.class",
                    # Cosmetics: the shared catalogue/selection/geometry plus the
                    # era overlay's registration class. A bracket whose overlays
                    # list lost the cosmetics entry still builds - it just ships
                    # no renderer - so the class and the bundled catalogue are
                    # the cheap way to catch that here.
                    "com/cubeon/client/cosmetics/CosmeticCatalog.class",
                    "com/cubeon/client/cosmetics/CosmeticGeometry.class",
                    "com/cubeon/client/cosmetics/CosmeticGeometry$FeatherWeight.class",
                    "com/cubeon/client/cosmetics/CosmeticCatalog$Feather.class",
                    "com/cubeon/client/cosmetics/CosmeticAnimation.class",
                    "com/cubeon/client/cosmetics/WingAction.class",
                    "com/cubeon/client/cosmetics/CosmeticSelection.class",
                    "com/cubeon/client/cosmetics/CosmeticSelection$Items.class",
                    "com/cubeon/client/cosmetics/CosmeticView.class",
                    "com/cubeon/client/cosmetics/CosmeticElytra.class",
                    "com/cubeon/client/cosmetics/CosmeticSkinCoverage.class",
                    "com/cubeon/client/cosmetics/CosmeticSkinCoverage$Pixels.class",
                    "com/cubeon/client/mixin/CosmeticLayersAccessor.class",
                    "com/cubeon/client/mixin/CosmeticElytraMixin.class",
                    "com/cubeon/client/mixin/CosmeticSkinVisibilityMixin.class",
                    "com/cubeon/client/cosmetics/CosmeticPlayers.class",
                    "com/cubeon/client/cosmetics/RemoteCosmetics.class",
                    "com/cubeon/client/cosmetics/CosmeticsClient.class",
                    "assets/cubeon-client/cosmetics/catalog.json",
                    "assets/cubeon-client/textures/cosmetics/shoulder_ember_fox.png")

# Zoom brackets: hold-to-zoom uses FOV narrowing, the wheel
# and a slowed/smoothed mouse-look hook. A mixin class that is compiled but not listed
# in a config does nothing, and one listed without being present is a startup
# warning, so both the config and the classes are required together.
REQUIRED_ENTRIES_ZOOM = ("cubeon-client.zoom.mixins.json",
                         "com/cubeon/client/hud/Zoom.class",
                         "com/cubeon/client/mixin/ZoomMixin.class",
                         "com/cubeon/client/mixin/ZoomScrollMixin.class")

# The 26.x brackets only. The HUD there measures ping through a mixin of its own,
# and a mixin that is compiled but not registered by a config silently does
# nothing - the HUD still draws, its ping is just wrong, which is exactly the
# kind of failure nobody notices. So the class and its config are required.
REQUIRED_ENTRIES_26X = ("cubeon-client-hud.mixins.json",
                        "com/cubeon/client/mixin/FreelookLookMixin.class",
                        "com/cubeon/client/hud/mixin/ClientPacketListenerMixin.class")

# The old frame-accumulation blur and removed crosshair effects stay absent.
# cameraMotionBlur is a separate opt-in current-scene effect.
REQUIRED_ENTRIES_CAMERA_BLUR = (
    "cubeon-client.camera-blur.mixins.json",
    "com/cubeon/client/hud/CameraBlur.class",
    "com/cubeon/client/hud/blur/CameraBlurRenderer.class",
    "com/cubeon/client/hud/blur/mixin/CameraBlurMixin.class",
    "com/cubeon/client/hud/blur/mixin/CameraBlurReloadMixin.class",
)
REQUIRED_ENTRIES += REQUIRED_ENTRIES_CAMERA_BLUR
REQUIRED_ENTRIES += ("com/cubeon/client/ui/StartupUi.class",
                     "com/cubeon/client/MenuKeyMigration.class",
                     "com/cubeon/client/mixin/GuiScaleDefaultMixin.class",
                     "com/cubeon/client/mixin/StartupLoadingMixin.class",
                     "assets/cubeon-client/textures/gui/startup-logo.png",
                     STARTUP_LOGO_PIXELS)

REMOVED_FEATURE_MARKERS = (b"/motionblur", b"motionblurmixin", b"motionblurstrength",
                           b"temporalmotionblur", b"temporalblurstrength", b"motion_plus", b"temporalblur.class",
                           b'"motionblur"', b"\x00\x0amotionblur", b'"cubeonclient.hud.motion_blur"', b"dynamiccrosshair",
                           b"dynamic_crosshair", b"crosshairscale", b"crosshairmixin",
                           b"cubeon-client-crosshair", b"rendertargethighlight",
                           b"customreticle", b"reticlemode", b"reticlesize", b"minimap",
                           b"extrahud$maprun", b"extrahud$blip", b"extrahud$waypoint", b"extrahud$terrain")


def removed_feature_entries(jar):
    """Find removed effects in archive paths and compiled/config/resource data."""
    found = []
    for name in jar.namelist():
        path = name.encode("utf-8").lower()
        data = jar.read(name).lower() if name.endswith((".class", ".json", ".fsh")) else b""
        if (any(marker in path or marker in data for marker in REMOVED_FEATURE_MARKERS)
                or re.search(rb"motion_blur(?!_plus)", path)
                or re.search(rb"motion_blur(?!_plus)", data)):
            found.append(name)
    return found

# Loom 1.18 (all 24 brackets) refuses to start on an older JVM, and the system
# gradle here runs on 21, so the build needs an explicit JAVA_HOME.
GRADLE_JVM_MIN = 25


def load_matrix():
    with open(BRACKETS, encoding="utf-8") as handle:
        return json.load(handle)


def gradle_command():
    """The wrapper if the repo has one, otherwise a system gradle."""
    for candidate in ("gradlew.bat" if os.name == "nt" else "gradlew",):
        path = os.path.join(MOD_DIR, candidate)
        if os.path.isfile(path):
            return [path]
    found = shutil.which("gradle")
    return [found] if found else None


def java_feature(java):
    """The Java feature release of a java binary, e.g. 26, or 0 if it is broken."""
    try:
        run = subprocess.run([java, "-version"], capture_output=True, text=True)
    except OSError:
        return 0
    text = (run.stdout or "") + (run.stderr or "")
    match = re.search(r'version "(\d+)', text)
    if run.returncode != 0 or not match:
        return 0
    feature = int(match.group(1))
    # "1.8.0_392" -> 8, for the ancient installs that still say 1.x
    if feature == 1:
        minor = re.search(r'version "1\.(\d+)', text)
        feature = int(minor.group(1)) if minor else 0
    return feature


def find_gradle_jvm():
    """A 25+ JDK to run Gradle on. Returns (feature, home) or (0, None)."""
    candidates = []
    env_home = os.environ.get("JAVA_HOME")
    if env_home:
        candidates.append(env_home)
    candidates.extend(glob.glob(os.path.join(HOME, "jdks", "*")))
    candidates.extend(glob.glob(os.path.join(HOME, ".gradle", "jdks", "*")))
    candidates.extend(glob.glob("/usr/lib/jvm/*"))
    found = []
    for home in candidates:
        java = os.path.join(home, "bin", "java.exe" if os.name == "nt" else "java")
        if not os.path.isfile(java):
            continue
        feature = java_feature(java)
        if feature >= GRADLE_JVM_MIN:
            found.append((feature, home))
    found.sort(reverse=True)
    return found[0] if found else (0, None)


def build_with_gradle(bracket, jar_name, gradle, jvm_home, *, v2_compat=False, offline=False):
    if not gradle:
        return None, ("no gradle found (install Gradle, or add a wrapper to mod/) - "
                      "loom is what remaps the obfuscated brackets and what can "
                      "read Fabric API's nested jars")
    if not jvm_home:
        return None, (f"no JDK {GRADLE_JVM_MIN}+ found to run Gradle on "
                      f"(loom 1.18 needs one). Install one in ~/jdks or set JAVA_HOME.")
    env = dict(os.environ)
    env["JAVA_HOME"] = jvm_home
    tasks = ["assemble", "-PclientV2Compat"] if v2_compat else ["build"]
    if offline:
        tasks.append("--offline")
    run = subprocess.run(gradle + tasks + [f"-PmcVersion={bracket['key']}"],
                         cwd=MOD_DIR, env=env)
    path = os.path.join(LIBS_DIR, jar_name)
    if run.returncode != 0 or not os.path.isfile(path):
        return None, "gradle build failed"
    return path, None


def build_full_v2(bracket, version, jar_name, jvm_home, *, offline=False):
    wrapper = CLIENT_V2_DIR / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if not jvm_home or not wrapper.is_file():
        return None, "the full v2 build needs its private source and a JDK 25+"
    env = {**os.environ, "JAVA_HOME": jvm_home}
    key = bracket["key"]
    command = [str(wrapper), "assemble", f"-Pminecraft_version={key}",
               f"-Pmod_version={version}+mc{key}"]
    if key in {"1.21.11", "1.20.1"}:
        command.append("-Ploom_version=1.19.7")
    if offline:
        command.append("--offline")
    run = subprocess.run(command, cwd=CLIENT_V2_DIR, env=env)
    path = CLIENT_V2_DIR / "build" / "libs" / jar_name
    if run.returncode or not path.is_file():
        return None, "full v2 assembly failed"
    return str(path), None


def stage_v2(path, jar_name, bracket, version, *, full_v2):
    with zipfile.ZipFile(path) as jar:
        metadata = json.loads(jar.read("fabric.mod.json"))
        entry = "cubeon-client-v2.ui.mixins.json"
        menu = json.loads(jar.read(entry))
        if entry not in [m["config"] if isinstance(m, dict) else m for m in metadata["mixins"]]:
            raise ValueError("the native menu mixin config is not registered")
        if "HomeMenuMixin" not in menu["client"]:
            raise ValueError("the native menu shortcut hook is not registered")
        jar.getinfo("com/cubeon/client/v2/mixin/HomeMenuMixin.class")
        if full_v2:
            jar.getinfo("net/cubeonclient/hud/gui/screens/ClickGUIScreen.class")
    if (metadata["id"] != "cubeon-client"
            or metadata["version"] != f"{version}+mc{bracket['key']}"
            or metadata["depends"]["minecraft"] != bracket["depends"]):
        raise ValueError("the JAR descriptor does not match this Fabric bracket")
    CLIENT_V2_ASSETS.mkdir(parents=True, exist_ok=True)
    destination = CLIENT_V2_ASSETS / jar_name
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copyfile(path, temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return str(destination)


def verify(jar_path, bracket=None, *, allow_retained_release=False,
           require_catalog_resources=False):
    """Checks a built jar is one Fabric will actually load. Returns an error."""
    required = list(REQUIRED_ENTRIES)
    if allow_retained_release:
        # Older shipped classes can still read the PNG. Verify the packed
        # resource below whenever it is present or the class needs it.
        required.remove(STARTUP_LOGO_PIXELS)
    overlays = set(bracket.get("overlays", [])) if bracket else set()
    # Shipping may deliberately retain an earlier verified binary while an
    # experimental overlay stays in source. Only its exact recorded bytes may
    # use that released overlay set; fresh build verification remains strict.
    retained = (bracket or {}).get("retained_release")
    if allow_retained_release and isinstance(retained, dict):
        try:
            digest = hashlib.sha256(Path(jar_path).read_bytes()).hexdigest()
        except OSError as exc:
            return f"jar is unreadable ({exc})"
        if digest == retained.get("sha256"):
            overlays.difference_update(retained.get("omitted_overlays", []))
    if "lod-26.3" in overlays:
        required.extend(["cubeon-client.lod.mixins.json", "com/cubeon/client/lod/LodClient.class",
                         "com/cubeon/client/lod/SodiumLodOptions.class", "com/cubeon/client/lod/LodRenderer.class",
                         "com/cubeon/client/lod/core/TilePlan.class",
                         "assets/cubeon-client/shaders/core/lod_terrain.vsh",
                         "assets/cubeon-client/shaders/core/lod_terrain.fsh",
                         "assets/cubeon-client/shaders/core/lod_compose.vsh",
                         "assets/cubeon-client/shaders/core/lod_compose.fsh"])
    if overlays.intersection({"health-legacy", "health-counter", "health-progress"}):
        required.append("com/cubeon/client/hud/LegacyHealthProjection.class")
    if overlays.intersection({"health-camera-classic", "health-camera-final"}):
        required.append("com/cubeon/client/hud/HealthCamera.class")
    if "health-projection-modern" in overlays:
        required.extend(["com/cubeon/client/hud/WorldHealthProjection.class",
                         "com/cubeon/client/hud/EnemyHealthFrame.class",
                         "com/cubeon/client/mixin/EnemyHealthProjectionMixin.class",
                         "cubeon-client.health.mixins.json"])
    if "health-world-label-1.21.11" in overlays:
        required.extend(["com/cubeon/client/hud/EnemyHealthWorldLabels.class",
                         "com/cubeon/client/mixin/EnemyHealthWorldLabelMixin.class"])
    if bracket and bracket.get("mappings") == "none":
        required.extend(REQUIRED_ENTRIES_26X)
        required.extend(["com/cubeon/client/hud/WorldHealthProjection.class",
                         "com/cubeon/client/hud/mixin/EnemyHealthGameRendererAccessor.class"])
    if bracket and any(str(o).startswith("zoom-")
                       for o in bracket.get("overlays", [])):
        required.extend(REQUIRED_ENTRIES_ZOOM)
        if bracket.get("mappings") == "yarn":
            required.append("com/cubeon/client/mixin/ZoomLookMixin.class")
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = set(zf.namelist())
            if bracket and "lod-26.3" not in overlays and any(n.startswith("com/cubeon/client/lod/") for n in names):
                return "LOD engine leaked into an unsupported overlay"
            missing = [e for e in required if e not in names]
            if missing:
                return "jar is missing " + ", ".join(missing)
            removed = removed_feature_entries(zf)
            if removed:
                return "jar contains removed game effects: " + ", ".join(removed)
            meta = zf.read("fabric.mod.json").decode("utf-8")
            freelook = json.loads(zf.read("cubeon-client.freelook.mixins.json"))
            labels = json.loads(zf.read("assets/cubeon-client/lang/en_us.json"))
            camera_blur = json.loads(zf.read("cubeon-client.camera-blur.mixins.json"))
            client_hooks = json.loads(zf.read("cubeon-client.mixins.json"))
            health_hooks = (json.loads(zf.read("cubeon-client.health.mixins.json"))
                            if "health-projection-modern" in overlays else None)
            native_health_hooks = (json.loads(zf.read("cubeon-client-hud.mixins.json"))
                                   if bracket and bracket.get("mappings") == "none" else None)
    except (OSError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        return f"jar is unreadable ({exc})"
    left = re.findall(r"\$\{(\w+)\}", meta)
    if left:
        return "fabric.mod.json still has placeholders: " + ", ".join(sorted(set(left)))
    try:
        parsed = json.loads(meta)
    except ValueError as exc:
        return f"fabric.mod.json is not valid JSON ({exc})"
    if not parsed.get("depends", {}).get("minecraft"):
        return "fabric.mod.json declares no Minecraft range"
    configs = [entry.get("config") if isinstance(entry, dict) else entry
               for entry in parsed.get("mixins", [])]
    if "health-projection-modern" in overlays and "cubeon-client.health.mixins.json" not in configs:
        return "world health projection hook is not registered"
    if ("health-world-label-1.21.11" in overlays
            and (health_hooks is None
                 or "EnemyHealthWorldLabelMixin" not in health_hooks.get("client", []))):
        return "1.21.11 world health label hook is not registered"
    if native_health_hooks is not None and ("cubeon-client-hud.mixins.json" not in configs
            or "EnemyHealthGameRendererAccessor" not in native_health_hooks.get("client", [])):
        return "native health projection hook is not registered"
    if "cubeon-client.mixins.json" not in configs or any(
            hook not in client_hooks.get("client", [])
            for hook in ("CosmeticLayersAccessor", "CosmeticElytraMixin", "SkinTitleMenuMixin", "OwnNameTagMixin",
                         "GuiScaleDefaultMixin", "StartupLoadingMixin", "FullBrightLightmapMixin",
                         "FullBrightOptionMixin")):
        return "cosmetic elytra hooks are not registered"
    if "cubeon-client.freelook.mixins.json" not in configs:
        return "freelook mixin config is not registered"
    if "cubeon-client.camera-blur.mixins.json" not in configs:
        return "camera blur mixin config is not registered"
    camera_hooks = ["CameraBlurMixin", "CameraBlurReloadMixin"]
    camera_overlay = next((str(o) for o in (bracket or {}).get("overlays", [])
                           if str(o).startswith("camera-blur-")), None)
    if camera_overlay in ("camera-blur-legacy", "camera-blur-post"):
        camera_hooks.append("CameraBlurPasses")
    if (not isinstance(camera_blur, dict)
            or camera_blur.get("required") is not False
            or camera_blur.get("package") != "com.cubeon.client.hud.blur.mixin"
            or camera_blur.get("client") != camera_hooks
            or not isinstance(camera_blur.get("injectors"), dict)
            or camera_blur["injectors"].get("defaultRequire") != 0):
        return "camera blur must register the correct optional hooks"
    expected = ["FreelookCameraMixin", "FreelookScrollMixin"]
    if bracket and bracket.get("mappings") == "none":
        expected.append("FreelookLookMixin")
    if (not isinstance(freelook, dict)
            or freelook.get("package") != "com.cubeon.client.mixin"
            or freelook.get("client") != expected):
        return "freelook mixin config has incorrect hooks"
    if not isinstance(labels, dict) or not labels.get("key.cubeon-client.freelook"):
        return "freelook control label is missing"
    if not labels.get("cubeonclient.hud.wing_depth"):
        return "3D wing setting label is missing"
    if not labels.get("cubeonclient.hud.full_bright"):
        return "Full Bright setting label is missing"
    if not labels.get("key.cubeon-client.wing_flare"):
        return "dragon wing control label is missing"
    with zipfile.ZipFile(jar_path) as jar:
        if require_catalog_resources:
            for entry in ("assets/cubeon-client/lang/en_us.json",
                          "assets/cubeon-client/textures/ui/icons.png"):
                source = Path(MOD_DIR, "src/main/resources", entry)
                if jar.read(entry) != source.read_bytes():
                    return "emote catalogue resource is stale: " + entry
        if b"wingDepth" not in jar.read("com/cubeon/client/hud/CubeonHudConfig.class"):
            return "3D wing setting is missing"
        if b"fullBright" not in jar.read("com/cubeon/client/hud/CubeonHudConfig.class"):
            return "Full Bright setting is missing"
        if b"wing_flare" not in jar.read("com/cubeon/client/hud/CubeonHudKeybinds.class"):
            return "dragon wing key binding is missing"
        catalog_entry = "assets/cubeon-client/cosmetics/catalog.json"
        if jar.read(catalog_entry) != Path(os.path.join(ROOT, "assets/cosmetics/catalog.json")).read_bytes():
            return "cosmetics catalogue is stale"
        for name in VERIFIED_COSMETIC_TEXTURES:
            entry = "assets/cubeon-client/textures/cosmetics/" + name
            if entry not in jar.namelist() or jar.read(entry) != Path(os.path.join(ROOT, "assets/cosmetics", name)).read_bytes():
                return "cosmetic texture is missing or stale: " + name
        if b"cameraMotionBlur" not in jar.read("com/cubeon/client/hud/CubeonHudConfig.class"):
            return "camera blur setting is missing"
        if b"cameraBlurIntensity" not in jar.read("com/cubeon/client/hud/CubeonHudConfig.class"):
            return "camera blur intensity setting is missing"
        for entry in ("assets/cubeon-client/icon.png", "assets/cubeon-client/font/cubeon_client.json",
                      "assets/cubeon-client/textures/font/cubeon_client.png",
                      "assets/cubeon-client/textures/gui/startup-logo.png"):
            source = LOGO_ASSETS.get(entry, Path(MOD_DIR, "src/main/resources", entry))
            if jar.read(entry) != source.read_bytes():
                return "Cubeon logo resource is stale: " + entry
        if STARTUP_LOGO_PIXELS in jar.namelist():
            if jar.read(STARTUP_LOGO_PIXELS) != startup_logo_pixels():
                return "Packed Cubeon startup logo is stale"
        elif b"startup-logo.argb" in jar.read("com/cubeon/client/ui/StartupUi.class"):
            return "Packed Cubeon startup logo is missing"
        if not labels.get("cubeonclient.hud.camera_blur"):
            return "camera blur setting label is missing"
        if not labels.get("cubeonclient.hud.blur_intensity") or not labels.get("cubeonclient.hud.blur_intensity_hint"):
            return "camera blur intensity label or hint is missing"
        if camera_overlay:
            resource_root = Path(MOD_DIR, "src/main/resources-overlay-" + camera_overlay)
            for source in resource_root.rglob("*"):
                if not source.is_file():
                    continue
                entry = source.relative_to(resource_root).as_posix()
                if entry not in jar.namelist() or jar.read(entry) != source.read_bytes():
                    return "camera blur resource is missing or stale: " + entry
            if "CameraBlurPasses" in camera_hooks and "com/cubeon/client/hud/blur/mixin/CameraBlurPasses.class" not in jar.namelist():
                return "camera blur post-processing accessor is missing"
        if bracket and any(str(o).startswith("zoom-") for o in bracket.get("overlays", [])):
            if b"com/cubeon/client/hud/blur/CameraBlurRenderer" not in jar.read("com/cubeon/client/mixin/ZoomMixin.class"):
                return "camera blur zoom FOV integration is missing"
    return None


def regenerate_cosmetics():
    """Redraw the cosmetic art and both catalogue copies before building.

    The mod jar's catalogue and textures are generated, not hand-maintained
    (tools/gen_cosmetics.py writes the launcher bundle and the mod bundle from
    one source). Building without regenerating would ship a jar whose art
    disagrees with the Skin tab - the exact divergence the shared generator
    exists to prevent.
    """
    script = os.path.join(ROOT, "tools", "gen_cosmetics.py")
    run = subprocess.run([sys.executable, script], cwd=ROOT)
    return run.returncode == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("brackets", nargs="*", help="bracket keys to build; default all")
    parser.add_argument("--list", action="store_true", help="print the matrix and exit")
    parser.add_argument("--no-copy", action="store_true",
                        help="leave the jars in their Gradle output directories")
    parser.add_argument("--client-v2", action="store_true",
                        help="assemble the private v2 launcher bundle and native compatibility builds")
    parser.add_argument("--offline", action="store_true", help="use cached Gradle dependencies")
    args = parser.parse_args(argv)

    matrix = load_matrix()
    v2 = matrix["client_v2"] if args.client_v2 else None
    default_version = v2["version"] if v2 else matrix.get("mod_version", "1.0.0")
    full_ports = v2.get("full_ports", {}) if v2 else {}
    wanted = args.brackets or [b["key"] for b in matrix["brackets"]]
    known = {b["key"]: b for b in matrix["brackets"]}

    if args.list:
        for bracket in matrix["brackets"]:
            print(f"{bracket['key']:<8} minecraft={bracket['compile_against']:<8} "
                  f"jdk={bracket['jdk']:<3} mappings={bracket['mappings']:<5} "
                  f"fabric-api={bracket['fabric_api']:<18} "
                  f"overlays={'+'.join(bracket['overlays']):<22} {bracket['depends']}")
        return 0

    unknown = [key for key in wanted if key not in known]
    if unknown:
        print("unknown bracket(s): " + ", ".join(unknown))
        print("known: " + ", ".join(known))
        return 2

    if not v2:
        for entry, source in LOGO_ASSETS.items():
            shutil.copyfile(source, Path(MOD_DIR, "src/main/resources", entry))
        Path(MOD_DIR, "src/main/resources", STARTUP_LOGO_PIXELS).write_bytes(startup_logo_pixels())

        if not regenerate_cosmetics():
            print("could not regenerate the cosmetics bundle; refusing to build "
                  "a jar whose art disagrees with the launcher preview")
            return 1

    gradle = gradle_command()
    jvm_feature, jvm_home = find_gradle_jvm()
    if jvm_home:
        print(f"Gradle JVM: {jvm_home} (java {jvm_feature})")
    else:
        print(f"WARNING: no JDK {GRADLE_JVM_MIN}+ found for Gradle; builds will fail. "
              f"Install one in ~/jdks or set JAVA_HOME.")

    built, failed = [], []
    for key in wanted:
        bracket = known[key]
        version = full_ports.get(key, default_version)
        jar = matrix["jar_name"].replace("{version}", version).replace("{key}", key)
        print(f"\n=== {key} -> {jar} (gradle+loom, {'+'.join(bracket['overlays'])}) ===")

        full_v2 = v2 and (key == v2["full_bracket"] or key in full_ports)
        if full_v2:
            path, error = build_full_v2(bracket, version, jar, jvm_home, offline=args.offline)
        else:
            path, error = build_with_gradle(
                bracket, jar, gradle, jvm_home, v2_compat=bool(v2), offline=args.offline)
        if error:
            print("      " + error)
            failed.append(key)
            continue

        error = None if full_v2 else verify(path, bracket, require_catalog_resources=True)
        if error:
            print("      " + error)
            failed.append(key)
            continue
        print(f"      built: {path}")

        if args.no_copy:
            built.append(path)
            continue
        try:
            if v2:
                built.append(stage_v2(path, jar, bracket, version, full_v2=full_v2))
                continue
            os.makedirs(CACHE, exist_ok=True)
            shutil.copyfile(path, os.path.join(CACHE, jar))
            os.makedirs(ASSETS_JARS, exist_ok=True)
            shutil.copyfile(path, os.path.join(ASSETS_JARS, jar))
            built.append(os.path.join(CACHE, jar))
            built.append(os.path.join(ASSETS_JARS, jar))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            print(f"      built but could not copy: {exc}")
            failed.append(key)

    print()
    for path in built:
        print("ok    " + path)
    for key in failed:
        print("FAIL  " + key)
    if failed:
        print("\nA bracket with no jar means no Cubeon button and no HUD on those "
              "Minecraft versions. The launcher installs nothing rather than the "
              "wrong jar.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
