"""
Cubeon - a Minecraft launcher UI built with Flet.
Dark control-room aesthetic, offline/cracked auth, version install+launch,
skin preview, RAM/Java settings, and mods folder management.

This is the main entry point for the launcher. It sets up the window,
loads configuration, builds the entire UI (Play, Skin, Mods, Settings tabs),
handles user interactions, and orchestrates game launching and mod management.

The code uses Flet for UI and relies on launcher_core.py for backend logic
(version installation, mod downloads, Java launching, etc.).
"""

# Standard library imports
import logging

import os          # For file path/mtime handling (used for avatar cache-busting)
import asyncio     # For the filtered client-spawn wrapper (subprocess streams)
import subprocess  # Detached launcher fallback when execv cannot replace us
import re          # For regular expressions (used to clean mod slugs and parse version strings)
import sys         # For runtime platform detection and PyInstaller bundle paths
if __name__ == '__main__' and '--cubeon-runtime-check' in sys.argv:
    from runtime_probe import check
    raise SystemExit(check())
if __name__ == '__main__':
    from source_runtime import ensure_source_runtime
    ensure_source_runtime(__file__)
    from cubeon.desktop_runtime import configure as _configure_desktop_runtime
    _configure_desktop_runtime()
if __name__ == '__main__' and '--cubeon-installer' in sys.argv:
    from cubeon.installer_ui import run_installer
    run_installer()
    raise SystemExit(0)
# Opt-in startup timing (CUBEON_STARTUP_PROFILE=1). Imported this early so the
# first mark also covers most of main.py's own import cost.
from cubeon.startup_profile import mark as _startup_mark

import threading   # For running long tasks (e.g., network calls, game launch) without freezing the UI
import time        # For the scheduled-backup timer loop
import signal      # For ending the leftover flet client process on session end
import tempfile    # For locating the flet client pid file (GPU-crash watcher)
import traceback   # For printing full tracebacks of swallowed launch errors to the console
import flet as ft  # Flet UI framework - provides widgets and app scaffolding

# Local module imports - our own helper functions for Minecraft-related logic
import launcher_core as core

# End-of-session cleanup slot. Native close events can be missed on Flet
# 0.86, so quit-time cleanup (Discord presence clear, friends stop,
# launcher state save) is executed by the
# __main__ block right after ft.run returns - the one reliable "session
# ended" moment. main() registers its callable in the dict; the retry
# loop reads and clears it per attempt. Lives at module scope so main()
# can register it from any entry point (script OR test harness import).
_session_end = {"handler": None, "save": None}
_session_end_save_lock = threading.Lock()


def _flush_session_state() -> None:
    """Persist launcher state before any watchdogged shutdown cleanup."""
    with _session_end_save_lock:
        save = _session_end.get("save")
        _session_end["save"] = None
    if save is None:
        return
    try:
        save()
    except Exception:
        logging.getLogger(__name__).warning(
            "could not save launcher state during shutdown", exc_info=True)
_client_closing = threading.Event()
# A committed updater helper owns installation/relaunch after this process
# exits. It must outrank GPU recovery's interpreter replacements.
_update_exit = threading.Event()

# Process-scoped Discord presence. See main() where it's created - the
# window can be closed and relaunched (Settings > Restart, GPU-crash
# recovery) within one process, and each new session must reuse THIS
# instance rather than stack a new retry-loop thread and IPC socket per
# session.
_rpc = None


def _dispatch_controller(kind: str, arg) -> None:
    """ControllerWatcher callback router (module-level so the ONE
    process-scoped watcher can serve any number of window sessions).

    The watcher runs all through the process life; the page it should
    toast on belongs to the CURRENT session. main() refreshes the
    "controller_page" slot each session; when no session is live
    (between sessions, during a relaunch) there is no window and events
    are dropped - correct: there's nothing to navigate with the window gone.
    """
    page = _session_runtime.get("controller_page")
    if page is None:
        return
    try:
        if kind == "event":
            _h = _session_runtime.get("controller_handlers")
            if _h and "event" in _h:
                _h["event"](arg)
        elif kind == "connect":
            _h = _session_runtime.get("controller_handlers")
            if _h and "connect" in _h:
                _h["connect"](arg)
        elif kind == "disconnect":
            _h = _session_runtime.get("controller_handlers")
            if _h and "disconnect" in _h:
                _h["disconnect"](arg)
    except Exception:
        pass

# Process-scoped state shared between main() (which builds the UI) and the
# __main__ session loop, plus the module-level dispatcher above. Anything here
# must survive a process replacement: the friends service/client (one
# connection per process, not per window session) and the gamepad watcher.
_session_runtime = {"friends_service": None, "friends_client": None,
                    "controller_page": None, "controller_handlers": None,
                    "controller_watcher": None}
# A user-requested relaunch ("Restart to apply" in Settings > Seasonal, and any
# future "apply and restart" flow). The execv must happen in the __main__ loop
# once ft.run has returned - doing it from inside main() would orphan the flet
# client as a ghost window, because `_kill_flet_client()` never gets to run.
_relaunch = {"request": None}

# Post-session SIGINT/SIGTERM presses, counted so the FIRST one can be graceful
# (finish the bounded teardown, then exit through the normal hard-exit) and the
# SECOND one is an immediate hard exit. See _reclaim_session_signals().
_session_signal_hits = {"n": 0}


def _reclaim_session_signals() -> None:
    """Take SIGINT/SIGTERM back from flet the moment the session has ended.

    flet installs its own exit_gracefully handler for both signals while the
    app runs and NEVER removes it - it only resets SIG_DFL from inside itself,
    and only when its own loop is still alive. Once ft.run has returned, that
    handler pokes an asyncio loop that is already closed
    (loop.call_soon_threadsafe -> RuntimeError('Event loop is closed')), and
    the exception is raised *from inside the signal handler*, on the main
    thread, at whatever frame happened to be running. Observed live
    2026-09-24: ^C right after the session ended landed in
    _ct.join(timeout=3.0) and escaped _session_loop() as a cubeon.fatal
    CRITICAL - the whole teardown (classification, geometry save) can be hit
    this way.

    From here on a signal is a plain quit request: the first press is counted
    and swallowed, so the bounded teardown finishes and the loop exits through
    its normal hard-exit; a second press - an impatient user - ends the
    process immediately, mirroring flet's own first-graceful/then-hard
    design. Called right after every ft.run return, so a retry session gets a
    fresh handler too.
    """
    _session_signal_hits["n"] = 0

    def _on_session_signal(signum, frame):
        _session_signal_hits["n"] += 1
        if _session_signal_hits["n"] >= 2:
            os._exit(0)  # second ^C: out NOW, teardown aborted

    for _name in ("SIGINT", "SIGTERM"):
        _sig = getattr(signal, _name, None)
        if _sig is None:
            continue  # platform without it (Windows has both, but be safe)
        try:
            signal.signal(_sig, _on_session_signal)
        except (ValueError, OSError):
            pass  # not the main thread, or the signal is unsupported here


def _relaunch_fresh_process() -> bool:
    """Replace this launcher with a fresh process, with a safe fallback.

    Flet is effectively once-per-process, so Settings > Restart and GPU-crash
    recovery must start a new interpreter.  On POSIX ``execv`` is preferred
    because it replaces this process outright (no second launcher, no race);
    on Windows - and whenever execv fails - the same command is started
    detached and the caller leaves through the normal hard-exit path.
    """
    if getattr(sys, "frozen", False):
        argv = [sys.executable] + sys.argv[1:]
    else:
        argv = [sys.executable, os.path.abspath(__file__)] + sys.argv[1:]

    env = os.environ.copy()
    # Tells the replacement image this is a deliberate relaunch, not a cold
    # start: it must not greet the user with an "orphaned session" prompt
    # about a game that is perfectly well looked after (see the watchdog
    # block in main()).
    env["CUBEON_RELAUNCH"] = "1"
    # PyInstaller >= 6.9 assumes a process spawned through sys.executable is a
    # WORKER that re-uses its parent's already-unpacked files. A restart is the
    # opposite: an INDEPENDENT instance that must outlive this process (which
    # deletes its extraction dir on exit in a onefile build). Without this flag
    # the replacement never comes up - the packaged Windows build's "restart
    # closes but never reopens". It is the documented way to implement
    # application restart; see PyInstaller's "Common Issues and Pitfalls" ->
    # "Implementing application restart".
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    # POSIX: execv replaces this image in place. On Windows execv just goes
    # through CreateProcess with no advantage over a detached spawn, and the
    # frozen bootloader prefers the spawn path, so go straight there.
    if os.name != "nt":
        try:
            os.execve(sys.executable, argv, env)
        except OSError:
            pass  # a deleted/replaced executable (or a transient error): fall back

    # The parent must not keep running after handing off: it may still own
    # native Flet/GLib state and would race the replacement process.
    from cubeon.winproc import hidden
    try:
        subprocess.Popen(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
            **hidden(),
        )
        return True
    except Exception:
        # Both execv and the detached spawn failed: the caller is out of
        # in-process options (ft.run is once-per-process) and will exit, but
        # it does so knowing the relaunch did NOT happen.
        return False
from launcher_core import run_file_picker  # Version-safe FilePicker.pick_files() wrapper
from cubeon import thread_safe_ui  # Makes page.update() safe from background threads
from cubeon import i18n  # Launcher language + reading direction (cubeon/lang/*)
from cubeon import motion  # The animation layer (hover/press/cascade/shimmer/ambience)
from cubeon import config as launcher_config
from cubeon.config import launcher_layout as get_launcher_layout
from cubeon import milestones as cubeon_milestones
from cubeon import library_stats as cubeon_library_stats
from cubeon import eta as cubeon_eta  # Measured "time left" for downloads
from cubeon import status_text as cubeon_status  # strips "<... at 0x...>" from labels
from cubeon import version_art  # Bundled promotional covers for the Play tab
from cubeon import dialogs as cubeon_dialogs  # Cross-Flet open/close/snackbar plumbing
from ui import toast as cubeon_toast  # Top-right slide-in notifications (replaces bottom snackbars)
from ui.play_home import PlayHome
from ui.chrome import (
    BAR_HEIGHT, SIDEBAR_WIDTH, ChromeBackdrop, LauncherLayout, NavSlider,
    TabEntryQueue, TabLayer, TabPane, TabReveal,
)
from ui.content_states import loading_rows
from ui.image_memory import cover_cache_width
from ui.activity_widgets import build_badges
from cubeon.features import friends_enabled  # Development vs. public (no-Friends) builds
from ui.versions import (  # Play tab version management: picker + side panel
    VersionBanner, VersionPicker, ClientSupportBadge,
)
from ui.window_chrome import (  # Windows-only custom frame widgets (policy: cubeon/winchrome.py)
    build_window_controls, set_maximized_glyph,
    build_resize_edges, set_resize_edges_visible,
)
from cubeon import winchrome  # Whether the frameless custom frame is used at all
from cubeon import rust_engine
from cubeon import instances as instance_info  # instance descriptors: loader / mods / size / last-played
from cubeon.mod_dependencies import ModCompatibilityError
from cubeon import shortcuts as cubeon_shortcuts  # keyboard shortcut table (F11 fullscreen, Ctrl+1..9, ...)
from cubeon.discord_rpc import DiscordPresence  # Optional Discord Rich Presence (no-op unless configured)
from cubeon.controller import ControllerWatcher  # Gamepad detection + menu driving (no-op without a pad)

# ---------------------------------------------------------------------------
# Design tokens - colors and fonts used throughout the UI.
#
# These now live in cubeon/theme.py rather than being defined here, because
# every tab module needs them and main.py can't be imported by them (it imports
# them, so that would be circular). They're re-exported into this module's
# namespace so the ~700 references below, and the `THEME`-passing call sites,
# keep working untouched.
# ---------------------------------------------------------------------------
from cubeon.theme import (  # noqa: E402  (kept with the other token setup)
    BG, BG_GLASS, SURFACE, SURFACE_HI, SURFACE_MAX, BORDER, BORDER_HI,
    ACCENT, ACCENT_DIM, ON_ACCENT,
    TEXT, TEXT_DIM, TEXT_FAINT, DANGER, ON_DANGER, INFO, WARNING,
    FONT_DISPLAY, FONT_BODY, FONT_MONO,
    FONT_URLS, THEME, RADIUS, RADIUS_LG,
    SPACE_XL, SPACE_XXL,
    CARD_FILL, CARD_BORDER, ROW_HOVER, ACCENT_TINT, ACCENT_TINT_HI, ACCENT_DEEP,
    card as glass_card,
)
from cubeon import theme  # for theme.pixel_divider / theme.section_label
from cubeon import maintenance as maintenance_mod  # disk hygiene (see cubeon/maintenance.py)


def resolve_assets_dir() -> str:
    """Reliably find the 'assets' directory across all execution modes:
    - Running from source script (`python main.py`)
    - Running frozen by PyInstaller (`_internal/assets`, `sys._MEIPASS`, etc.)
    - Running inside Linux AppImage ($APPDIR)
    - Running inside Windows standalone exe/folder
    """
    candidates = []

    # 1. PyInstaller MEIPASS temporary extract dir (onefile mode)
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "assets"))

    # 2. PyInstaller executable directory (onedir mode)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "assets"))
        candidates.append(os.path.join(exe_dir, "_internal", "assets"))

    # 3. Linux AppImage environment
    appdir = os.environ.get("APPDIR")
    if appdir:
        candidates.append(os.path.join(appdir, "usr", "bin", "assets"))
        candidates.append(os.path.join(appdir, "usr", "bin", "_internal", "assets"))
        candidates.append(os.path.join(appdir, "assets"))

    # 4. Source script location (__file__)
    try:
        this_dir = os.path.dirname(os.path.abspath(__file__))
        candidates.append(os.path.join(this_dir, "assets"))
        candidates.append(os.path.join(this_dir, "_internal", "assets"))
        candidates.append(os.path.join(this_dir, "..", "assets"))
    except Exception:
        pass

    # 5. Current working directory
    candidates.append(os.path.join(os.getcwd(), "assets"))

    for path in candidates:
        if os.path.isdir(path):
            return os.path.abspath(path)

    # Fallback
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def _explain_exit(code: int, lines=None) -> str:
    """Turns a game exit code + its last output into something actionable.

    The audience here is a kid whose game just closed, so this looks for the
    handful of causes that actually account for most failed cracked launches and
    names the fix. Anything unrecognised falls back to the real error line,
    which is still far better than the previous behaviour of showing nothing.
    """
    # HotSpot returns 128 + SIGTERM; direct subprocess signal deaths use -15.
    # The last background error cannot tell us who sent the termination signal.
    if code in (-15, 143):
        return (f"Game stopped (exit {code}): Minecraft received a termination "
                "signal. Press Play to start it again.")

    text = "\n".join(lines or [])
    low = text.lower()

    if "java.lang.outofmemoryerror" in low or "could not reserve enough space" in low:
        return "Crashed: out of memory. Lower RAM in Settings, or close other apps."
    if "unsupported class file major version" in low or "unsupportedclassversionerror" in low:
        return "Crashed: wrong Java version for this Minecraft version. Set Java in Settings."
    if "incompatible mod set" in low or "mod resolution encountered an incompatible" in low:
        return "Crashed: mods don't match this version. Disable mods on the Mods tab."
    if "org.lwjgl" in low and ("glfw" in low or "no opengl" in low or "failed to create window" in low):
        return "Crashed: graphics driver couldn't start the game window. Update your GPU drivers."
    # A Java problem may only be claimed from a Java-SPECIFIC line. This used to
    # read `"cannot run program" in low or "no such file or directory" in low
    # and "java" in low` - `and` binds tighter, so ANY "Cannot run program" line
    # in the game's output became "Java not found". And because the launch
    # command (with the JVM path) is itself part of that output, "java" in low
    # is true on EVERY launch, so any stray "No such file or directory" - a mod
    # config, a shader include, a missing native - was reported as missing Java.
    # That is the 2026-10-18 report verbatim: "minecraft crashes with this error
    # even if java fine bcz it ran minecraft in first place".
    #
    # So: one LINE must name java as the thing that failed. Matching on the line
    # (not the whole log) is what keeps the JVM path in the launch command from
    # counting as evidence.
    def _java_failure(lines):
        for line in lines or []:
            low_line = line.lower()
            if re.search(r'cannot run program\s+"?javaw?"?', low_line):
                return line
            if "could not create the java virtual machine" in low_line:
                return line
            if "unrecognized option" in low_line and "java" in low_line:
                return line
            # The line must name the java EXECUTABLE, not merely start with a
            # java.* class name. `java.lang.UnsatisfiedLinkError: libflite.so:
            # ... No such file or directory` is Minecraft's narrator failing to
            # find an optional native library - it happens on almost every
            # Linux box and is harmless - but it matched the old
            # `"no such file" and "java"` test and turned every quit into
            # "Java couldn't be started" (2026-10-24 report). The same went for
            # any `java.io.FileNotFoundException: ... (No such file or
            # directory)`. `(?<![\w.])`/`(?![\w.])` reject `java.lang` and
            # `java.io`, while still accepting "/opt/jdk/bin/java" and
            # `java: no such file or directory`.
            if "no such file or directory" in low_line and re.search(
                    r"(?<![\w.])(?:java|javaw)(?:\.exe)?(?![\w.])", low_line):
                return line
        return None

    java_line = _java_failure(lines)
    if java_line is not None:
        # The JVM names the offending option on its own line, then exits with
        # "Could not create the Java Virtual Machine" - so the option evidence
        # and the failure evidence are two different lines.
        rejected = next((ln.split(":", 1)[-1].strip() for ln in lines
                         if "unrecognized option" in ln.lower()), None)
        if rejected:
            return (f"Crashed: Java rejected launch option {rejected[:80]}. "
                    "The instance may need a newer Java runtime. Check Java in Settings.")
        return ("Crashed: Java couldn't be started. Install Java, or set its "
                "path in Settings.")
    # A missing loader entrypoint means the classpath was wrong, so Fabric
    # could not start - the version's files are incomplete or broken. Do NOT
    # claim Cubeon fixed it: the client.json repair (_sanitize_client_json /
    # _restore_emptied_arguments in cubeon/launch.py) already runs BEFORE every
    # spawn, so if the game still died this way the repair was attempted and
    # did not help. The old "Cubeon repaired it. Press Play again." promised a
    # fix that had never worked, and left users relaunching a broken version
    # forever instead of reinstalling it (the reported "it says it fixed it but
    # it isn't actually fixed" confusion).
    missing_classes = [match.group(1) for line in lines or []
                       if (match := re.search(
                           r"(?:classnotfoundexception:\s*|could not find or load main class\s+)"
                           r"([\w.$/]+)", line.lower()))]
    if any(name.replace("/", ".") in (
            "net.fabricmc.loader.impl.launch.knot.knotclient",
            "net.fabricmc.loader.impl.launch.knot.knotserver") for name in missing_classes):
        return ("Crashed: Fabric couldn't start - this version's files look "
                "incomplete. If pressing Play again still crashes, reinstall "
                "this version from the Play tab.")
    if "mixin transformation" in low or "illegalclassloaderror" in low or "mixin apply" in low:
        return ("Crashed: a mod failed during startup. Use Analyze log in the "
                "crash report to identify the failing mod.")
    if any(name.replace("/", ".").startswith("net.minecraft.") for name in missing_classes):
        return ("Crashed: the game files for this version look incomplete. "
                "Reinstall it, or pick another version.")

    # Nothing recognised - surface the last line that looks like an actual
    # error, rather than the harmless final log line.
    for line in reversed(lines or []):
        low_line = line.lower()
        # Offline sessions use token "0". Realms rejects it on a background
        # worker even while worlds run normally; keep that output in the log,
        # but do not present it as the reason Minecraft exited.
        if any(marker in low_line for marker in (
                "failed to parse into signedjwt: 0",
                "realms authentication error",
                "could not authorize you against realms server",
                "failed to fetch realms feature flags",
                "couldn't connect to realms")):
            continue
        if any(marker in low_line for marker in
               ("exception", "error", "caused by", "fatal")):
            return f"Crashed (exit {code}): {line.strip()[:140]}"
    # Still nothing. Do NOT fall back to blaming Java: the game ran far enough
    # to produce output, and the two Java cases that CAN be proven (wrong
    # version, JVM wouldn't start) are named above from their own evidence.
    # Guessing "check that Java matches" sent people off fixing a Java install
    # that was already working - the game it just launched proves it. Say only
    # what is true, and name the one action worth trying next.
    return (f"Crashed (exit {code}) - the game closed without naming a cause. "
            f"Press Play again; if it keeps happening, use Analyze log in the "
            f"crash report.")


def _classify_session_end(ui_painted: bool, client_exit):
    """Why a flet session ended, using the client process's exit status.

    flet 0.86's ``ft.run()`` reaps the desktop client itself (``await
    fvp.wait()``) and only returns once the client is already gone, so a live
    child process can never be observed here - the old "is a flet child alive?"
    test was always false and made every normal close look like a crash.

    ``client_exit`` is the returncode captured by ``_capture_flet_client_exit``:
    ``0`` (or any non-negative) is a normal exit, a negative value is a
    signal death (``-11`` SIGSEGV, ``-6`` SIGABRT, ...), and ``None`` means it
    could not be observed. Returns one of:
      * ``"pre_paint_crash"``  - died before the window showed
      * ``"mid_session_crash"``- died to a signal after the window showed
      * ``"clean_close"``      - a normal close (default when unsure)

    A client that exited 0 is ALWAYS a clean close, even when the paint
    marker is missing: the marker write is best-effort (OSError-swallowed),
    and treating "marker lost + exit 0" as a pre-paint crash is exactly the
    bug that made Cubeon close and immediately reopen itself with software
    OpenGL after a perfectly normal session.
    """
    if client_exit is not None and client_exit < 0:
        return "mid_session_crash" if ui_painted else "pre_paint_crash"
    if client_exit == 0:
        return "clean_close"
    return "pre_paint_crash" if not ui_painted else "clean_close"


# A window close/hide/disconnect event is the user asking the window to go
# away. If the flet client then dies to a SIGNAL within this many seconds, that
# is teardown noise from a flaky GPU driver - NOT a crash worth auto-reopening
# for. Without this the mid-session recovery re-execs the launcher and the
# window pops straight back up after the user closed it (the reported "why did
# it launch again when I close, it's annoying"). A genuine mid-session crash
# has NO preceding window event, so it is completely unaffected.
_CLOSE_GRACE = 10.0


def _apply_dismissed_close(kind: str, dismissed_at, now: float) -> str:
    """Downgrade a crash to a clean close once the user dismissed the window.

    ``dismissed_at`` is the monotonic time of the last window close/hide/
    disconnect event (see ``_arm_window_gone_exit``), or None if none arrived.
    """
    if (kind != "clean_close" and dismissed_at is not None
            and (now - dismissed_at) <= _CLOSE_GRACE):
        return "clean_close"
    return kind


def _live_flet_clients(assets_dir: "str | None" = None) -> "list[int]":
    """PIDs of the flet desktop client(s) this launcher owns that are ALIVE.

    Zombies are skipped: a dead-and-unreaped client is not a reason to keep
    the process around (that is the "background after close" case). Matched
    two-factor (our child, or our assets dir in the command line) so a second
    live Cubeon is never touched; the "flet" name filter excludes Minecraft
    (java). Never raises.
    """
    try:
        import psutil
    except Exception:
        return []
    me = os.getpid()
    out = []
    for proc in psutil.process_iter(["pid", "name", "ppid", "cmdline",
                                     "status"]):
        try:
            info = proc.info
            if "flet" not in (info.get("name") or "").lower():
                continue
            if info.get("status") == getattr(psutil, "STATUS_ZOMBIE", "zombie"):
                continue  # already gone, only the exit status is pending
            cmdline = " ".join(info.get("cmdline") or [])
            if info.get("ppid") == me or (assets_dir and assets_dir in cmdline):
                out.append(int(info.get("pid") or 0))
        except Exception:
            continue
    return [p for p in out if p > 0]


def _terminate_flet_clients(assets_dir: "str | None" = None) -> int:
    """Ends the flet desktop client process(es) this launcher started.

    Used whenever a windowless leftover must not survive: there is no /proc
    on Windows/macOS, and the desktop client can outlive the window, which is
    exactly the reported "Cubeon is still running in the background after I
    close it". Best-effort; returns how many were ended.
    """
    try:
        import psutil
    except Exception:
        return 0
    ended = 0
    for pid in _live_flet_clients(assets_dir):
        try:
            psutil.Process(pid).kill()
            ended += 1
        except Exception:
            pass
    return ended


# ---------------------------------------------------------------------------
# "The window is gone, but the process is still here" watchdog.
#
# The window-close path runs ON flet's event loop, so it must never do work
# that can block: the observed failure (2026-10-06) was a Discord RPC
# self-deadlock inside _rpc.close() freezing the loop, after which ft.run()
# could not return and the launcher sat there with no window - the reported
# Linux AND Windows background bug. So close-time code only SAVES and ARMS;
# this timer is what actually leaves the process if ft.run() never comes back.
#
# It is deliberately conservative: it gives up whenever ft.run() already
# returned (the session loop owns the exit, including a pending relaunch) or
# whenever a flet client is still alive (a minimize, not a close).
# ---------------------------------------------------------------------------
_window_gone = {"timer": None, "ft_returned": False, "dismissed_at": None}


def _arm_window_gone_exit(reason: str, delay: float = 3.0) -> None:
    """Arms the last-resort exit for a window that vanished. Idempotent."""
    # Remember WHEN the window was dismissed: _session_loop uses this to tell
    # a flaky-driver death during teardown (the user is closing - never
    # reopen) from a genuine mid-session crash (recover). Recorded even when a
    # timer is already armed, because a repeated hide is still the user
    # asking the window to go away.
    _window_gone["dismissed_at"] = time.monotonic()
    if _window_gone["ft_returned"]:
        return  # ft.run() returned: _session_loop is already handling the end
    timer = _window_gone.get("timer")
    if timer is not None and timer.is_alive():
        return  # already armed by an earlier close/hide event
    t = threading.Timer(delay, _window_gone_finish, args=(reason,))
    t.daemon = True
    _window_gone["timer"] = t
    t.start()


def _window_gone_finish(reason: str) -> None:
    """Timer body: leave the process when nothing else is going to."""
    _window_gone["timer"] = None
    if _window_gone["ft_returned"]:
        return  # the session loop took over while we were waiting
    # A pending "Restart to apply" (Settings > Seasonal) outranks everything
    # else, including the live-client guard below. The Restart button closes
    # the window through the native close request, which on Linux/KDE can
    # arrive as a HIDE with the flet client still alive: the guard would then
    # treat a deliberate restart as a minimize and return, stranding the user
    # with a hidden window and a process that never re-execs ("restart closes
    # but never reopens"). When a relaunch is armed that cannot happen - the
    # restart IS the reason the window is going away.
    _rl = _relaunch.get("request")
    _relaunching = _rl is not None and _rl.is_set() and not _update_exit.is_set()
    if not _relaunching and not _update_exit.is_set():
        try:
            if _live_flet_clients(resolve_assets_dir()):
                return  # client still up: a minimize or a reconnect, not a close
        except Exception:
            pass
    print(f"cubeon: window gone ({reason}) and ft.run() never returned - "
          "exiting so nothing is left running in the background")
    _flush_session_state()
    # Bounded: whatever cleanup is still pending gets a daemon thread and 2s,
    # so a wedged teardown can never become the new hang.
    _cleanup = _session_end.get("handler")
    if _cleanup is not None:
        _session_end["handler"] = None
        try:
            _ct = threading.Thread(target=_cleanup, daemon=True,
                                   name="cubeon-gone-cleanup")
            _ct.start()
            _ct.join(2.0)
        except Exception:
            pass
    # "Restart to apply" (Settings > Appearance) outranks a plain close here,
    # exactly as it does in _session_loop: the user asked for a re-exec, and
    # leaving the process instead would make the Restart button look broken.
    _relaunched = False
    if _relaunching:
        print("cubeon: restart requested - relaunching to apply "
              "settings")
        try:
            _relaunched = _relaunch_fresh_process()
        except Exception as ex:
            print(f"cubeon: relaunch via re-exec failed ({ex})")
    if not _relaunched:
        # Only sweep clients when no replacement is coming: the detached spawn
        # may already be bringing up ITS client, and killing every process that
        # matches our assets dir would take that one down too ("restart closes
        # but never reopens", again).
        try:
            _terminate_flet_clients(resolve_assets_dir())
        except Exception:
            pass
    os._exit(0)


def _capture_flet_client_exit(slot: dict) -> None:
    """Installs a one-time wrapper that records the flet client's exit status.

    Only flet's own ``await fvp.wait()`` sees that status before the child is
    reaped, so we wrap the process object the moment ``ft.run`` obtains it and
    stash its wait result into ``slot["code"]``. On macOS, a successful open
    helper must also wait for the native client's per-session PID before Flet
    cleans up; its helper exit code does not describe the native client.
    The classification then comes
    from ``_classify_session_end``. Best-effort: if the API moves, the slot
    stays ``None`` and every end is treated as a clean close (never a
    surprise relaunch).
    """
    try:
        import flet_desktop
    except Exception:
        return
    original = getattr(flet_desktop, "open_flet_view_async", None)
    if original is None or getattr(original, "_cubeon_exit_capture", False):
        return

    class _ClientExitProxy:
        def __init__(self, real, pid_file):
            self._real = real
            self._pid_file = pid_file

        def __getattr__(self, name):
            return getattr(self._real, name)

        async def wait(self):
            try:
                result = await self._real.wait()
                if (getattr(self._real, "_cubeon_macos_helper", False)
                        and self._real.returncode == 0):
                    from cubeon.desktop_runtime import wait_macos_client
                    result = await wait_macos_client(
                        self._pid_file, self._real._cubeon_launched_at)
                capture_output = getattr(self._real, "_cubeon_capture_native_output", None)
                if capture_output is not None:
                    capture_output()
            except BaseException:
                slot["code"] = None
                raise
            slot["code"] = result
            return result

    async def _wrapped(*args, **kwargs):
        proc, pid_file = await original(*args, **kwargs)
        return _ClientExitProxy(proc, pid_file), pid_file

    _wrapped._cubeon_exit_capture = True
    flet_desktop.open_flet_view_async = _wrapped


def fit_geometry_to_area(width, height, left, top, area):
    """Fits a saved window rect inside a usable-desktop rect.

    Pure on purpose, so it can be unit-tested without an X server (see
    tools/test_startup.py). ``area`` is ``(x, y, w, h)`` or None when the
    desktop cannot be probed; with no area the geometry comes back untouched.

    Both axes are clamped to the work area, and a saved position is pulled
    back inside it. A window manager clamps every window to the WORK AREA
    (the screen minus panels/docks), and a client that asked for MORE waits
    forever for an OpenGL frame at the size it requested, then dies before
    the finished UI paints:

        Timed out waiting for OpenGL frame of size 1900x1170 (have 1872x1170)

    That is the "if I size it too much it won't open on the second launch"
    report (2026-10-16): the saved size is only restored on the NEXT start,
    so the window the user dragged large is the one that never appears.
    """
    if not area:
        return width, height, left, top
    ax, ay, aw, ah = (int(v) for v in area)
    w, h = min(int(width), aw), min(int(height), ah)
    if left is not None and top is not None:
        left = max(ax, min(int(left), ax + aw - w))
        top = max(ay, min(int(top), ay + ah - h))
    return w, h, left, top


async def main(page: ft.Page):
    """
    This is the main function that Flet calls when the app starts.
    It receives a `page` object representing the application window.
    We set up the page properties, load configuration, build all UI components,
    and define the app's behavior (callbacks, background threads, etc.).

    It is a COROUTINE (Flet awaits it - see flet/app.py). That matters: the
    window starts hidden and the splash below is only painted once we hand the
    event loop back, so the build MUST happen after an ``await``. A synchronous
    main() blocked the loop for the whole build, so the splash never reached the
    client and the window stayed hidden until everything was done - the "slow
    startup / process running with no window" report.
    """
    # Make page.update() safe to call from the background threads this file
    # starts. Without this, Flet 0.80+ silently loses those updates until some
    # unrelated input wakes its event loop - which is what made the Play button
    # sit on "Preparing" until you switched tabs. See cubeon/thread_safe_ui.py.
    thread_safe_ui.install(page)
    from cubeon.tray import TrayController, supported as tray_supported
    from cubeon.window_close import WindowCloser
    _window_closer = WindowCloser(page, lambda closing:
                                 _client_closing.set() if closing else _client_closing.clear())
    _tray = None
    _auto_updates = None

    # Dev-only live UI inspector (CUBEON_INSPECT=1 or cfg["dev_inspector"]):
    # a DevTools-style dialog for browsing the mounted control tree and
    # editing text/tooltips live. Off by default; public builds never show
    # it. See cubeon/inspector.py. (Gate is set after cfg loads below.)
    from cubeon.inspector import open_inspect
    _inspector_enabled = False

    def _open_inspector():
        try:
            open_inspect(page)
        except Exception:
            traceback.print_exc()
            _show_snack("Inspector failed to open - see cubeon.log")

    # Central logging BEFORE anything else can fail: from here on, every
    # cubeon/ module's log calls land in ~/.cubeon_launcher/cubeon.log and
    # any uncaught exception (any thread) is written there with a traceback.
    from cubeon.logging_setup import setup_logging
    setup_logging()
    _startup_mark("main() entered (flet client already spawned/connected)")
    # --- Basic window configuration ---
    page.title = "Cubeon"
    # The window gets the opaque default here; the saved geometry and glass
    # mode are applied by _apply_real_geometry() the moment the config is
    # loaded - still on a HIDDEN window (see that function's docstring). The
    # splash card paints an opaque layer over the whole window, so a
    # translucent window background can never make the loading screen hard
    # to read.
    page.window.bgcolor = BG
    page.bgcolor = BG
    page.padding = 0
    # The window process must ALREADY be started hidden (see ft.run below,
    # view=FLET_APP_HIDDEN): the client creates its window before Python's
    # first message can arrive, so setting visible=False here would only
    # hide a window that had already flashed on screen once. With a hidden
    # start, the ONLY transition is hidden -> fully-painted reveal at the
    # bottom of main() - no flash, no hide/show double-take.
    # Restore the last window geometry instead of forcing 1180x760 every
    # launch - a user who resized their window shouldn't watch it snap
    # back every start (that resize-jump IS most of the "cheap" feel).
    # Saved by _save_window_geometry below on move/resize/close. Falls back
    # to the design default on first run / corrupt state.
    _geom = core.load_window_geometry()

    def _geom_num(key, lo, hi, default):
        try:
            v = _geom.get(key)
            if v is None:
                return default
            v = float(v)
            return default if (v < lo or v > hi) else v
        except (TypeError, ValueError):
            return default

    # 1060 wide, not the old 1180: at 1180 the Play tab's content had more
    # empty gutter than the layout needs, which read as a window stretched to
    # fill space rather than sized for its content.
    _LEGACY_DEFAULT_W = 1180  # what every pre-existing install has saved
    _gw = _geom_num("width", 980, 7680, 1060)
    if int(_gw) == _LEGACY_DEFAULT_W:
        # A saved width identical to the OLD default means the user never
        # deliberately resized - it's just the default that got persisted on
        # first close, so it should follow the new default. Someone who did
        # pick exactly 1180 loses it once; every other width is respected.
        _gw = 1060
    _gh = _geom_num("height", 640, 4320, 760)
    _gl = _geom_num("left", -3840, 15360, None)
    _gt = _geom_num("top", -2160, 8640, None)
    _saved_maximized = bool(_geom.get("maximized"))
    if sys.platform == "darwin":
        logging.getLogger("cubeon.desktop_runtime").info(
            "macOS saved window: width=%s height=%s left=%s top=%s maximized=%s",
            _gw, _gh, _gl, _gt, _saved_maximized)
    # Off-screen guard: a restored position from a monitor that's gone would
    # strand the window in unreachable space. -3840/-2160 allow one virtual
    # monitor to the left/above, but the position is dropped entirely if
    # invalid; the reveal task re-centers before showing.
    # (0, 0) is the native window's pre-reveal placeholder on some Linux/Flet
    # builds, not a deliberate saved location. Treat the old bad capture as
    # missing so the finished window is centered once and can then persist its
    # real position.
    _needs_center = (_gl is None or _gt is None or (_gl == 0 and _gt == 0))
    _geometry_ready = False

    def _screen_size():
        """Primary monitor size (w, h), or None.

        No screen API on Page in Flet 0.86, so read it from the platform.
        xrandr is the simplest reliable route that needs no new dependency
        (GDK_SCALE-style envs are wrong on multi-monitor): one process spawn,
        once per startup.
        """
        try:
            out = subprocess.run(
                ["xrandr", "--current"], capture_output=True, text=True,
                timeout=3).stdout
            # first connected monitor's "WxH+X+Y"
            m = re.search(r"(\d+)x(\d+)\+\d+\+\d+", out)
            if m:
                return int(m.group(1)), int(m.group(2))
        except Exception:
            pass  # no xrandr / not X11: the WM picks a position - fine
        return None

    def _work_area():
        """Usable desktop rect (x, y, w, h), or None when unknowable.

        This is the screen MINUS the panels/docks - exactly the rectangle a
        window manager clamps its windows to. On Windows it is the same rect
        the shell reports as the work area. See _fit_geometry_to_work_area
        for why a window has to fit inside it.
        """
        if sys.platform == "win32":
            try:
                import ctypes

                class _RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                r = _RECT()
                # SPI_GETWORKAREA = 0x0030
                if ctypes.windll.user32.SystemParametersInfoW(
                        0x0030, 0, ctypes.byref(r), 0):
                    w, h = r.right - r.left, r.bottom - r.top
                    if w > 0 and h > 0:
                        return r.left, r.top, w, h
            except Exception:
                pass
            return None
        try:
            out = subprocess.run(
                ["xprop", "-root", "-notype", "_NET_WORKAREA"],
                capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", out)
            if m:
                x, y, w, h = (int(g) for g in m.groups())
                if w > 0 and h > 0:
                    return x, y, w, h
        except Exception:
            pass  # no xprop / not X11: fall back to the raw screen size
        return None

    def _fit_geometry_to_work_area():
        """Shrinks/relocates a saved geometry the window manager cannot grant.

        A window manager clamps every window to the WORK AREA (screen minus
        panels/docks), and a client that asked for MORE waits forever for an
        OpenGL frame at the size it requested, then dies before the finished
        UI paints:

            Timed out waiting for OpenGL frame of size 1900x1170 (have 1872x1170)

        (KDE reserves 48 px on this 1920-wide screen, so the window came back
        1872 wide and the client waited on a size that could never arrive.)
        That is the "if I size it too much it won't open on the second launch"
        report (2026-10-16): the saved size is only restored on the NEXT start,
        so the very window the user dragged large is the one that never
        appears. Fitting it to the work area keeps the request grantable, and
        the corrected size is what gets saved back on the next write.
        """
        nonlocal _gw, _gh, _gl, _gt
        _gw, _gh, _gl, _gt = fit_geometry_to_area(
            _gw, _gh, _gl, _gt, _work_area())

    def _apply_real_geometry():
        """Applies the user's saved window size/position to the HIDDEN window.

        Called before the splash is revealed; the finished UI only needs a
        fallback if setup was interrupted. It must never be the first thing
        a VISIBLE window hears: resizing a visible flet window makes the
        desktop client wait for an OpenGL frame at the new size, and on some
        Mesa/GTK setups that wait times out - "Timed out waiting for OpenGL
        frame of size WxH (have WxH)" - and the client dies before the
        finished UI paints, so the launcher flashes and closes. It showed up
        most reliably on the SECOND launch, because by then the saved geometry
        is whatever (larger) size the user dragged the window to (user report
        2026-10-16).

        Same rationale as before for using plain left/top numbers instead of
        window.center() - center() fires an async GTK resize that crashed the
        Mesa/gallium driver mid first-frame (SIGSEGV coredumps, 2026-09-06).
        """
        _fit_geometry_to_work_area()
        page.window.min_width = min(720, int(_gw))
        page.window.min_height = min(480, int(_gh))
        page.window.resizable = True
        if _saved_maximized:
            # Do NOT ask for the saved rect as a window SIZE when the window
            # should be maximized. That rect is the MAXIMIZED one, and on a
            # scaled desktop it is expressed in X pixels while the flet client
            # works in logical pixels - asking for it made the client wait for
            # an OpenGL frame that could never arrive ("Timed out waiting for
            # OpenGL frame of size 1872x1172 (have 1440x900)", 2026-10-23),
            # so the launcher died before the finished UI painted. Maximize
            # alone lets the WM pick the real screen size; the saved rect is
            # only the restore size for the non-maximized path.
            page.window.maximized = True
        else:
            page.window.width = _gw
            page.window.height = _gh
            if not _needs_center:
                page.window.left = _gl
                page.window.top = _gt
            else:
                area = _work_area()
                if area:
                    _ax, _ay, _aw, _ah = area
                    page.window.left = max(0, _ax + (_aw - int(_gw)) // 2)
                    page.window.top = max(0, _ay + (_ah - int(_gh)) // 2)
                else:
                    size = _screen_size()
                    if size:
                        page.window.left = max(0, (size[0] - int(_gw)) // 2)
                        page.window.top = max(0, (size[1] - int(_gh)) // 2)
                # When screen probing fails, _reveal_splash() awaits the native
                # async center method before showing. This function is synchronous
                # and must not call Window.center() without awaiting it.
            page.window.maximized = False
        nonlocal _geometry_ready
        _geometry_ready = True

    # App/taskbar/titlebar icon - falls back gracefully if not supported.
    # On Windows: window_manager requires .ico (e.g. icon.ico).
    # On Linux/macOS: window_manager requires .png (e.g. icon_256.png).
    try:
        _assets_folder = resolve_assets_dir()
        if sys.platform == "win32":
            _ico = os.path.join(_assets_folder, "icon.ico")
            if os.path.isfile(_ico):
                page.window.icon = _ico
            else:
                page.window.icon = "icon.ico"
        else:
            for _png_name in ("icon_256.png", "icon_512.png", "icon_128.png", "icon_64.png", "icon_32.png", "icon_16.png"):
                _png_path = os.path.join(_assets_folder, _png_name)
                if os.path.isfile(_png_path):
                    page.window.icon = _png_path
                    break
    except Exception:
        pass

    # --- Load bundled fonts from the local asset dir ---
    # Minecraftia + Inter ship inside assets/fonts (paths resolved against
    # assets_dir), so nothing is fetched from the web at startup - the window
    # can appear instantly and even fully offline. URLs live beside the family
    # names in cubeon/theme.py, so a font can't be referenced by name without
    # also being registered here.
    page.fonts = dict(FONT_URLS)
    # Install the full design system (rounded shapes + on-palette ColorScheme for
    # every default Flet control - dialogs, buttons, menus, scrollbars). See
    # cubeon/theme.apply_page_theme for the colour-theory rationale.
    theme.apply_page_theme(page)

    # --- Startup splash: something on screen while the UI builds ----------
    # The window process is created hidden (FLET_APP_HIDDEN at ft.run) and
    # this function used to build the entire control tree before revealing
    # anything, so a cold start was seconds of a desktop icon that looked
    # like it had done nothing. Instead the window now opens right away with
    # a "Loading Cubeon" card and the finished UI replaces it in one shot at
    # the end of main(). Built after the fonts/theme are applied so it uses
    # the real design tokens.
    #
    # Load the config first: it is a plain disk read (~1 ms) and it is what
    # lets the saved geometry + glass mode land on the still-hidden window
    # below. The splash is NOT a small window that grows - it is a card in
    # the window the app will keep, so nothing is ever resized while visible
    # (see _apply_real_geometry's docstring: that resize is what killed the
    # client on the second launch).
    cfg = core.load_config()  # returns a dict with keys like "username", "ram_mb", "last_version", etc.
    _startup_mark("config loaded")

    # Launcher language (cubeon/i18n.py): resolved BEFORE any control exists,
    # the same reason motion.set_level runs here - the UI reads t() at build
    # time, so a language applied later would leave the already-built chrome
    # in English until a restart. An explicit choice wins; otherwise the OS
    # locale decides ONCE and the answer is persisted, so a later boot on a
    # differently-locale'd machine cannot silently move the player's language.
    if not cfg.get("ui_language"):
        cfg["ui_language"] = i18n.resolve_language(cfg)
        try:
            core.save_config(cfg)
        except Exception:
            logging.getLogger(__name__).debug(
                "could not persist the detected language", exc_info=True)
    i18n.set_language(cfg.get("ui_language"))
    # Mirror the reading direction onto the page: Arabic (and any future RTL
    # language) needs the whole layout flipped, not just translated words.
    try:
        page.rtl = i18n.is_rtl()
    except Exception:
        logging.getLogger(__name__).debug("could not set page.rtl", exc_info=True)
    _startup_mark("language %s" % i18n.current())

    # Motion level (cubeon/motion.py): set before ANY widget exists, because
    # controls decide at build time whether they own a scale/opacity to animate
    # from (see motion's rule 2). The live level is re-read at event time too,
    # so the Settings dropdown can still change it mid-session.
    motion.set_level(cfg.get("motion_level", motion.DEFAULT_LEVEL))

    # --- Custom window frame (Windows-only prototype) ----------------------
    # The frameless window: the OS title bar is dropped and the app's OWN top
    # bar becomes the title bar (see the chrome block before _build_top_bar, the
    # WindowDragArea wrap where _app_root is assembled, and cubeon/winchrome.py
    # for the rationale - on Windows the native bar stacked a second,
    # off-design-system "Cubeon" header above the branded one).
    #
    # Set HERE, before _apply_real_geometry() and while the window is still
    # HIDDEN (view=FLET_APP_HIDDEN at ft.run): a frame toggled later would
    # re-map the window, and on this flet build every window write is a message
    # the desktop client has to be alive to process - the failure mode behind
    # "Cubeon.exe is running but no window ever appears" (see the Windows reveal
    # invariant in agents/docs/module-map.md). If the write fails the flag is
    # cleared, so the UI falls back to the native frame instead of drawing
    # buttons for a window that never went frameless.
    _custom_chrome = winchrome.custom_chrome_enabled(cfg)
    if _custom_chrome:
        try:
            page.window.frameless = True
        except Exception:
            _custom_chrome = False
    # Title-bar buttons + resize hot-zones: filled in when the top bar is built
    # and when the app root is assembled; kept here so the window-event handler
    # can restyle them.
    _chrome_ctl = {}
    _resize_edges = []

    _apply_real_geometry()

    def _startup_logo():
        return ft.Image(src="cube.svg", width=76, height=76, fit=ft.BoxFit.CONTAIN,
                        semantics_label="Cubeon")

    _splash = ft.Container(
        expand=True,
        bgcolor=BG,
        alignment=ft.Alignment.CENTER,
        content=_startup_logo(),
    )
    page.add(_splash)

    # One OS-level backstop per window session (both reveals call it). main()
    # is re-invoked per session, so a retry after a pre-paint crash gets a
    # fresh one.
    _window_backstop = {"armed": False}

    def _show_window():
        """Tell the desktop client to show its window.

        A bare ``page.window.visible = True`` is a NO-OP, and that is exactly
        how the launcher came to run with NO WINDOW on Windows (2026-10-15):
        ``Cubeon.exe`` sat in Task Manager, nothing appeared anywhere. Flet
        declares ``Window.visible`` with a default of True, and ``Prop.__set__``
        DROPS any write equal to the declared default - no value stored, no
        dirty flag, nothing sent. The client is created with
        ``AppView.FLET_APP_HIDDEN``, so once it honoured that flag it was never
        told to show anything.

        Writing False first stores a real state, which makes the True a genuine
        change; the emitted patch carries ``visible: true`` and the window
        appears. Where the hidden start is NOT honoured (Linux/GTK and Wine map
        the window anyway) the window is already visible, the patch is a
        no-op, and nothing flickers - which is why this looked fine during
        local and Wine testing. Do NOT "simplify" this back to one assignment;
        tools/test_ui_smoke.py pins it.
        """
        try:
            page.window.visible = False
            page.window.visible = True
        except Exception:
            return
        try:
            page.window.update()
        except Exception:
            pass

    async def _reveal_to_front():
        """The one reveal the client cannot skip.

        ``page.window.visible = True`` is a PROPERTY patch, and the desktop
        client only calls windowManager.show() when the value differs from its
        OWN cached window state - so on a build whose client already holds
        ``visible: true`` the patch is a no-op and the native window stays
        hidden (the reported "running with no window" on a current Windows
        build, 2026-10-16). ``to_front()`` is a METHOD call, and the client's
        implementation of it calls show() unconditionally, with no
        isVisible() guard. Bounded: a wedged client never answers.
        """
        try:
            await asyncio.wait_for(page.window.to_front(), timeout=5)
        except Exception:
            pass  # non-desktop, an old client, or one that never answers

    def _nudge_window_to_front():
        """Orders `_reveal_to_front` without waiting on it (see above)."""
        try:
            page.run_task(_reveal_to_front)
        except Exception:
            pass  # headless/test harness: nothing to schedule on

    def _backstop_window_visible():
        """Windows: make sure our own client window is really on screen.

        Every flet-level reveal above is a MESSAGE to the desktop client, and
        that client is started hidden (FLET_HIDE_WINDOW_ON_START, from
        ``view=FLET_APP_HIDDEN`` at ft.run). If a message is dropped, races the
        client's startup, or the client's UI thread never gets to it, the
        launcher lives on INVISIBLE - Cubeon.exe in Task Manager with no
        window anywhere, and nothing in cubeon.log, because a launcher that
        never shows a window cannot report anything. That is the user report
        this is here for (2026-10-15, and again on the shipped 1.1.2 build on
        2026-10-16).

        So ask the OS instead of the client: cubeon/winwindow.py finds OUR flet
        client's top-level window and ShowWindow()s it, then logs the outcome
        either way. On a daemon thread - it polls for up to 10s and must never
        sit on flet's event loop. A no-op off Windows.
        """
        if sys.platform != "win32" or _window_backstop["armed"]:
            return
        _window_backstop["armed"] = True

        def _work():
            try:
                from cubeon import winwindow
                winwindow.ensure_client_window_visible(resolve_assets_dir())
            except Exception:
                logging.getLogger(__name__).debug(
                    "window-visibility backstop failed", exc_info=True)

        threading.Thread(target=_work, name="cubeon-window-visible",
                         daemon=True).start()

    _splash_window_ready = False

    async def _reveal_splash():
        nonlocal _splash_window_ready
        # Bounded: this is a handshake with the desktop client, and a client
        # that never answers (or a platform where it never resolves) must not
        # be allowed to keep a hidden window hidden forever. Showing the splash
        # late is a cosmetic loss; never showing it is the bug.
        try:
            from cubeon.desktop_runtime import wait_window_ready
            await wait_window_ready(page.window)
            _splash_window_ready = True
        except Exception:
            _startup_mark("splash window readiness failed")
        else:
            _startup_mark("splash window readiness completed")
        try:
            if not _saved_maximized:
                if _needs_center:
                    await asyncio.wait_for(page.window.center(), timeout=1)
                elif _gl is not None and _gt is not None:
                    page.window.left = int(_gl)
                    page.window.top = int(_gt)
                    page.window.update()
        except Exception:
            pass  # keep the pre-set geometry if native positioning fails
        _show_window()
        # Preserve all three reveal paths after hidden-window placement.
        if sys.platform == "darwin":
            await _reveal_to_front()
        else:
            _nudge_window_to_front()
        _backstop_window_visible()

    # AWAIT the reveal instead of scheduling it. This is the whole fix: awaiting
    # hands control back to Flet's event loop, which flushes the queued splash
    # patches (page.add(_splash), the window settings above, the visible=True
    # patch) to the desktop client BEFORE the heavy synchronous control-tree
    # build further down. Previously this was scheduled with run_task - a task
    # that only ran once main() had already returned, i.e. AFTER the build - so
    # the splash was never painted and the window stayed hidden.
    try:
        await _reveal_splash()
    except Exception:
        # Belt-and-braces for an odd runtime: still try the synchronous show.
        _show_window()
    # Give the client a beat to paint the first splash frame while we still hold
    # the loop. Bounded and best-effort: a client that never answers must not
    # delay the build, and a fast client is only held for this long.
    try:
        await asyncio.sleep(0.12)
    except Exception:
        pass
    _startup_mark("splash revealed and flushed to the client")

    # cfg was loaded above, before the saved geometry was applied to the
    # window.

    # Now that cfg exists, evaluate the inspector gate (env var or
    # cfg["dev_inspector"]). Set here so the sidebar (built far below)
    # and the F12 hook both see the resolved value.
    from cubeon.inspector import inspector_enabled as _insp_enabled
    _inspector_enabled = _insp_enabled(cfg)

    # --- Disk hygiene: tidy Cubeon's own folders, off the UI thread ---
    from cubeon import storage as instance_storage
    try:
        instance_storage.initialize()
        instance_storage.register_session()
    except (OSError, ValueError, RuntimeError) as error:
        _splash.content = ft.Column([
            ft.Text("Minecraft files need attention", size=22),
            ft.Text(str(error)),
            ft.Text("Your game files have not been moved. Close Cubeon and resolve the issue before retrying."),
            ft.TextButton("Exit", on_click=lambda _: _window_closer.request()),
        ], tight=True)
        page.update()
        return
    # Idempotent and non-destructive (see cubeon/maintenance.py): it merges
    # stray game assets back into assets/objects/, drops superseded duplicates
    # from the global mod/content stores, archives foreign-launcher leftovers
    # to <game>/_legacy/ and clears .part/.tmp debris. It NEVER touches game
    # content (saves, versions, mods, packs, worlds). Turn it off by setting
    # auto_organize_files to false; the Settings button still runs it on demand.
    threading.Thread(
        target=maintenance_mod.run_at_startup, args=(cfg,),
        name="cubeon-maintenance", daemon=True,
    ).start()

    # --- Optional Discord Rich Presence ("Cubeon" on your Discord profile) ---
    # Only does anything if Discord is running AND the user has pasted a Discord
    # application id into config (discord_client_id). Every call is a silent
    # no-op otherwise, so a missing/misconfigured Discord never breaks the app.
    # See cubeon/discord_rpc.py for the two required Discord-side steps.
    #
    # Process-scoped: the process can be relaunched in place (Settings >
    # Restart, GPU-crash recovery) and a new DiscordPresence per session would
    # stack retry threads and sockets; instead the first session's instance is
    # kept for the whole process (its 10s replay loop reconnects by itself
    # after a close()).
    global _rpc
    if _rpc is None:
        _rpc = DiscordPresence(cfg.get("discord_client_id"),
                               enabled=cfg.get("discord_rpc_enabled", True))
    # The app's configured Discord artwork also fills in for an unpublished face.
    _discord_img = cfg.get("discord_large_image") or None
    _discord_img_text = cfg.get("discord_large_text") or "Cubeon"

    # Announce "in the launcher" off the UI thread: connecting to Discord's IPC
    # socket is a network-ish call, and we never want a missing/slow Discord to
    # delay the window appearing. All later updates are tiny and fast.
    threading.Thread(
        target=_rpc.set_activity,
        kwargs={
            "state": "In the launcher",
            "large_image": _discord_img,
            "large_text": _discord_img_text,
            "small_image": _discord_img,
            "small_image_provider": lambda: core.get_discord_face_url(cfg.get("username", "")),
            "small_text": cfg.get("username", ""),
        },
        daemon=True,
    ).start()

    # --- Ensure the stable machine identity exists (auth_key.json) ---
    # A permanent random v4 UUID + owning secret, created once and self-healing.
    # This is what the game launches with and what the Friends/chat account is
    # anchored to, so changing the in-game username never resets player data,
    # cosmetics, or your friends list. Idempotent - a no-op once the key exists.
    core.ensure_auth_key()

    # --- Remove installs that never finished downloading (opt-out) ---------
    # Remove stale incomplete folders before the first version scan, except
    # for the last selected instance: if the app closed during its download,
    # keep that one visible so Play can offer RETRY INSTALL. install_version()
    # already removes its own partial files on ordinary failures; this sweep
    # catches only the narrow hard-kill states in cubeon/versions.py and keeps
    # its mtime grace period for downloads still in flight. Turn cleanup off
    # in Settings > Game versions (auto_delete_incomplete).
    if bool(cfg.get("auto_delete_incomplete", True)) and not instance_storage.pending_versions():
        try:
            _cleaned_up = core.cleanup_unfinished_installs(
                skip=(cfg.get("last_version"),))
            if _cleaned_up:
                logging.getLogger(__name__).info(
                    "startup: removed %d unfinished install(s): %s",
                    len(_cleaned_up),
                    ", ".join(c["id"] for c in _cleaned_up))
        except Exception:
            logging.getLogger(__name__).warning(
                "startup: unfinished-install cleanup failed", exc_info=True)

    # --- Get the list of already installed Minecraft versions ---
    _initial_versions = core.get_installed_versions()  # List of version info dicts
    _startup_mark("storage ready and installed versions read")

    # --- State dictionary to hold dynamic data that changes during the app's lifetime ---
    # We use this to track the selected version, installed versions, running processes, etc.
    state = {
        "selected_version": cfg.get("last_version"),        # The version currently selected in the dropdown (raw launch id)
        "selected_mc_version": core.extract_mc_version(cfg.get("last_version")) if cfg.get("last_version") else None,
        # ^ clean numeric version (e.g. "1.20.1") derived from the launch id - this is the
        # key used for mods profiles (get_profile_dir/list_mods/sync_mods_to_game). Kept
        # separate from "selected_version" because the raw id can be loader-tagged for
        # TLauncher or manually-installed versions (e.g. "1.20.1-forge-47.2.0"), and using
        # that raw id as a profile key pointed the Mods tab and the mods-sync-at-launch
        # step at a different, always-empty folder - see on_version_selected().
        "installed": {v["id"] for v in _initial_versions},  # Set of installed version IDs for quick lookup
        "installed_meta": {v["id"]: v for v in _initial_versions},  # Full info per installed version
        "process": None,                                     # Will hold the subprocess when game is running
        "mod_loader": "fabric",  # fabric | quilt | forge | neoforge - which mod loader is selected
        # An EXPLICIT switcher choice for one version. lock_loader_to_installed
        # honours it so a user can launch a Fabric instance as Vanilla (or on a
        # sibling loader) without the next refresh snapping it back. Cleared
        # when the selected version changes.
        "loader_choice": None,
        "running_sessions": {},  # exact instance IDs, in launch order
        "running_version": None,  # newest live instance for launcher-wide presence and busy checks
        "installing_version": None,  # launch id with a cancellable install in flight, or None
        # Install phase is over but the game is not spawned yet (doctor, mod
        # repair, spawn). Without this the button had no claim to honour and a
        # second Play started a second game - see do_install_and_launch.
        "launching_version": None,
    }
    _sync_ram_selection = None

    # -----------------------------------------------------------------
    # Shared small components - pixel_divider() and section_label() now live
    # in cubeon/theme.py next to the tokens they're built from, since the tab
    # modules take them as arguments and they were pure functions of the
    # palette anyway. Bound to locals here so the call sites below and the
    # `section_label=`/`pixel_divider=` arguments passed to the tab builders
    # keep working unchanged.
    # -----------------------------------------------------------------
    pixel_divider = theme.pixel_divider
    section_label = theme.section_label

    # -----------------------------------------------------------------
    # STATUS INDICATOR (headless)
    # There is deliberately no top bar and no visible "READY" chip under the
    # brand - both communicated almost nothing per pixel. The status widgets
    # still exist so set_status() keeps working everywhere (and any future
    # surface can mount them); they're just not displayed in the sidebar.
    # -----------------------------------------------------------------

    # -----------------------------------------------------------------
    # LEFT NAVIGATION - fixed rail with accent-colored active icons.
    # Account stays in the brand strip; Settings is pinned below the rail.
    # -----------------------------------------------------------------

    # A small colored dot that changes color to show status (ready, busy, error)
    status_dot = ft.Container(width=7, height=7, bgcolor=ACCENT, border_radius=RADIUS)
    status_text = ft.Text("READY", size=11, color=TEXT_DIM, font_family=FONT_MONO)

    # Flat nav items: (key, icon, label). The "profile" tab is the COSMETICS
    # view (skins, capes, hats) - the identity card moved behind the Account
    # icon on the right. The server keys share one top-bar icon and switch
    # between Console/Plugins/Settings through the chip row under the bar.
    # Labels go through i18n.t() at BUILD time, so a language change takes
    # effect on the next start (the Settings row says so). Translating them
    # live would mean rebuilding the rail and every cached label under it.
    top_nav_items = [
        ("play", ft.Icons.PLAY_ARROW_ROUNDED, i18n.t("Play")),
        ("mods", ft.Icons.EXTENSION_ROUNDED, i18n.t("Mods")),
        ("profile", ft.Icons.PALETTE_ROUNDED, i18n.t("Wardrobe")),
        ("stats", ft.Icons.BAR_CHART_ROUNDED, i18n.t("Stats")),
        ("server", ft.Icons.DNS_ROUNDED, i18n.t("Servers")),
    ]
    # The Chat tab only exists in builds that ship the social layer; a public
    # no-Friends build stays a plain launcher with no dead nav entry.
    if friends_enabled():
        top_nav_items.insert(2, ("chat", ft.Icons.CHAT_BUBBLE_ROUNDED,
                                 i18n.t("Chat")))
    server_group_items = [
        ("server_overview", ft.Icons.DASHBOARD_ROUNDED, i18n.t("Overview")),
        ("server_settings", ft.Icons.TUNE_ROUNDED, i18n.t("Settings")),
        ("server_plugins", ft.Icons.EXTENSION_ROUNDED, i18n.t("Plugins")),
        ("server_console", ft.Icons.TERMINAL_ROUNDED, i18n.t("Console")),
    ]
    SERVER_TOP_KEY = "server"
    SERVER_GROUP_KEYS = {key for key, _, _ in server_group_items}

    active_tab = {"value": "play"}  # We use a dict so we can mutate it inside nested functions
    pending_tab = None
    pending_tab_animate = True
    # The shared state names the interactive tab during navigation.
    # Chat uses it to decide whether a message should produce a toast.
    state["active_tab"] = active_tab["value"]
    nav_buttons = {}  # Will hold references to each navigation button container

    # Icon color changes keep the rail geometry fixed.
    NAV_ANIM = ft.Animation(180, ft.AnimationCurve.EASE_OUT_CUBIC)

    def _style_nav_button(btn, is_active):
        """Style icon-only rail buttons and labeled Server sub-tab chips."""
        if getattr(btn, "cubeon_top_icon", False):
            btn.data = is_active
            btn.bgcolor = "transparent"
            btn.border = None
            btn.content.color = ACCENT if is_active else TEXT_DIM
            return
        # The active state is a *quiet* one: a faint green wash and a small
        # accent bar on the left edge - not a solid green slab.
        btn.bgcolor = ACCENT_TINT if is_active else "transparent"
        btn.data = is_active  # remembered so the hover handler knows the resting state
        row = btn.content
        row.controls[0].color = ACCENT if is_active else TEXT_DIM      # icon
        row.controls[1].color = TEXT if is_active else TEXT_DIM        # label
        row.controls[2].bgcolor = ACCENT if is_active else "transparent"  # indicator bar

    hovered_tab = None

    def _on_nav_hover(e):
        """Brighten inactive rail icons; retain the selected icon's accent."""
        nonlocal hovered_tab
        ft.context.disable_auto_update()
        btn = e.control
        if btn.data:  # active tab - leave it as-is
            return
        hovering = e.data is True or e.data == "true"
        if getattr(btn, "cubeon_top_icon", False):
            btn.bgcolor = "transparent"
            btn.content.color = TEXT if hovering else TEXT_DIM
            btn.update()
            key = btn.cubeon_tab_key
            with thread_safe_ui.TREE_LOCK:
                if hovering:
                    hovered_tab = key
                    # Only speculate on local panes. Chat, Wardrobe and Servers
                    # can start services or fetch data and require a real click.
                    if (key in {"mods", "settings", "stats"} and key not in _tab_views
                            and pending_tab is None and tab_reveal.incoming is None):
                        entry_queue.request(key, idle_prepare=_warm_hovered_tab)
                elif hovered_tab == key:
                    hovered_tab = None
            return
        btn.bgcolor = ROW_HOVER if hovering else "transparent"
        btn.content.controls[0].color = TEXT if hovering else TEXT_DIM
        btn.content.controls[1].color = TEXT if hovering else TEXT_DIM
        btn.update()

    def build_top_nav_button(key, icon, label):
        """One compact rail tile: the icon alone, its name in the tooltip.

        The rail is icon-only (user request): no label line under the glyph, so
        the rail stays narrow. The tooltip and keyboard target keep the name
        discoverable, and tests/tools still navigate by that same string.
        """
        is_active = key == active_tab["value"]
        icon_ctrl = ft.Icon(icon, size=22, color=ACCENT if is_active else TEXT_DIM)
        btn = ft.Container(
            content=icon_ctrl,
            bgcolor="transparent",
            border_radius=RADIUS,
            width=NAV_BTN_W, height=NAV_BTN_H,
            alignment=ft.Alignment.CENTER,
            padding=0,
            data=is_active,
            on_click=lambda e, k=key: switch_tab(k),
            on_hover=_on_nav_hover,
            animate=NAV_ANIM,
            # EXACTLY the label, no suffix: tests/tools navigate by this
            # string (tools/_fuzz_common.py ctrl_text + goto, ux_capture).
            tooltip=theme.hover_hint(label),
        )
        btn.cubeon_top_icon = True
        btn.cubeon_tab_key = key
        _style_nav_button(btn, is_active)
        nav_buttons[key] = btn
        target = theme.keyboard_target(btn, label)
        # Keep keyboard focus discoverable with a neutral rim; selection lives
        # on the icon and marker, including when a mouse click gives focus.
        btn.cubeon_keyboard_button.style.overlay_color = 'transparent'
        btn.cubeon_keyboard_button.style.side = {
            ft.ControlState.FOCUSED: ft.BorderSide(1, TEXT_DIM),
            ft.ControlState.DEFAULT: ft.BorderSide(1, 'transparent'),
        }
        return target

    # ------------------------------------------------------------------
    # Fixed tile pitch preserves rail geometry across selection.
    NAV_BTN_W, NAV_BTN_H, NAV_GAP = 48, 44, 6

    def build_nav_button(key, icon, label, *, icon_size=18, indent=0):
        """A labeled chip button - used for the server sub-tabs (Console /
        Plugins / Settings) shown under the bar while a server tab is active.
        Same visual language the old sidebar rows used."""
        is_active = key == active_tab["value"]
        btn = ft.Container(
            content=ft.Row(
                [
                    ft.Icon(icon, size=icon_size, color=ACCENT if is_active else TEXT_DIM),
                    ft.Text(label, size=13.5, weight=ft.FontWeight.W_500,
                            color=TEXT if is_active else TEXT_DIM, expand=True),
                    # Small accent indicator on the leading edge - the whole
                    # active affordance is this bar plus the tint behind it.
                    ft.Container(width=3, height=16, bgcolor=ACCENT if is_active else "transparent",
                                 border_radius=RADIUS),
                ],
                spacing=12,
            ),
            bgcolor=ACCENT_TINT if is_active else "transparent",
            border_radius=RADIUS,
            padding=ft.padding.Padding.only(left=12 + indent, right=12, top=12, bottom=12),
            data=is_active,
            on_click=lambda e, k=key: switch_tab(k),
            on_hover=_on_nav_hover,
            animate=150,
        )
        nav_buttons[key] = btn
        return btn

    # Reserve this header only within Server panes. Its layer stays at a fixed
    # position over the viewport when entering or leaving Servers.
    SERVER_SUBNAV_HEIGHT = 58
    server_subnav = ft.Row(
        [build_nav_button(key, icon, label) for key, icon, label in server_group_items],
        spacing=8,
    )
    subnav_bar = ft.Container(
        content=ft.Row([ft.Container(width=16), server_subnav], spacing=0),
        visible=False,
        padding=ft.padding.Padding.only(left=12, top=12, bottom=4),
    )


    # -----------------------------------------------------------------
    # CUSTOM WINDOW FRAME (Windows + Linux) - the title-bar buttons
    # -----------------------------------------------------------------
    # A frameless window has no OS buttons, so the app draws them. They are only
    # built when the frame is actually custom (see winchrome's platform policy);
    # otherwise `chrome_row` is None and the native buttons do the job.
    # The widgets live in ui/window_chrome.py so the smoke test can build and
    # inspect them without a window.
    _chrome_state = {"maximized": False}
    # Fullscreen (F11) is a SEPARATE claim from maximized: fullscreen hides the
    # taskbar/panels and the frame, maximize keeps the frame. Both are tracked
    # because the resize hot-zones and the geometry save must treat them alike
    # (a fullscreen window has nothing to resize, and its screen-sized rect must
    # never be saved as the window's restored geometry).
    _fullscreen = {"active": False}

    # The flet client is a separate process, so the real window state has to
    # be read from the OS (Windows only - that is where the custom frame
    # lives). Cached pid; 0 means "look the window up by title".
    _client_pid = {"pid": None}

    def _native_maximized():
        """True/False from the real window, or None when it cannot be read.

        The Python-side `page.window.maximized` is the value we last WROTE,
        not what the window manager did. Trusting it is how "it says the
        window is maximized but it isn't - and I can't resize" happened
        (2026-10-23): the WM ignored the hidden-window maximize, the glyph and
        the resize hot-zones believed the write, and the first click only
        cleared the lie. See winchrome.native_maximized.
        """
        if sys.platform != "win32":
            return None
        try:
            if _client_pid["pid"] is None:
                pids = _live_flet_clients(resolve_assets_dir())
                _client_pid["pid"] = int(pids[0]) if pids else 0
            return winchrome.native_maximized(_client_pid["pid"] or None)
        except Exception:
            return None

    def _is_chrome_maximized():
        native = _native_maximized()
        return bool(_chrome_state["maximized"] if native is None else native)

    def _force_window_bool(name, value):
        """Write a window bool so the value ALWAYS reaches the client.

        Two flet facts make the naive write wrong (both verified in this build's
        source, not guessed):

        1. `flet/controls/value_types.py::Prop.__set__` DROPS a write that
           equals the value already stored - so `window.minimized = True` a
           second time sends nothing and the button goes dead.
        2. On the patch pass flet emits ONE "replace" per dirty field carrying
           the field's CURRENT value, so an intermediate write is never on the
           wire - which is exactly what lets the opposite-first write below
           double as the "always send" trick: the client only ever sees the
           target value.

        It is also why a bare `maximized = False` is not enough: `False` is the
        declared default, so on a window maximized by the drag area's
        double-click (which never touches the Python property) the write is
        dropped and Restore would do nothing.
        """
        setattr(page.window, name, not bool(value))
        setattr(page.window, name, bool(value))
        page.window.update()

    def _chrome_minimize(e=None):
        try:
            _force_window_bool("minimized", True)
        except Exception:
            pass  # a title-bar button must never take the UI down

    def _chrome_maximize(e=None):
        # Toggle the REAL state, not our last write. If the WM ignored an
        # earlier maximize (hidden-window restore), the button used to spend
        # its first click clearing that lie - the 2026-10-23 "click maximize
        # twice" report.
        target = not _is_chrome_maximized()
        try:
            _force_window_bool("maximized", target)
        except Exception:
            pass
        # Optimistic: the native MAXIMIZE/UNMAXIMIZE event corrects this a
        # moment later (see _on_window_event), so the glyph never lags a click.
        _set_chrome_maximized(target)

    def _chrome_close(e=None):
        if _tray is not None and _tray.request_hide():
            return
        _window_closer.request()

    def _sync_resize_edges():
        """Show the resize hot-zones only while there is something to resize.

        A maximized OR fullscreen window cannot be resized, and a hot-zone left
        enabled along every edge swallows clicks meant for the UI underneath.
        One place derives that from both claims so a fullscreen toggle can never
        leave the handles on screen.
        """
        set_resize_edges_visible(
            _resize_edges,
            not (_is_chrome_maximized() or _fullscreen["active"]))
        for _e in _resize_edges:
            thread_safe_ui.refresh(_e)

    def _set_fullscreen(active):
        """Enter/leave native fullscreen (F11, Escape, or the WM).

        Two flet facts shape this, both already load-bearing elsewhere:

        * The write goes through `_force_window_bool`, NOT a bare assignment:
          `full_screen=False` is the declared default, and flet's Prop drops any
          write equal to the default - so a bare `... = False` would leave the
          window STUCK in fullscreen (same trap as `visible`/`maximized`, see
          _force_window_bool).
        * The resize hot-zones are parked while fullscreen, and geometry saving
          is suspended (see _save_geometry_now) - otherwise leaving fullscreen
          would restore a window whose "remembered" size is the whole screen.

        Best-effort by construction: a window-less harness or a client that
        ignores the flag must not raise out of a key handler.
        """
        active = bool(active)
        if _fullscreen["active"] == active:
            return
        try:
            _force_window_bool("full_screen", active)
        except Exception:
            return  # no window to toggle: leave our flag untouched
        _adopt_fullscreen_state(active)

    def _toggle_fullscreen():
        _set_fullscreen(not _fullscreen["active"])

    def _adopt_fullscreen_state(active):
        """Record a fullscreen state and re-sync what depends on it.

        Called both after our own write and from the native
        enter-full-screen / leave-full-screen events, so a change we did not
        make (the window manager, or a client-side Escape) can't leave the
        resize handles and the geometry save believing the wrong thing.
        """
        _fullscreen["active"] = bool(active)
        try:
            _sync_resize_edges()
        except Exception:
            pass

    def _set_chrome_maximized(maximized):
        """Swap the maximize glyph and park the resize hot-zones.

        Both matter: a maximized window cannot be resized, and hot-zones left
        enabled along every edge would swallow clicks meant for the UI.
        """
        _chrome_state["maximized"] = bool(maximized)
        if not _chrome_ctl:
            return
        try:
            set_maximized_glyph(_chrome_ctl, maximized)
            thread_safe_ui.refresh(_chrome_ctl["maximize"])
        except Exception:
            pass
        try:
            _sync_resize_edges()
        except Exception:
            pass

    def _on_resize_edge(edge):
        """Begin a native resize from a hot-zone, handed to the OS window loop.

        `Window.start_resizing()` is a coroutine on this build, so it is
        SCHEDULED and never awaited: this runs off a pan-start on flet's event
        loop and the client owns the mouse for the duration of the drag.
        """
        try:
            page.run_task(page.window.start_resizing, edge)
        except Exception:
            pass  # an un-resizable window is better than a broken one

    if _custom_chrome:
        try:
            _chrome_ctl = build_window_controls(
                on_minimize=_chrome_minimize,
                on_maximize=_chrome_maximize,
                on_close=_chrome_close,
                TEXT_DIM=TEXT_DIM, TEXT=TEXT, SURFACE_HI=SURFACE_HI,
                DANGER=DANGER, ON_DANGER=ON_DANGER,
            )
            chrome_row = _chrome_ctl["row"]
            # The window may ALREADY be maximized from the saved geometry - and
            # that maximize happens during _apply_real_geometry(), long before
            # page.window.on_event is wired (see the end of main), so no event
            # will ever tell us. Adopt the state we know instead of assuming
            # False: assuming wrong leaves the maximize button DEAD, because
            # flet drops a write equal to the state the client already has.
            _chrome_state["maximized"] = bool(
                getattr(page.window, "maximized", False))
            if _chrome_state["maximized"]:
                set_maximized_glyph(_chrome_ctl, True)
        except Exception:
            # Building our buttons failed. Hand the OS frame BACK rather than
            # strand the user in a title-bar-less window with no way to close
            # it - `frameless = False` is a change, so it does reach the client.
            _custom_chrome = False
            try:
                page.window.frameless = False
            except Exception:
                pass
            chrome_row = ft.Row([], spacing=0)
    else:
        # None (not an empty Row): an extra child would eat one of the row's 8px
        # gaps, so the native frame's layout stays byte-identical to before.
        chrome_row = None

    # Sidebar: a FIXED-width icon rail (2026-10-26: the drag-to-resize edge,
    # SIDEBAR_MIN/MAX and the double-click reset are gone - a rail that can be
    # any width is a rail nobody designs for). The rail carries the nav tiles
    # and Settings; the account chip lives in the top bar.
    nav_slider = NavSlider(
        [key for key, _icon, _label in top_nav_items], _gh - BAR_HEIGHT, ACCENT,
        tile_width=NAV_BTN_W, tile_height=NAV_BTN_H, gap=NAV_GAP,
        footer_extra=38 if _inspector_enabled else 0)
    chrome_backdrop = ChromeBackdrop(
        core.resolve_mc_version(cfg.get("last_version")) or cfg.get("last_version"), _gw, _gh)

    def _sync_engine_navigation():
        native = rust_engine.is_instance(version_dropdown.value)
        for key in (SERVER_TOP_KEY, *SERVER_GROUP_KEYS):
            control = nav_buttons.get(key)
            if control is not None:
                control.disabled = native
                control.opacity = 0.4 if native else 1.0
                control.tooltip = theme.hover_hint(i18n.t("Servers unavailable for Rust beta") if native else None)
                thread_safe_ui.refresh(control)
        if native and active_tab["value"] in SERVER_GROUP_KEYS:
            switch_tab("play")

    def _on_nav_scroll(e):
        ft.context.disable_auto_update()
        if nav_slider.scroll(e.pixels):
            thread_safe_ui.refresh(nav_slider.marker)

    def _build_sidebar():
        """Keep one scrolling rail and a pinned Settings target."""
        nav_list = ft.ListView(
            [build_top_nav_button(key, icon, label) for key, icon, label in top_nav_items],
            spacing=NAV_GAP, padding=0, scroll=ft.ScrollMode.AUTO, rtl=False,
            build_controls_on_demand=False, on_scroll=_on_nav_scroll,
            data="launcher-nav-list",
        )
        settings_tile = build_top_nav_button("settings", ft.Icons.SETTINGS_ROUNDED,
                                             i18n.t("Settings"))
        settings_slot = ft.Container(settings_tile)
        nav_slot = ft.Container(nav_list)
        controls = [nav_slot, settings_slot]
        inspector_slot = None
        if _inspector_enabled:
            inspector_slot = ft.Container(ft.IconButton(
                icon=ft.Icons.BUG_REPORT, icon_size=16, icon_color=TEXT_FAINT,
                tooltip=theme.hover_hint("Inspect UI"),
                size_constraints=ft.BoxConstraints(min_width=0, min_height=0),
                width=30, height=30,
                on_click=lambda e: _open_inspector(),
                style=ft.ButtonStyle(color={ft.ControlState.HOVERED: TEXT}),
            ))
            controls.append(inspector_slot)

        def orient_rail(horizontal):
            nav_list.horizontal = horizontal
            footer = NavSlider.END + nav_slider.footer_extra
            # The scroll viewport and marker share the same axis and offsets.
            if horizontal:
                nav_slot.left, nav_slot.right = NavSlider.START, footer + NAV_BTN_W + 8
                nav_slot.top = nav_slot.bottom = (SIDEBAR_WIDTH - NAV_BTN_H) // 2
                settings_slot.left, settings_slot.right = None, footer
                settings_slot.top, settings_slot.bottom = nav_slot.top, None
                if inspector_slot is not None:
                    inspector_slot.left, inspector_slot.right = None, NavSlider.END
                    inspector_slot.top, inspector_slot.bottom = (SIDEBAR_WIDTH - 30) // 2, None
            else:
                nav_slot.top, nav_slot.bottom = NavSlider.START, footer + NAV_BTN_H + 8
                nav_slot.left = nav_slot.right = (SIDEBAR_WIDTH - NAV_BTN_W) // 2
                settings_slot.top, settings_slot.bottom = None, footer
                settings_slot.left, settings_slot.right = nav_slot.left, None
                if inspector_slot is not None:
                    inspector_slot.top, inspector_slot.bottom = None, NavSlider.END
                    inspector_slot.left, inspector_slot.right = (SIDEBAR_WIDTH - 30) // 2, None

        band, artwork = chrome_backdrop.panel(
            ft.Stack([*controls, nav_slider.layer], fit=ft.StackFit.EXPAND))
        return band, artwork, orient_rail

    def _build_top_bar():
        """Keep brand, account and window controls mounted on every edge."""
        brand = ft.Container(
            content=sidebar_brand,
            padding=ft.padding.Padding.only(left=16),
            alignment=ft.Alignment.CENTER_LEFT,
        )
        account_chip = theme.attach_hover(
            ft.Container(
                content=ft.Row(
                    [sidebar_avatar, sidebar_username_text],
                    spacing=8, tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.padding.Padding.only(left=8, right=12, top=4, bottom=4),
                border_radius=RADIUS_LG,
                ink=False,
                tooltip=theme.hover_hint(i18n.t("Wardrobe")),
                on_click=lambda e: switch_tab("profile"),
                data="profile-chip",
            ),
            None, ROW_HOVER,
        )
        screenshots_button = ft.IconButton(
            icon=ft.Icons.PHOTO_LIBRARY_ROUNDED, icon_size=18,
            icon_color=TEXT_DIM, width=32, height=32,
            tooltip=theme.hover_hint(i18n.t("Screenshots")), data="screenshots-button",
            on_click=lambda e, k="screenshots": switch_tab(k),
            style=ft.ButtonStyle(color={ft.ControlState.HOVERED: TEXT}),
        )
        account_target = theme.keyboard_target(account_chip, i18n.t("Wardrobe"))
        items = [screenshots_button, cubeon_toast.history_button(page), account_target]
        if chrome_row is not None:
            items.append(chrome_row)
        action_row = ft.Row(items, spacing=4, run_spacing=4, tight=True,
                            alignment=ft.MainAxisAlignment.CENTER,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER)
        actions = ft.Container(action_row, alignment=ft.Alignment.CENTER)
        rtl = bool(getattr(page, "rtl", False))

        def orient_bar(horizontal):
            sidebar_brand.controls[1].visible = horizontal
            sidebar_brand.alignment = (ft.MainAxisAlignment.START if horizontal
                                       else ft.MainAxisAlignment.CENTER)
            brand.alignment = (ft.Alignment.CENTER_RIGHT if rtl else ft.Alignment.CENTER_LEFT
                               ) if horizontal else ft.Alignment.CENTER
            brand.padding = ft.Padding(0 if rtl else 16, 0, 16 if rtl else 0, 0) if horizontal else 0
            brand.top, brand.bottom = (0, 0) if horizontal else (6, None)
            brand.left = None if horizontal and rtl else 0
            brand.right = None if horizontal and not rtl else 0
            actions.left = (8 if rtl else None) if horizontal else 6
            actions.right = (None if rtl else 8) if horizontal else 6
            actions.top, actions.bottom = (0, 0) if horizontal else (None, 8)
            action_row.wrap = not horizontal
            sidebar_username_text.visible = horizontal
            account_chip.padding = ft.Padding(8, 4, 12, 4) if horizontal else 0
            account_chip.width = account_target.width = None if horizontal else BAR_HEIGHT
            account_chip.height = account_target.height = None if horizontal else 36
            account_chip.alignment = None if horizontal else ft.Alignment.CENTER
            if chrome_row is not None:
                chrome_row.width = None if horizontal else BAR_HEIGHT
                chrome_row.wrap = not horizontal
                for button in chrome_row.controls:
                    button.width = None if horizontal else BAR_HEIGHT

        band, artwork = chrome_backdrop.panel(ft.Stack([brand, actions], fit=ft.StackFit.EXPAND))
        return band, artwork, orient_bar

    # "Signed in as" widgets - pulled out as named variables so the
    # username field's on_change handler can update them live, since offline
    # accounts are keyed entirely off the username (new name = new account).
    # They are mounted in the top bar's brand mark (username) and shown in
    # the Account dialog (avatar).
    #
    # Avatar source resolution: an uploaded profile picture wins if present,
    # otherwise falls back to the skin-face render - so the account view
    # always shows *something* meaningful even before anyone uploads
    # their own picture.
    def _current_avatar_src(username: str) -> str:
        pfp_path = core.get_profile_picture_path(cfg)
        if pfp_path:
            try:
                with open(pfp_path, "rb") as f:
                    return f.read()
            except OSError:
                pass
        return core.get_skin_face_url(username)

    sidebar_avatar = ft.CircleAvatar(
        foreground_image_src=_current_avatar_src(cfg["username"]),
        radius=14,
        bgcolor=SURFACE_HI,
    )
    sidebar_username_text = ft.Text(
        cfg["username"], size=13, weight=ft.FontWeight.W_600,
        color=TEXT, font_family=FONT_MONO,
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
    )

    # --- Account popup: compact avatar, upload/remove picture, username ---
    # Ultra-compact on purpose (2026-10-26 user ask): the popup's top section
    # is a single short strip now, so the settings below get the height.
    profile_dialog_avatar = ft.CircleAvatar(
        foreground_image_src=_current_avatar_src(cfg["username"]),
        radius=24,
        bgcolor=SURFACE_HI,
    )
    # Little animated companion perched on the avatar's shoulder - pure
    # decoration, no state of its own, so it's just an Image placed via
    # Stack rather than threaded through refresh_avatars()/cfg like the
    # actual profile picture is.
    profile_parrot = ft.Image(
        src="parrot.gif", width=20, height=23, fit=ft.BoxFit.CONTAIN,
    )
    profile_avatar_with_parrot = ft.Stack(
        [
            ft.Container(content=profile_dialog_avatar, width=48, height=48),
            ft.Container(
                content=profile_parrot,
                left=31, top=-4,  # perched over the avatar's top-right edge
            ),
        ],
        width=54, height=52,
    )
    profile_dialog_username = ft.Text(
        cfg["username"], size=16, color=TEXT, font_family=FONT_BODY,
        weight=ft.FontWeight.W_600, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
    )
    profile_pfp_status = ft.Text("", size=12, color=TEXT_DIM, visible=False)
    skin_section_container = ft.Container()

    def refresh_avatars():
        """Keep the profile pictures and displayed names in sync."""
        src = _current_avatar_src(cfg["username"])
        sidebar_avatar.foreground_image_src = src
        profile_dialog_avatar.foreground_image_src = src
        sidebar_username_text.value = cfg["username"]
        profile_dialog_username.value = cfg["username"]
        for control in (sidebar_avatar, profile_dialog_avatar,
                        sidebar_username_text, profile_dialog_username):
            thread_safe_ui.refresh(control)
        if skin_section_container.content is not None:
            skin_section_container.content.wardrobe.refresh_username()

    _pfp_busy = {"value": False}

    def _refresh_account_picture():
        profile_pfp_status.visible = bool(profile_pfp_status.value)
        for control in (profile_pfp_upload_btn, profile_pfp_remove_btn):
            target = getattr(control, "cubeon_keyboard_button", None)
            if target is not None:
                target.disabled = control.disabled
                thread_safe_ui.refresh(target)
        thread_safe_ui.refresh(account_pane)
        thread_safe_ui.refresh(sidebar_avatar)
        thread_safe_ui.refresh(sidebar_username_text)

    def handle_pfp_files(files):
        ft.context.disable_auto_update()
        if not files:
            return
        picked = files[0]
        with thread_safe_ui.TREE_LOCK:
            if _pfp_busy["value"]:
                return
            _pfp_busy["value"] = True
            profile_pfp_status.value = "Uploading..."
            profile_pfp_upload_btn.disabled = profile_pfp_remove_btn.disabled = True
            _refresh_account_picture()

        def finish(message):
            with thread_safe_ui.TREE_LOCK:
                _pfp_busy["value"] = False
                profile_pfp_status.value = message
                profile_pfp_upload_btn.disabled = profile_pfp_remove_btn.disabled = False
                _refresh_account_picture()

        def _work():
            try:
                core.set_profile_picture(picked.path)
                with thread_safe_ui.TREE_LOCK:
                    existed, previous = "profile_picture" in cfg, cfg.get("profile_picture")
                    cfg["profile_picture"] = "avatar.png"
                    try:
                        core.save_config(cfg)
                    except Exception:
                        if existed:
                            cfg["profile_picture"] = previous
                        else:
                            cfg.pop("profile_picture", None)
                        raise
                    refresh_avatars()
                message = "Profile picture updated."
            except ValueError as error:
                message = str(error)
            except Exception as error:
                message = f"Upload failed: {error}"
            finish(message)

        try:
            threading.Thread(target=_work, daemon=True, name="cubeon-pfp-upload").start()
        except Exception as error:
            finish(f"Couldn't start upload: {error}")

    def on_pfp_picked(e):
        # Old-Flet path: pick_files() ran synchronously and the result
        # arrives here via on_result. Not type-hinted as
        # ft.FilePickerResultEvent - that class doesn't exist on every
        # Flet build (e.g. it's gone in 0.86.x, which is otherwise the
        # pinned/tested version), and a hard annotation on it would crash
        # this function's definition at import time on those builds. See
        # run_file_picker()'s docstring in cubeon/config.py for the same
        # version-spanning reasoning.
        handle_pfp_files(e.files)

    pfp_file_picker = ft.FilePicker()
    pfp_file_picker.on_result = on_pfp_picked

    # Same version-spanning registration dance used for the skin uploader's
    # FilePicker in skin_tab.py - newer Flet self-registers Services,
    # older Flet needs the explicit page.overlay append.
    _pfp_registered = False
    _services_list = getattr(page, "_services", None)
    _already_registered = (
        _services_list is not None
        and hasattr(_services_list, "_services")
        and pfp_file_picker in _services_list._services
    )
    _register_fn = getattr(page, "register_service", None)
    if _already_registered:
        _pfp_registered = True
    elif callable(_register_fn):
        try:
            _register_fn(pfp_file_picker)
            _pfp_registered = True
        except Exception:
            _pfp_registered = False
    if not _pfp_registered:
        try:
            if pfp_file_picker not in page.overlay:
                page.overlay.append(pfp_file_picker)
        except Exception:
            pass

    def open_pfp_picker(e=None):
        run_file_picker(
            page, pfp_file_picker,
            on_files=handle_pfp_files,
            dialog_title="Choose a profile picture",
            allow_multiple=False,
            allowed_extensions=["png", "jpg", "jpeg", "webp", "gif", "bmp"],
        )

    # Skin FilePicker - created and registered once here (same pattern as
    # pfp_file_picker above), then passed into build_skin_section() on every
    # rebuild instead of letting that function create its own each time.
    skin_file_picker = ft.FilePicker()

    _skin_registered = False
    _skin_services_list = getattr(page, "_services", None)
    _skin_already_registered = (
        _skin_services_list is not None
        and hasattr(_skin_services_list, "_services")
        and skin_file_picker in _skin_services_list._services
    )
    if _skin_already_registered:
        _skin_registered = True
    elif callable(_register_fn):
        try:
            _register_fn(skin_file_picker)
            _skin_registered = True
        except Exception:
            _skin_registered = False
    if not _skin_registered:
        try:
            if skin_file_picker not in page.overlay:
                page.overlay.append(skin_file_picker)
        except Exception:
            pass

    # Cape FilePicker - same create-and-register-once pattern as the skin
    # picker above. The skin section rebuilds on every Profile open, so the
    # cape uploader (like the skin one) must reuse a single shared, already-
    # registered picker rather than making a fresh one each rebuild (only the
    # first registration ever receives results - see build_skin_section()).
    cape_file_picker = ft.FilePicker()

    _cape_registered = False
    _cape_services_list = getattr(page, "_services", None)
    _cape_already_registered = (
        _cape_services_list is not None
        and hasattr(_cape_services_list, "_services")
        and cape_file_picker in _cape_services_list._services
    )
    if _cape_already_registered:
        _cape_registered = True
    elif callable(_register_fn):
        try:
            _register_fn(cape_file_picker)
            _cape_registered = True
        except Exception:
            _cape_registered = False
    if not _cape_registered:
        try:
            if cape_file_picker not in page.overlay:
                page.overlay.append(cape_file_picker)
        except Exception:
            pass

    def on_remove_pfp(e=None):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if _pfp_busy["value"] or not cfg.get("profile_picture"):
                return
            previous = cfg["profile_picture"]
            try:
                core.clear_profile_picture(cfg)
            except Exception:
                cfg["profile_picture"] = previous
                logging.getLogger(__name__).warning("pfp removal failed", exc_info=True)
                profile_pfp_status.value = "Couldn't remove the profile picture."
            else:
                refresh_avatars()
                profile_pfp_status.value = "Profile picture removed."
            _refresh_account_picture()

    def _username_field(*, autofocus=False):
        return ft.TextField(
            value=cfg["username"], label=i18n.t("Username"), autofocus=autofocus,
            border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
            label_style=ft.TextStyle(color=TEXT_DIM),
            text_style=ft.TextStyle(font_family=FONT_MONO),
            bgcolor=SURFACE_HI, border_radius=RADIUS, suffix_icon=ft.Icons.EDIT_ROUNDED,
        )

    profile_username_field = _username_field()

    # Debounce Settings edits so only the latest validated name is saved and
    # published to cosmetics and friends. The stable account UUID is unchanged.
    _name_state = {"timer": None, "pending": None, "field": None, "generation": 0}
    _name_lock = threading.RLock()
    _name_sync_lock = threading.Lock()

    def _name_validate_into(field):
        name = (field.value or "").strip()
        ok, err = core.validate_username(name)
        field.error = None if ok else err
        return ok, name

    def _publish_username(generation=None, *, field=None):
        with thread_safe_ui.TREE_LOCK, _name_lock:
            if generation is None:
                generation = _name_state["generation"]
            if generation != _name_state["generation"]:
                return False
            retry_on_submit = field is None
            if retry_on_submit:
                field = _name_state.get("field")
            if field is None:
                return False
            ok, name = _name_validate_into(field)
            if not ok or name == cfg.get("username"):
                thread_safe_ui.refresh(field)
                return ok
            candidate = dict(cfg)
            candidate["username"] = name
            try:
                core.save_config(candidate)
            except Exception:
                field.error = "Couldn't save the username. Try again."
                if retry_on_submit:
                    _name_state["pending"] = _publish_username
                thread_safe_ui.refresh(field)
                return False
            cfg["username"] = name
            field.value = name
            field.error = None
            thread_safe_ui.refresh(field)
            if field is not profile_username_field:
                profile_username_field.value = name
                profile_username_field.error = None
                thread_safe_ui.refresh(profile_username_field)
            if friends_service is not None:
                try:
                    friends_service.reconcile_username()
                except Exception:
                    logging.getLogger(__name__).debug("username reconciliation failed", exc_info=True)
            refresh_avatars()
        with _name_sync_lock:
            with _name_lock:
                if generation != _name_state["generation"]:
                    return True
                sync_cfg = dict(cfg)
            core.sync_local_skin_to_csl(sync_cfg)
            core.sync_local_cape_to_csl(sync_cfg)
            with _name_lock:
                if generation != _name_state["generation"]:
                    return True
                for key in ("csl_synced_name", "csl_synced_cape_name"):
                    if key in sync_cfg:
                        cfg[key] = sync_cfg[key]
                core.save_config(cfg)

        def _warn_if_contested():
            time.sleep(3.0)
            try:
                with _name_lock:
                    if generation == _name_state["generation"] and core.name_contested():
                        set_status("Note: another Cubeon player recently used "
                                   "this name - others may see their skin on it.")
            except Exception:
                logging.getLogger(__name__).warning("background worker error", exc_info=True)
        threading.Thread(target=_warn_if_contested, daemon=True,
                         name="cubeon-name-contested-check").start()
        return True

    def _cancel_pending_name():
        with _name_lock:
            t = _name_state.get("timer")
            if t:
                t.cancel()
            _name_state["timer"] = None
            _name_state["pending"] = None
            _name_state["generation"] += 1

    def _fire_pending_name(e=None, generation=None):
        with _name_lock:
            if generation is not None and generation != _name_state["generation"]:
                return
            pub = _name_state.get("pending")
            if not pub:
                return
            generation = _name_state["generation"]
            t = _name_state.get("timer")
            if t:
                t.cancel()
            _name_state["pending"] = None
            _name_state["timer"] = None
        pub(generation)

    def on_name_keystroke(field):
        with thread_safe_ui.TREE_LOCK, _name_lock:
            _name_validate_into(field)
            _cancel_pending_name()
            _name_state["field"] = field
            generation = _name_state["generation"]
            t = threading.Timer(1.2, lambda: _fire_pending_name(generation=generation))
            t.daemon = True
            _name_state["timer"] = t
            _name_state["pending"] = _publish_username
            t.start()
        thread_safe_ui.refresh(field)

    profile_username_field.on_change = lambda e=None: on_name_keystroke(profile_username_field)
    profile_username_field.on_blur = _fire_pending_name
    profile_username_field.on_submit = _fire_pending_name

    def _open_wardrobe_username(e=None):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if any(getattr(dialog, "data", None) == "wardrobe-username-dialog"
                   for dialog in cubeon_dialogs._dialog_stack(page) or ()):
                return
            field = _username_field(autofocus=True)

            def save(_event):
                ft.context.disable_auto_update()
                with thread_safe_ui.TREE_LOCK, _name_lock:
                    if save_button.disabled:
                        return
                    save_button.disabled = cancel_button.disabled = field.disabled = True
                    thread_safe_ui.refresh(dialog)
                    _cancel_pending_name()
                    generation = _name_state["generation"]
                try:
                    if _publish_username(generation, field=field):
                        _close_dialog(dialog)
                finally:
                    with thread_safe_ui.TREE_LOCK:
                        save_button.disabled = cancel_button.disabled = field.disabled = False
                        thread_safe_ui.refresh(dialog)

            field.on_submit = save
            save_button = ft.FilledButton(i18n.t("Save"), on_click=save)
            cancel_button = ft.TextButton(i18n.t("Cancel"), on_click=lambda _: _close_dialog(dialog))
            dialog = ft.AlertDialog(
                modal=True, bgcolor=SURFACE, data="wardrobe-username-dialog",
                title=ft.Text(i18n.t("Change player name"), size=18, font_family=FONT_DISPLAY),
                content=ft.Container(field, width=300),
                actions=[cancel_button, save_button],
                actions_alignment=ft.MainAxisAlignment.END,
            )
            _open_dialog(dialog)

    # Keep the same Wardrobe previews, grids and selection across instances.
    # Only the companion-mod guidance depends on the Play selection.

    profile_viewport = {"height": None}

    def _wardrobe_running_dirs():
        with thread_safe_ui.TREE_LOCK:
            return tuple(dict.fromkeys(session["game_dir"] for session in state["running_sessions"].values()
                                       if session.get("game_dir") and session.get("loader") in {"fabric", "quilt"}))

    def rebuild_skin_section():
        mc_version = version_dropdown.value or cfg.get("last_version")
        mc_loader = state.get("mod_loader")
        section = skin_section_container.content
        if section is not None:
            section.wardrobe.set_instance(mc_version, mc_loader)
            return
        from ui.skin_tab import build_skin_section

        section = build_skin_section(
            page, cfg,
            section_label=section_label, pixel_divider=pixel_divider,
            **THEME,
            mc_version=mc_version,
            mc_loader=mc_loader,
            file_picker=skin_file_picker,
            cape_file_picker=cape_file_picker,
            assets_dir=resolve_assets_dir(),
            measure_viewport=thread_safe_ui.has_ui_loop(page),
            on_edit_username=_open_wardrobe_username,
            live_game_dirs=_wardrobe_running_dirs,
        )
        with thread_safe_ui.TREE_LOCK:
            if skin_section_container.content is not None:
                return
            skin_section_container._pending_mount = True
            resize = getattr(section, 'set_viewport_height', None)
            if resize is not None:
                resize(profile_viewport["height"])
            skin_section_container.content = section
            section.wardrobe.refresh_username()
        section.wardrobe.set_instance(version_dropdown.value or cfg.get("last_version"),
                                     state.get("mod_loader"))
        return True

    # Profile tab content - a plain scrollable column like every other tab,
    # using the full content width instead of a fixed centered column.
    #
    # Layout: a header CARD laid out as one horizontal row -
    #   [ avatar ]  [ name + "Cubeon Profile" + username field ]  [ picture actions ]
    # then the in-game skin card below it. Left-aligned and side-by-side
    # rather than the old centered stack.
    profile_pfp_upload_btn = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.UPLOAD_ROUNDED, color=TEXT_DIM, size=15),
                ft.Text(i18n.t("Upload profile picture"), color=TEXT, weight=ft.FontWeight.W_600, size=12),
            ],
            alignment=ft.MainAxisAlignment.CENTER, spacing=6, tight=True,
        ),
        bgcolor=SURFACE_HI, border_radius=RADIUS,
        height=36, padding=ft.Padding.symmetric(horizontal=12),
        ink=False, on_click=open_pfp_picker,
        tooltip=theme.hover_hint("Choose a profile picture for your Cubeon account"),
    )
    profile_pfp_remove_btn = ft.Container(
        content=ft.Row([ft.Text(i18n.t("Remove picture"), color=TEXT_DIM,
                                weight=ft.FontWeight.W_500, size=12)], tight=True),
        border_radius=RADIUS,
        height=36, padding=ft.Padding.symmetric(horizontal=12),
        ink=False, on_click=on_remove_pfp,
        tooltip=theme.hover_hint("Remove your Cubeon profile picture"),
    )

    # -----------------------------------------------------------------
    # COSMETICS TAB (the old Profile tab): skins, capes and hats. The
    # identity card (avatar, username, profile picture) moved out of here
    # into the Account dialog behind the top bar's person icon - cosmetics
    # and account are different questions and now get different surfaces.
    #
    # Like the Mods/Stats/Settings tabs, the tab is a plain padded column on
    # the page canvas - NOT wrapped in its own bordered SURFACE card. That
    # extra card was the outer half of the old "box in a box" look (every
    # stage/tile was then a second solid box); the panes now paint their own
    # translucent CARD_FILL wells, so the canvas is the only frame.
    # -----------------------------------------------------------------
    profile_tab = ft.Column(
        [skin_section_container],
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )

    def _resize_cosmetics_picker(event):
        ft.context.disable_auto_update()
        if not event.height or event.height <= 0:
            return
        with thread_safe_ui.TREE_LOCK:
            profile_viewport["height"] = event.height
            resize = getattr(skin_section_container.content, 'set_viewport_height', None)
            if resize is not None:
                resize(event.height)

    profile_tab.on_size_change = _resize_cosmetics_picker

    # -----------------------------------------------------------------
    # Retained overlay controls for the Account close and resize paths.
    #
    # Two overlay Containers:
    #   account_scrim  full-window dim; fades in/out, a click closes
    #   account_panel  full-window transparent wrapper with
    #                  `alignment=CENTER`; the actual card is its content, so
    #                  the popup stays centered at any window size without
    #                  reading page.width (which is not available at build
    #                  time and is None on the headless driver).
    #
    #   Close: _close_account_panel()  (scrim click, ✕, Escape)
    #
    # Close detail: the scrim fades out (200ms) and is hidden by a timer just
    # after the fade ends. Leaving it visible at opacity 0 would keep it
    # swallowing every click on the launcher - so the timer matters. Its
    # update goes through thread_safe_ui because it fires on a timer thread.
    # -----------------------------------------------------------------
    # The popup fills most of the window instead of being a fixed small card
    # (user ask, 2026-10-26: "why the fuck is settings pop up have a fixed
    # size? its so small even if my window is big"). These are the maximums;
    # _account_panel_size() scales them to the live window and caps them so
    # the card never touches an edge.
    ACCOUNT_PANEL_W = 980
    ACCOUNT_PANEL_H = 720
    ACCOUNT_PANEL_MIN_W = 640
    ACCOUNT_PANEL_MIN_H = 480
    # Fraction of the window the card may use, and the gap it keeps from the
    # window edge.
    ACCOUNT_PANEL_W_RATIO = 0.88
    ACCOUNT_PANEL_H_RATIO = 0.90
    ACCOUNT_PANEL_MARGIN = 28
    # A popup reads as a floating sheet, so it gets a slightly softer corner
    # than the in-page cards (RADIUS_LG) and a deep shadow.
    ACCOUNT_PANEL_RADIUS = 20
    account_badges = ft.Row(spacing=4, tight=True, visible=False)
    account_badge_state = {"generation": 0}

    def _account_panel_is_open():
        return bool(account_panel.visible)

    def _account_panel_size():
        """Fit the card inside the live window, with sane fallbacks.

        The headless driver has no page.width/height, so the defaults above
        are used there; on a real page the card takes ~88% of the width and
        ~90% of the height, capped by the maximums. That is what makes it feel
        like a real settings window on a big monitor instead of a tiny fixed
        box.
        """
        try:
            win_w = int(getattr(page, "width", 0) or 0)
            win_h = int(getattr(page, "height", 0) or 0)
        except Exception:
            win_w = win_h = 0
        width = ACCOUNT_PANEL_W
        height = ACCOUNT_PANEL_H
        if win_w > 0:
            width = min(ACCOUNT_PANEL_W,
                        max(ACCOUNT_PANEL_MIN_W,
                            int(win_w * ACCOUNT_PANEL_W_RATIO)))
            width = min(width, max(ACCOUNT_PANEL_MIN_W,
                                   win_w - ACCOUNT_PANEL_MARGIN * 2))
        if win_h > 0:
            height = min(ACCOUNT_PANEL_H,
                         max(ACCOUNT_PANEL_MIN_H,
                             int(win_h * ACCOUNT_PANEL_H_RATIO)))
            height = min(height, max(ACCOUNT_PANEL_MIN_H,
                                     win_h - ACCOUNT_PANEL_MARGIN * 2))
        return width, height

    def _close_account_panel(e=None):
        # Fade the card out with the scrim, then unmount it so it cannot eat
        # clicks while invisible (the same failure mode the scrim had).
        state["account_open"] = False
        account_badge_state["generation"] += 1
        generation = account_badge_state["generation"]
        account_panel.opacity = 0
        account_scrim.opacity = 0

        def _retire_scrim():
            with thread_safe_ui.TREE_LOCK:
                # Reopening may still have opacity 0 during its entrance.
                # Generation/state, rather than opacity, owns this timer.
                if (state["account_open"] or
                        account_badge_state["generation"] != generation):
                    return
                try:
                    account_panel.visible = False
                    account_scrim.visible = False
                    thread_safe_ui.refresh(account_panel)
                    thread_safe_ui.refresh(account_scrim)
                except Exception:
                    pass  # a late hide must never surface as an error

        retire = threading.Timer(0.25, _retire_scrim)
        retire.daemon = True
        retire.start()
        # Per-control diff, NOT page.update(): a whole-page update re-syncs
        # every control in the tree (all tabs, the console, everything) -
        # visually a full-app reload and the direct cause of the jank when
        # toggling the popup. Diffing just these two overlays paints the
        # fade alone.
        thread_safe_ui.refresh(account_scrim)
        thread_safe_ui.refresh(account_panel)

    account_scrim = ft.Container(
        bgcolor=ft.Colors.with_opacity(0.62, "#000000"),
        left=0, top=0, right=0, bottom=0,
        opacity=0,
        visible=False,
        ink=False,
        on_click=_close_account_panel,
        animate_opacity=ft.Animation(180),
    )

    account_card = ft.Container(
        bgcolor=SURFACE,
        width=ACCOUNT_PANEL_W,
        height=ACCOUNT_PANEL_H,
        border=ft.border.Border.all(1, BORDER),
        border_radius=ft.BorderRadius(
            top_left=ACCOUNT_PANEL_RADIUS, top_right=ACCOUNT_PANEL_RADIUS,
            bottom_left=ACCOUNT_PANEL_RADIUS, bottom_right=ACCOUNT_PANEL_RADIUS),
        shadow=ft.BoxShadow(
            blur_radius=36,
            spread_radius=2,
            color=ft.Colors.with_opacity(0.55, "#000000"),
            offset=ft.Offset(0, 14),
        ),
        padding=ft.padding.Padding.only(left=24, right=24, top=24, bottom=16),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        # Filled in once the Settings control tree exists (see
        # _build_account_settings_body below): account on top, settings below.
        content=ft.Column([], spacing=0, expand=True),
    )

    # Full-window, transparent wrapper. A non-positioned child in Flet's
    # overlay Stack would use the Stack's own alignment; explicitly anchoring
    # the wrapper to all four edges and centering its content is unambiguous
    # and works on every Flet build this repo supports.
    account_panel = ft.Container(
        left=0, top=0, right=0, bottom=0,
        alignment=ft.Alignment.CENTER,
        visible=False,
        opacity=1,
        animate_opacity=ft.Animation(180),
        content=account_card,
    )
    page.overlay.extend([account_scrim, account_panel])

    def _scan_account_badges(generation):
        try:
            counts = cubeon_library_stats.collect_library()
            badges = build_badges(cubeon_milestones.load_state(), counts)
        except Exception:
            return
        with thread_safe_ui.TREE_LOCK:
            if generation != account_badge_state["generation"]:
                return
            account_badges.controls[:] = badges
            account_badges.visible = bool(badges)
        thread_safe_ui.refresh(account_badges)

    def _request_account_badges():
        with thread_safe_ui.TREE_LOCK:
            account_badge_state["generation"] += 1
            generation = account_badge_state["generation"]
        threading.Thread(target=_scan_account_badges, args=(generation,), daemon=True,
                         name="ux-account-badges").start()

    def _on_page_resize(e=None):
        """Keep the popup fitted to the window while it is open.

        The card is sized on open, but a maximized window (or a drag-resize)
        must not leave it small - that was the user's complaint about the
        fixed size. Only the card geometry changes; no rebuild, no page.update.
        """
        ft.context.disable_auto_update()
        try:
            chrome_backdrop.resize(float(page.width), float(page.height))
            _update_backdrop()
            with thread_safe_ui.TREE_LOCK:
                previous_size = launcher_layout.content_size()
                if launcher_layout.resize(float(page.width), float(page.height)):
                    thread_safe_ui.refresh(nav_slider.layer)
                cubeon_toast.place_history(page, launcher_layout.bar_edge, rtl=bool(getattr(page, "rtl", False)))
                size = launcher_layout.content_size()
                if size != previous_size:
                    finished = tab_reveal.finish()
                    _tab_layer(active_tab['value']).viewport.open(size)
                    if finished:
                        _on_tab_reveal_finished()
                    else:
                        thread_safe_ui.refresh(tab_switcher)
                _fit_play(launcher_layout)
        except (NameError, TypeError, AttributeError):
            pass  # Play is built later; native viewport updates also fit it.
        for preview in tuple(getattr(page, "_cubeon_appearance_previews", ())):
            preview.resize(preview._available_width)
        if not _account_panel_is_open():
            return
        try:
            card_w, card_h = _account_panel_size()
            account_card.width = card_w
            account_card.height = card_h
            thread_safe_ui.refresh(account_card)
        except Exception:
            pass

    try:
        page.on_resize = _on_page_resize
    except Exception:
        pass  # a driver/stub page without the event still works

    def refresh_profile_tab():
        """Prepare the retained Wardrobe for the current Play instance."""
        rebuild_skin_section()
        with thread_safe_ui.TREE_LOCK:
            if (state.get('active_tab') == 'profile'
                    and getattr(skin_section_container, '_pending_mount', False)):
                skin_section_container._pending_mount = False
                thread_safe_ui.refresh(skin_section_container)

    # Brand mark - the cube icon and wordmark, mounted at the top bar above the
    # content (2026-10-26: it used to sit in the sidebar, which is a compact
    # icon rail now). (The Minecraft-style nametag that used to ride after the
    # wordmark is gone - the player's name lives in the Account dialog.)
    sidebar_brand = ft.Row(
        [
            ft.Image(src="cube.svg", width=24, height=24, fit=ft.BoxFit.CONTAIN),
            ft.Text("Cubeon", size=17, color=TEXT, font_family=FONT_DISPLAY),
        ],
        spacing=12, tight=True,
    )

    # Compact left icon rail (nav + Account/Settings) and the branded top bar
    # above the content. The top bar is always drawn now (the logo lives there,
    # 2026-10-26) and doubles as the title bar under the custom frame. The
    # dev-only UI inspector toggle is built into the sidebar.
    sidebar, sidebar_art, orient_sidebar = _build_sidebar()
    top_bar, top_bar_art, orient_top_bar = _build_top_bar()

    # -----------------------------------------------------------------
    # PLAY TAB - the main "Play" tab content
    # -----------------------------------------------------------------

    # --- UI elements for the Play tab ---

    # Dropdown to select a Minecraft version (installed or available online)
    version_dropdown = ft.Dropdown(
        label=i18n.t("Version"),
        border_color=BORDER,
        focused_border_color=ACCENT,
        color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM),
        bgcolor=SURFACE_HI,
        border_radius=RADIUS,
        height=48,
        options=[],  # Will be populated later
        on_select=lambda e: on_version_selected(),  # Called when user picks a version
    )

    # Ordered list of loader ids backing the segmented switcher below - Vanilla
    # plus every mod loader launcher_core knows how to install (Fabric, Quilt,
    # Forge, NeoForge). Index in this list == selected_index on the control.
    LOADER_IDS = list(core.SUPPORTED_LOADERS.keys())

    # Per-segment label controls, kept around so we can restyle them once we
    # actually know (installed / available / unsupported) for the currently
    # selected version, instead of a static row of plain text.
    loader_segment_labels = [
        ft.Text(core.SUPPORTED_LOADERS[lid], color=TEXT if i == 0 else TEXT_DIM,
                 size=12.5, weight=ft.FontWeight.W_700 if i == 0 else ft.FontWeight.W_500)
        for i, lid in enumerate(LOADER_IDS)
    ]
    # Small dot under each label - green once we've confirmed that loader is
    # already installed for the selected version, hollow/dim otherwise.
    loader_segment_dots = [
        ft.Container(width=5, height=5, border_radius=RADIUS, bgcolor=ft.Colors.with_opacity(0, ACCENT))
        for _ in LOADER_IDS
    ]
    loader_segment_columns = [
        ft.Column([loader_segment_labels[i], loader_segment_dots[i]],
                   horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=4, tight=True)
        for i in range(len(LOADER_IDS))
    ]

    loader_status_text = ft.Text("", size=11, color=TEXT_DIM, visible=False,
                                 max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

    # READ-ONLY loader readout (2026-10-26 user ask: "we cannot change the
    # modloader on startup... when downloading we select a modloader and we
    # have to stick with it on the installation"). The switcher below is kept
    # only as an internal mirror of state["mod_loader"] for the launch path;
    # it is NOT mounted. This label is what the Play card shows.
    loader_readout = ft.Text("Vanilla", size=14, color=TEXT,
                             weight=ft.FontWeight.W_700)

    def _paint_loader_readout():
        """Show the selected INSTANCE's real loader, never a switchable choice."""
        loader = state.get("mod_loader") or "vanilla"
        label = core.SUPPORTED_LOADERS.get(loader, "Vanilla")
        loader_readout.value = label
        # Internal mirror only. The visible readout is the compact hero tag.

    # Performance/tweaks: the Play-menu toggle (moved out of Settings on 2026-10-15).
    # Normal defaults apply once. Opt-in sync enforces video settings on every
    # launch; OFF restores unchanged values from the per-instance backup.
    fps_boost_switch = ft.Switch(
        value=bool(cfg.get("fps_boost_enabled", True)),
        active_color=ACCENT,
    )

    def on_fps_boost_change(e):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            previous = cfg.get("fps_boost_enabled", True)
            cfg["fps_boost_enabled"] = bool(fps_boost_switch.value)
            try:
                core.save_config(cfg)
            except Exception:
                cfg["fps_boost_enabled"] = previous
                fps_boost_switch.value = previous
                set_status("Couldn't save Performance/tweaks settings. Try again.")
            else:
                set_status("Performance/tweaks " +
                           ("on - performance settings at next launch" if fps_boost_switch.value
                            else "off - previous graphics restored at next launch"))
            fps_boost_options.disabled = not bool(fps_boost_switch.value)
            thread_safe_ui.refresh(fps_boost_tile)

    fps_boost_switch.on_change = on_fps_boost_change
    from ui.fps_boost import build_boost_options
    fps_boost_options = build_boost_options(
        cfg, core.save_config, lambda message: set_status(message), accent=ACCENT, text_color=TEXT_DIM)
    # build_boost_options returns Sync game settings followed by its optional
    # performance-mod menu. The latter only applies to modded profiles.
    fps_boost_mod_menu = fps_boost_options.controls[1]

    # Switcher between Vanilla and each supported mod loader. The selected
    # segment is marked by a subtle green wash behind it plus green, semibold
    # label text; the inactive segments stay clearly readable (TEXT_DIM). The
    # small dot under a label is NOT the selection marker - it only records
    # "already installed for this version".
    loader_toggle = ft.CupertinoSlidingSegmentedButton(
        selected_index=0,  # index into LOADER_IDS
        thumb_color=ACCENT_DEEP,  # near-black green - selected background
        bgcolor=SURFACE_HI,
        padding=4,
        controls=loader_segment_columns,
        on_change=lambda e: on_loader_toggle_change(e.control.selected_index),
    )

    # Cache of the last support/installed check, keyed by version id, so
    # re-visiting a version you've already checked this session doesn't
    # re-hit the network every time.
    loader_check_cache: dict[str, dict[str, tuple[bool, bool]]] = {}

    def style_loader_segments(support: "dict[str, tuple[bool, bool]] | None"):
        """Repaints each segment's label/dot based on a support map of
        {loader_id: (supported, installed)}. A None map means "not checked
        yet" - every segment is shown at full opacity with no dot, since we
        don't yet know better and shouldn't guess.

        Dimming rule (one rule, no special cases): a segment is dimmed ONLY
        when it's actually unusable - either the loader isn't supported for
        this version, or it's unsupported-and-uninstalled. A version being
        installed does NOT dim the other segments: the switcher stays
        clickable (on_loader_toggle_change allows switching loaders for an
        installed version - it just re-launches under that loader), so
        painting them as if disabled made the whole pill look broken.
        Selected segment always reads bright on the thumb."""
        for i, lid in enumerate(LOADER_IDS):
            label = loader_segment_labels[i]
            dot = loader_segment_dots[i]
            is_selected = (i == loader_toggle.selected_index)
            # ONE selected style: bright bold text on the thumb. Everything
            # else is dim. (The old accent-coloured selection + a separate
            # "installed" dot made it unclear which one was actually chosen.)
            label.color = TEXT if is_selected else TEXT_DIM
            label.weight = ft.FontWeight.W_700 if is_selected else ft.FontWeight.W_500
            dot.bgcolor = ft.Colors.with_opacity(0, ACCENT)   # dot retired
            name = core.SUPPORTED_LOADERS[lid]
            if support is None or lid == "vanilla":
                label.opacity = 1
                label.value = name
                continue
            supported, installed = support.get(lid, (True, False))
            label.opacity = 1 if (supported or installed) else 0.45
            # A check after the name = already installed for this version, so
            # switching to it goes straight to Play instead of downloading.
            label.value = f"{name} \u2713" if installed else name
        # The switcher is one control; repaint just it instead of diffing the
        # whole page (this runs on every version selection).
        thread_safe_ui.refresh(loader_toggle)

    def _paint_loader_region():
        """Repaint the loader readout and its one-line status slot only.

        The selection path used to call ``page.update()`` here, re-diffing the
        whole tree two or three times per instance-row click.
        """
        _paint_loader_readout()
        thread_safe_ui.refresh(loader_status_text)

    def refresh_loader_support(version_id):
        """Runs in the background: checks every loader's support + installed
        status for version_id, then repaints the switcher. This is what makes
        the switcher "real" - it reflects the actual state of the selected
        version instead of always looking the same regardless of context.

        The loader is only a choice at install time: once version_id is
        already installed, we detect which loader (if any) it was installed
        with, snap the switcher to it. For a not-yet-installed version, the
        switcher stays free to pick from.

        The four network checks run in PARALLEL (one thread per loader):
        serially they take ~4s of "Checking..." with the toggle disabled,
        which read as the launcher being stuck. In parallel the whole check
        is as fast as the slowest loader (~1-2s), and repeats are served
        from the session cache instantly."""
        if not version_id:
            style_loader_segments(None)
            loader_status_text.visible = False
            _paint_loader_region()
            return

        if rust_engine.is_instance(version_id):
            state["mod_loader"] = "vanilla"
            loader_toggle.selected_index = 0
            loader_toggle.disabled = True
            loader_status_text.visible = False
            _paint_loader_region()
            return

        already_installed = version_id in state["installed"]

        cached = loader_check_cache.get(version_id)
        if cached:
            if already_installed:
                lock_loader_to_installed(version_id, cached)
            else:
                loader_toggle.disabled = False
            style_loader_segments(cached)
            loader_status_text.visible = False
            _paint_loader_region()
            return

        loader_toggle.disabled = True
        loader_status_text.value = "Checking loader availability..."
        loader_status_text.visible = True
        _paint_loader_region()

        # Loader support/installed checks key off the numeric MC version, not
        # the raw dropdown id: when the selection is a loader-install row
        # ("fabric-loader-0.19.3-1.21.1"), the raw id would make every
        # installed-loader lookup miss and every support check answer
        # "unsupported" (same trap the launch path documents for itself).
        base_version = core.extract_mc_version(version_id) or version_id

        def worker():
            support: dict[str, tuple[bool, bool]] = {}
            results: dict[str, bool] = {}
            lock = threading.Lock()

            def check(lid):
                try:
                    supported = core.is_loader_supported(lid, base_version)
                except Exception:
                    supported = False
                with lock:
                    results[lid] = supported

            threads = [threading.Thread(target=check, args=(lid,), daemon=True)
                       for lid in LOADER_IDS if lid != "vanilla"]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            # If the user already moved on to a different version while this
            # was running, don't paint stale results over the new selection.
            # The cache is still written: the results are true for this
            # version regardless of what's selected now, and a later
            # re-selection gets them for free.
            stale = version_dropdown.value != version_id
            if stale:
                with lock:
                    loader_check_cache[version_id] = {
                        lid: (results.get(lid, False),
                              bool(core.find_installed_loader_version(state["installed"], lid, base_version)))
                        for lid in LOADER_IDS if lid != "vanilla"
                    }
                return

            support = {
                lid: (results.get(lid, False),
                      bool(core.find_installed_loader_version(state["installed"], lid, base_version)))
                for lid in LOADER_IDS if lid != "vanilla"
            }
            loader_check_cache[version_id] = support

            loader_status_text.visible = False
            if already_installed:
                # Already installed - the loader was decided at install time.
                # Detect which one and lock the switcher to it.
                lock_loader_to_installed(version_id, support)
                style_loader_segments(support)
                thread_safe_ui.refresh(loader_status_text)
                return

            loader_toggle.disabled = False
            style_loader_segments(support)
            # Keep the user's install-time choice; show unsupported explicitly.
            selected_id = LOADER_IDS[loader_toggle.selected_index]
            if not support.get(selected_id, (True, False))[0]:
                loader_status_text.value = (
                    f"{core.SUPPORTED_LOADERS[selected_id]} isn't available for this version.")
                loader_status_text.visible = True
            _paint_loader_region()

        threading.Thread(target=worker, daemon=True).start()

    def lock_loader_to_installed(version_id, support):
        """For a version that's already installed, figure out which loader
        (if any) it was installed with and snap the switcher to it. The
        switcher stays clickable (the handler allows a switch to Vanilla and
        a re-switch): only the SELECTION is pinned to the install truth, not
        the whole control. See on_loader_toggle_change."""
        # The selected version id (and, for an isolated pack, its sidecar) names
        # the loader this install actually runs. Do NOT inherit the switcher's
        # current value just because SOME loader is installed for the same base
        # version: a vanilla install and a `fabric-loader-...` sibling share a
        # base, and preferring "fabric" made the vanilla instance look modded -
        # the Mods tab then showed the Fabric profile and accepted installs for
        # a folder that cannot load them (2026-10-25 report).
        current = state.get("mod_loader")
        detected = None
        # A PENDING loader install (user armed Play to add Fabric/Quilt/Forge
        # to an installed vanilla version) outranks the on-disk truth: snap
        # to it so the re-run of refresh_loader_support doesn't undo the
        # choice, and let do_install_and_launch act on it.
        pending = state.get("pending_loader_install") or {}
        if (pending.get("version_id") == version_id
                and pending.get("loader") in LOADER_IDS):
            detected = pending["loader"]
        # An explicit switcher choice for THIS version (e.g. launch a Fabric
        # instance as Vanilla) also outranks the on-disk default.
        choice = state.get("loader_choice") or {}
        if (detected is None and choice.get("version_id") == version_id
                and choice.get("loader") in LOADER_IDS):
            detected = choice["loader"]
        if detected is None:
            try:
                meta = (state.get("installed_meta") or {}).get(version_id) or {}
                detected = instance_info.describe(
                    version_id, meta, None, with_mods=False, play_store={}
                ).get("loader")
            except Exception:
                detected = None
        # Safety net if the descriptor could not be read: only then fall back
        # to the currently selected loader when it is genuinely installed.
        if detected is None and current and support.get(current, (False, False))[1]:
            detected = current
        # Last resort: a bare mc_version in installed_ids means a vanilla
        # (loader-less) install. Vanilla is always supported and appears in
        # LOADER_IDS, so check it explicitly if nothing was detected above.
        if detected is None and "vanilla" in LOADER_IDS:
            if core.find_installed_loader_version(state["installed"], "vanilla", version_id):
                detected = "vanilla"
        if detected is None:
            for lid in LOADER_IDS:
                if lid == "vanilla":
                    continue
                if support.get(lid, (False, False))[1]:
                    detected = lid
                    break
        if detected in LOADER_IDS:
            loader_toggle.selected_index = LOADER_IDS.index(detected)
        else:
            # Fallback: keep the switcher on the first option. The state must
            # follow the switcher - assigning None here used to make the Mods
            # tab crash while formatting "None.title()" and dropped the loader
            # facet from Modrinth searches.
            loader_toggle.selected_index = 0
            detected = LOADER_IDS[0]
        state["mod_loader"] = detected
        # Keep the switcher clickable: the handler allows a one-way switch
        # back to Vanilla for an installed version, and snaps anything else.
        loader_toggle.disabled = False
        _paint_loader_readout()
        update_hero()
        update_pack_badge()

    def on_loader_toggle_change(idx):
        """Updates the state when the loader switcher changes, and refreshes
        everything that depends on it (mod list is per version+loader profile,
        and the play button availability can change since the loader may not
        be installed for the currently selected version)."""
        version_id = version_dropdown.value
        new_loader = LOADER_IDS[idx] if 0 <= idx < len(LOADER_IDS) else LOADER_IDS[0]
        if version_id and version_id in state["installed"]:
            # The loader choice was made at install time, but the switcher
            # isn't a trap: Vanilla is always allowed (the plain version is
            # on disk; launching it just skips the mods folder), and so is
            # any loader that's actually INSTALLED for this version (the
            # launch finds it and plays it - no reinstall). A loader that
            # would have to be installed fresh is ALSO allowed now - it just
            # arms the Play button to install it (mode "install_loader"),
            # exactly like picking a not-yet-downloaded version arms it to
            # download. The old code snapped the pill back with "pick it
            # before installing", which was a dead end: there was nothing to
            # pick, so a vanilla install could never gain Fabric.
            if new_loader == "vanilla":
                state["pending_loader_install"] = None
                state["loader_choice"] = {"version_id": version_id,
                                          "loader": "vanilla"}
                if state["mod_loader"] != "vanilla":
                    state["mod_loader"] = "vanilla"
                    loader_status_text.value = "Switched to Vanilla - mods won't load for this version."
                    loader_status_text.visible = True
                    style_loader_segments(loader_check_cache.get(version_id))
                    refresh_mods_list()
                    on_version_selected()
                    page.update()
                return
            cached_support = loader_check_cache.get(version_id)
            installed_loader = core.find_installed_loader_version(
                state["installed"], new_loader,
                core.extract_mc_version(version_id) or version_id)
            if installed_loader:
                state["pending_loader_install"] = None
                state["loader_choice"] = {"version_id": version_id,
                                          "loader": new_loader}
                state["mod_loader"] = new_loader
                loader_status_text.visible = False
                style_loader_segments(cached_support)
                refresh_mods_list()
                on_version_selected()
                update_hero()
                page.update()
                return
            # Supported but not installed: select it and arm Play to install.
            # lock_loader_to_installed (re-run on every version re-selection)
            # would otherwise snap straight back to the installed truth, so the
            # choice is recorded as a PENDING install it knows to respect.
            supported = True
            if cached_support is not None:
                supported = cached_support.get(new_loader, (True, False))[0]
            if not supported:
                loader_toggle.selected_index = max(0, LOADER_IDS.index(state["mod_loader"])) \
                    if state["mod_loader"] in LOADER_IDS else 0
                loader_status_text.value = f"{core.SUPPORTED_LOADERS[new_loader]} isn't available for this version."
                loader_status_text.visible = True
                thread_safe_ui.refresh(loader_toggle)
                thread_safe_ui.refresh(loader_status_text)
                return
            state["pending_loader_install"] = {"version_id": version_id,
                                               "loader": new_loader}
            state["loader_choice"] = {"version_id": version_id,
                                      "loader": new_loader}
            state["mod_loader"] = new_loader
            loader_status_text.value = (f"{core.SUPPORTED_LOADERS[new_loader]} will be "
                                        f"installed when you press Play.")
            loader_status_text.visible = True
            style_loader_segments(cached_support)
            refresh_mods_list()
            on_version_selected()   # recomputes the button (-> install_loader)
            update_hero()
            page.update()
            return
        state["pending_loader_install"] = None
        cached = loader_check_cache.get(version_id) if version_id else None
        if cached and not cached.get(new_loader, (True, False))[0]:
            # Block the switch outright - snap back and explain, rather than
            # letting the user pick something that will only fail later.
            loader_toggle.selected_index = max(0, LOADER_IDS.index(state["mod_loader"])) \
                if state["mod_loader"] in LOADER_IDS else 0
            loader_status_text.value = f"{core.SUPPORTED_LOADERS[new_loader]} isn't available for this version."
            loader_status_text.visible = True
            thread_safe_ui.refresh(loader_toggle)
            thread_safe_ui.refresh(loader_status_text)
            return
        loader_status_text.visible = False
        state["mod_loader"] = new_loader
        state["loader_choice"] = {"version_id": version_id,
                                  "loader": new_loader}
        style_loader_segments(cached)
        refresh_mods_list()
        on_version_selected()

    # Version catalogue filters live beside the New Instance version list.
    show_snapshots = ft.Checkbox(
        label="Snapshots", value=False, active_color=ACCENT,
        tooltip=theme.hover_hint("Include preview builds"), data="install-filter-snapshots",
        on_change=lambda e: refresh_version_list(online=True),
    )
    browse_online_row = ft.Row([show_snapshots])

    # --- Legacy versions + one-click version update ----------------------
    #
    # The normal catalogue includes modern versions plus exact 1.8.9, whose
    # Forge port ships Cubeon Client and CSL. Other older releases stay behind
    # the persisted Legacy preference; loader compatibility remains separate.
    state.setdefault("legacy_ok", bool(cfg.get("legacy_versions", False)))

    def _is_legacy_version(version_id):
        """True below 1.20 except supported 1.8.9 (numeric MC versions only - snapshots
        and unparseable ids are left alone; gating what we can't classify
        would hide playable versions on a parsing bug)."""
        mc = core.extract_mc_version(version_id) if version_id else None
        if not mc:
            return False
        try:
            parts = tuple(int(p) for p in mc.split(".")[:3])
        except ValueError:
            return False
        while len(parts) < 3:
            parts += (0,)
        return parts < (1, 20, 0) and parts != (1, 8, 9)

    legacy_note = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.HISTORY_ROUNDED, size=14, color=TEXT_DIM),
                ft.Text(
                    "Cubeon Client support varies by version and loader. "
                    "Forge 1.8.9 is available with Legacy off.",
                    size=12, color=TEXT_DIM, expand=True,
                ),
            ],
            spacing=8,
        ),
        visible=False,
    )

    def _set_legacy_ui(on):
        state["legacy_ok"] = on
        cfg["legacy_versions"] = on
        try:
            core.save_config(cfg)
        except Exception:
            pass
        legacy_note.visible = on
        legacy_btn.value = on

    def on_enable_legacy(e=None):
        _set_legacy_ui(bool(legacy_btn.value))
        refresh_version_list(online=True)

    legacy_btn = ft.Checkbox(
        label="Legacy", value=bool(state.get("legacy_ok")), active_color=ACCENT,
        tooltip=theme.hover_hint("Include older versions; 1.8.9 is already available. Client support varies."),
        data="install-filter-legacy", on_change=on_enable_legacy,
    )
    version_filters = ft.Row([show_snapshots, legacy_btn], spacing=12)

    # -----------------------------------------------------------------
    # THE VERSION PICKER - the dropdown's face and its search dialog.
    #
    # Online mode pulls in every release Mojang has ever shipped (600+
    # entries), so the raw dropdown became a wall of text nobody could scan.
    # The ft.Dropdown itself stays the source of truth (value/options - dozens
    # of code paths read and write it) but it is NOT mounted: a plain dropdown
    # can't hold a search box. Instead the compact button below opens a dialog
    # that filters its OWN snapshot of the list and only commits via a row
    # click - typing in the search box must never move the live selection or
    # kick off a download. The whole thing (rows grouped Installed / Available,
    # each tagged with its loader and release date) lives in ui/versions.py.
    # -----------------------------------------------------------------

    def _dropdown_label(val):
        """The friendly text for `val` - the option's own label when it has
        one, otherwise a readable name built from the id (never None while a
        value is set).

        An installed loader row ("fabric-loader-0.19.5-26.1.2") is a real
        instance the user can select from the version panel, but it is not always
        in the dropdown's option list - the online list is Mojang's, and a
        version installed after that list was built is missing from it too.
        Neither Flet nor the picker's label has a label to render then, so both
        fell back to the raw launch id: that is the "technical stuff like
        fabric loader 0.x" the user saw (2026-10-16).
        """
        for o in version_dropdown.options or []:
            if o.key == val:
                return (o.text or o.key).strip() or val
        if not val:
            return None
        # "fabric-loader-0.19.5-26.1.2" -> "26.1.2 (Fabric)"; already-friendly
        # ids ("1.20.1") come back unchanged.
        return core.suggest_friendly_name(str(val), str(val))

    def _ensure_version_option(version_id):
        """Make sure `version_id` is an option of its own dropdown.

        Flet renders a Dropdown whose value matches no option with the raw
        value as its text, so selecting a just-installed instance from "Jump
        back in" could show its technical launch id until some later refresh
        rebuilt the list. Adding the missing option keeps .value inside
        .options, which is the invariant the label and picker code assume.
        """
        if not version_id:
            return
        if any(o.key == version_id for o in (version_dropdown.options or [])):
            return
        meta = (state.get("installed_meta") or {}).get(version_id) or {}
        name = meta.get("display_name") or core.suggest_friendly_name(
            str(version_id), str(version_id))
        if rust_engine.is_instance(version_id):
            name = "26.3 (Rust · Beta)"
        mark = "⚠" if meta.get("incomplete") else "●"
        version_dropdown.options = list(version_dropdown.options or []) + [
            ft.dropdown.Option(key=version_id, text=f"{name}  {mark}")]
        thread_safe_ui.refresh(version_dropdown)

    def _remember_instance_selection(version_id):
        """Remember the exact installed instance, even without pressing Play."""
        if not version_id or version_id not in state["installed"] or cfg.get("last_version") == version_id:
            return
        previous = cfg.get("last_version")
        cfg["last_version"] = version_id
        try:
            core.save_config(cfg)
        except Exception:
            cfg["last_version"] = previous  # Allow a later selection/close to retry.
            logging.getLogger(__name__).warning("couldn't remember the selected instance", exc_info=True)

    def _pick_version(key, loader=None):
        """Select an installed instance, or download a new one with `loader`.

        The loader is chosen HERE, at download time, and then belongs to that
        installation (2026-10-26 user ask). Installed instances ignore
        `loader`: their loader comes from their own sidecar/id and is not
        switchable from the Play card any more.
        """
        _ensure_version_option(key)
        version_dropdown.value = key
        # Picking an instance is a fresh start: any explicit loader override
        # from a previous visit to this version no longer applies.
        state["loader_choice"] = None
        if key in state["installed"] and loader in (None, "vanilla"):
            meta = (state.get("installed_meta") or {}).get(key) or {}
            detected = instance_info.describe(
                key, meta, (cfg.get("version_labels") or {}).get(key),
                with_mods=False, play_store={})["loader"]
            state["pending_loader_install"] = None
            if detected in LOADER_IDS:
                state["mod_loader"] = detected
                loader_toggle.selected_index = LOADER_IDS.index(detected)
        else:
            # A not-yet-installed version: the chosen loader is armed for THIS
            # install. Vanilla needs no loader step; any other loader is
            # installed by do_install_and_launch after the base download.
            chosen = loader if loader in LOADER_IDS else "vanilla"
            state["mod_loader"] = chosen
            loader_toggle.selected_index = LOADER_IDS.index(chosen)
            state["pending_loader_install"] = (
                {"version_id": key, "loader": chosen}
                if chosen != "vanilla" else None)
        _select_version_ui()

    def _adopt_installed_instance(version_id, loader_id=None):
        """Make the launchable instance an install just produced the selected one.

        A loader install creates a SEPARATE version id (e.g.
        ``fabric-loader-0.19.5-1.21.11``) while the Play click that started it
        ran on the base vanilla row. Leaving the dropdown there is the
        "downloaded Fabric but got vanilla" report: the next Play - and the next
        launcher start through ``cfg["last_version"]`` - launched the vanilla
        row, and the Mods tab read the vanilla profile. Switch to the instance
        that was actually installed/selected, and persist it.

        Runs from the install worker, so it holds TREE_LOCK for the control
        writes and leaves the repaint to the normal selection path.
        """
        if not version_id:
            return
        try:
            with thread_safe_ui.TREE_LOCK:
                _ensure_version_option(version_id)
                version_dropdown.value = version_id
                state["pending_loader_install"] = None
                state["loader_choice"] = None
                meta = (state.get("installed_meta") or {}).get(version_id) or {}
                try:
                    detected = instance_info.describe(
                        version_id, meta, None, with_mods=False,
                        play_store={}).get("loader")
                except Exception:
                    detected = None
                if detected not in LOADER_IDS and loader_id in LOADER_IDS:
                    detected = loader_id
                if detected in LOADER_IDS:
                    state["mod_loader"] = detected
                    loader_toggle.selected_index = LOADER_IDS.index(detected)
                cfg["last_version"] = version_id
                try:
                    core.save_config(cfg)
                except Exception:
                    logging.getLogger(__name__).warning(
                        "couldn't persist the installed loader instance",
                        exc_info=True)
            _select_version_ui()
        except Exception:
            logging.getLogger(__name__).warning(
                "couldn't select the installed loader instance", exc_info=True)

    def _instance_icon(version_id):
        from cubeon import instance_icons
        choices = cfg.get('instance_icons')
        chosen = choices.get(version_id) if isinstance(choices,dict) else None
        if instance_icons.valid(chosen):
            return chosen
        meta = (state.get('installed_meta') or {}).get(version_id) or {}
        loader = instance_info.describe(version_id,meta,with_mods=False,play_store={}).get('loader')
        return instance_icons.default(loader)

    def _save_instance_icon(version_id,icon_id):
        from cubeon import instance_icons
        if not instance_icons.valid(icon_id) or version_id not in state['installed']:
            return False
        previous = cfg.get('instance_icons')
        choices = dict(previous) if isinstance(previous,dict) else {}
        choices[version_id] = icon_id
        cfg['instance_icons'] = choices
        try:
            core.save_config(cfg)
        except Exception:
            if previous is None:
                cfg.pop('instance_icons',None)
            else:
                cfg['instance_icons'] = previous
            show_snack("Couldn't save the instance icon. Try again.")
            return False
        return True

    def _reusable_instance_versions(loader):
        reusable = {}
        for vid, meta in state["installed_meta"].items():
            if meta.get("incomplete"):
                continue
            instance = instance_info.describe(vid, meta, with_mods=False, play_store={})
            if instance["loader"] == loader:
                base = core.resolve_mc_version(vid)
                preferred = core.find_installed_loader_version(
                    (vid, reusable.get(base, vid)), loader, base)
                reusable[base] = preferred or reusable.get(base, vid)
        return reusable

    def _create_new_instance(version_id, loader, icon_id):
        from cubeon import instance_icons
        if loader not in (*LOADER_IDS, "rust") or not instance_icons.valid(icon_id):
            return False
        # The icon belongs to the resulting loader instance, which receives
        # its actual launch id during installation. Never change a sibling's
        # vanilla icon just because its files are reused for the download.
        source = None
        if loader == "rust":
            if version_id != rust_engine.VERSION:
                return False
            version_id = rust_engine.INSTANCE_ID
        else:
            source = _reusable_instance_versions(loader).get(version_id)
        choice = {"version_id": source or version_id, "loader": loader, "icon": icon_id}
        if source:
            choice["reuse_version"] = version_id
            return on_play_click(version_override=source, icon_choice=choice)
        _pick_version(version_id, "vanilla" if loader == "rust" else loader)
        return on_play_click(icon_choice=choice)

    def _save_new_instance_icon(choice, loader, target_version):
        if choice.get("loader") != loader:
            return
        if _save_instance_icon(target_version, choice.get("icon")) is False:
            return
        if state.get("pending_instance_icon") == choice:
            state["pending_instance_icon"] = None

    instance_icon_picker = None

    def _upload_instance_icon(on_selected):
        nonlocal instance_icon_picker
        from cubeon import instance_icons

        def failed(error):
            with thread_safe_ui.TREE_LOCK:
                show_snack(f"Couldn't import the icon: {error}")
                on_selected(None)

        def picked(files):
            if not files:
                on_selected(None)
                return
            path = getattr(files[0], 'path', None)
            if not path:
                failed(ValueError('Choose an image saved on this computer.'))
                return

            def work():
                try:
                    icon_id = instance_icons.import_image(path)
                except Exception as error:
                    failed(error)
                    return
                with thread_safe_ui.TREE_LOCK:
                    on_selected(icon_id)

            try:
                threading.Thread(target=work, daemon=True, name='instance-icon-import').start()
            except Exception as error:
                failed(error)

        try:
            if instance_icon_picker is None:
                instance_icon_picker = ft.FilePicker()
                services = getattr(page, '_services', None)
                if instance_icon_picker not in getattr(services, '_services', ()):
                    register = getattr(services, 'register_service', None) or getattr(page, 'register_service', None)
                    if callable(register):
                        register(instance_icon_picker)
                    elif instance_icon_picker not in page.overlay:
                        page.overlay.append(instance_icon_picker)
            instance_icon_picker.on_result = lambda e: picked(e.files)
            run_file_picker(
                page, instance_icon_picker, on_files=picked, on_error=failed,
                dialog_title='Choose an instance icon', allow_multiple=False,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=['png', 'jpg', 'jpeg', 'webp', 'gif'],
            )
        except Exception as error:
            failed(error)

    picker = VersionPicker(
        page,
        get_selected=lambda: version_dropdown.value,
        get_icon=_instance_icon,
        on_set_icon=_save_instance_icon,
        on_upload_icon=_upload_instance_icon,
        label_for=_dropdown_label,
        on_pick=_pick_version,
        on_create=_create_new_instance,
        get_reusable_versions=_reusable_instance_versions,
        is_running=lambda vid: vid in state["running_sessions"],
        get_supported_versions=core.get_loader_minecraft_versions,
        version_filters=version_filters,
        on_browse_online=lambda: refresh_version_list(online=True),
        # Install-time loader choice: the only place a loader can be picked
        # (2026-10-26). The Play card's switcher is gone.
        loaders=[(lid, core.SUPPORTED_LOADERS[lid]) for lid in LOADER_IDS] + [("rust", "Rust · Beta")],
        instance_exists=lambda lid, mc: (
            lid == "rust" and rust_engine.INSTANCE_ID in state["installed"] and not
            (state.get("installed_meta", {}).get(rust_engine.INSTANCE_ID) or {}).get("incomplete")),
        # Installed rows live in the same slide-in panel (Play / Rename /
        # Delete), so there is no second "Instances" dialog any more. These
        # callbacks are bound lazily: the handlers are defined further down.
        get_instances=lambda: instance_info.list_installed(
            list((state.get("installed_meta") or {}).values()),
            cfg.get("version_labels") or {}),
        # The card subtitle names the pack when the instance is a modpack:
        # "FastClient + Fabric 1.21.11" (ui/versions.py). Read lazily because
        # _refresh_pack_index is defined further down.
        get_pack_name=lambda vid: (
            state.get("pack_index_by_version") or {}).get(vid),
        # Only one side sheet at a time: opening Versions folds Account away.
        on_open=lambda: _close_account_panel() if _account_panel_is_open() else None,
    )
    picker.button.content = ft.Icon(ft.Icons.SWAP_HORIZ_ROUNDED, size=22, color=TEXT)
    picker.button.width, picker.button.height = 54, 52
    picker.button.padding = 0
    picker.button.alignment = ft.Alignment.CENTER
    picker.button.bgcolor = "#141414"
    picker.button.border = None
    picker.button.border_radius = 0
    picker.button.tooltip = theme.hover_hint(i18n.t("Switch instance"))
    picker.button.data = "play-switch-instance"
    theme.attach_hover(picker.button, "#141414", "#202020")
    instance_switch = theme.keyboard_target(picker.button, i18n.t("Switch instance"))

    # Install state shared by the launch worker and the notification views.
    progress_bar = ft.ProgressBar(
        value=0, bgcolor=ft.Colors.with_opacity(.14, "#FFFFFF"),
        color=ACCENT, bar_height=6, border_radius=theme.RADIUS_PILL,
        visible=False,
    )
    progress_label = ft.Text("", size=12, color=TEXT_DIM, visible=False,
                             expand=True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
    # Live "42%" at the right end of the label row (only while the bar is
    # determinate - a pulse has no percentage).
    progress_percent = ft.Text("", size=12, color=ACCENT, font_family=FONT_MONO,
                               weight=ft.FontWeight.W_700, visible=False)

    # Small native spinner next to the progress label during installs/launches
    progress_spinner = ft.ProgressRing(
        width=13, height=13, stroke_width=2, color=ACCENT, visible=False,
    )
    progress_title = ft.Text("Installation", size=12, color=TEXT,
                             weight=ft.FontWeight.W_700, expand=True)
    progress_stage = ft.Text("PREPARING", size=10, color=ACCENT,
                             font_family=FONT_MONO)
    progress_card = ft.Container(visible=False)

    def _launch_toast(message, *, title=None, stage=None, kind="info",
                      duration=0, with_progress=False, begin=False):
        cubeon_toast.show(
            page,
            message or (stage or "").capitalize(),
            duration=duration,
            title=progress_title.value if title is None else title,
            kind=kind,
            replace_key="launch",
            busy=with_progress,
            progress=progress_bar.value if with_progress else None,
            begin=begin,
        )

    # ------------------------------------------------------------------
    # SMOOTH BAR. Install progress arrives in bursts (one callback per file,
    # coalesced to 10 repaints/s), so the bar used to jump in visible steps and
    # looked slower than the download really was. Callers now hand the TARGET
    # to set_bar(); one light ticker eases the drawn value toward it at ~30 fps
    # and repaints ONLY the bar and its percentage - never the label row or the
    # tree. It is honest: it only ever trails the real value, never runs ahead
    # of it, and a phase that restarts at 0 snaps back instead of sliding.
    # ------------------------------------------------------------------
    _bar = {"target": 0.0, "shown": 0.0, "pct": -1}
    _bar_lock = threading.Lock()
    # Wakes the ticker when there is progress to draw. While the bar is hidden
    # it used to re-check 10x/second for the whole app life; now it blocks here
    # until set_bar() (the only thing that starts an animation) says so.
    _bar_wake = threading.Event()

    def _paint_percent(value):
        with thread_safe_ui.TREE_LOCK, _bar_lock:
            pct = int(value * 100)
            if pct != _bar["pct"]:
                _bar["pct"] = pct
                progress_percent.value = f"{pct}%"
                progress_percent.visible = progress_bar.visible
                thread_safe_ui.refresh(progress_percent)

    def set_bar(value, *, instant=False):
        """None = indeterminate pulse; 0..1 = real progress (eased on screen)."""
        _bar_wake.set()   # a new push may be what makes the bar visible
        with thread_safe_ui.TREE_LOCK, _bar_lock:
            if value is None:
                _bar.update(target=None, shown=0.0, pct=-1)
                progress_bar.value = None
                progress_percent.visible = False
                cubeon_toast.update_progress(page, "launch", None)
                thread_safe_ui.refresh(progress_bar)
                thread_safe_ui.refresh(progress_percent)
                return
            value = min(1.0, max(0.0, float(value)))
            _bar["target"] = value
            if progress_bar.value is None:
                progress_bar.value = 0
                thread_safe_ui.refresh(progress_bar)
            if instant:
                _bar["shown"] = value
                progress_bar.value = value
                cubeon_toast.update_progress(page, "launch", value)
        if instant:
            _paint_percent(value)
            thread_safe_ui.refresh(progress_bar)

    def _bar_loop():
        while True:
            # Cleared BEFORE looking at the bar, so a set_bar() that lands in
            # between cannot be swallowed (it either leaves the bar visible,
            # which this iteration handles, or wakes the wait below).
            _bar_wake.clear()
            if not progress_bar.visible:
                if progress_percent.visible:
                    progress_percent.visible = False
                    _bar["pct"] = -1
                    thread_safe_ui.refresh(progress_percent)
                # Idle: block until there is progress to draw, instead of
                # sleeping 0.1s forever (10 wakeups/second at idle).
                _bar_wake.wait()
                continue
            with thread_safe_ui.TREE_LOCK, _bar_lock:
                target, shown = _bar["target"], _bar["shown"]
                if target is None:
                    nxt = None
                elif target < shown:
                    nxt = target                      # restarted scale: snap, don't slide back
                else:
                    gap = target - shown
                    nxt = target if gap < 0.002 else shown + gap * 0.3
                if nxt is not None and nxt != shown:
                    _bar["shown"] = nxt
                    progress_bar.value = nxt
                    cubeon_toast.update_progress(page, "launch", nxt)
            if nxt is None or nxt == shown:
                time.sleep(0.1 if nxt is None else 1 / 30)
                continue
            thread_safe_ui.refresh(progress_bar)
            _paint_percent(nxt)
            time.sleep(1 / 30)

    threading.Thread(target=_bar_loop, daemon=True, name="ux-progress-bar").start()

    # The main play button - its appearance changes based on state (play/download/busy)
    play_button_icon = ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED, color=ON_ACCENT, size=22)
    # Action labels use Inter; Minecraftia is reserved for headings/wordmark.
    play_button_text = ft.Text(i18n.t("PLAY"), size=16, color=ON_ACCENT,
                               font_family=FONT_BODY, weight=ft.FontWeight.W_700,
                               text_align=ft.TextAlign.CENTER, expand=True, expand_loose=True,
                               max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

    # Cancel lives in the single-button layout. The split Quit surface is
    # opaque so its label stays readable over bright version artwork.
    _STOP_BG = ft.Colors.with_opacity(0.16, DANGER)

    # A rapid double-press used to run the whole Play pipeline twice (username
    # validation, config save, a Java probe subprocess) before the first press
    # had even claimed the install slot - enough synchronous work on the UI
    # thread to feel like a freeze. Absorb repeat presses inside this window;
    # the real state guard still decides what a later press means.
    _play_click_gate = {"at": 0.0}
    _PLAY_CLICK_COOLDOWN = 0.35  # seconds

    def _main_action_click(e=None):
        """Use the current Install, Play, Cancel or Quit action."""
        if instance_storage.blocked() or state.get("java_runtime_busy"):
            return
        if state.get("ending_session"):
            return
        if state.get("installing_version"):
            on_cancel_install()
            return
        if state.get("launching_version"):
            # The install is done and the game is spawning. Nothing to cancel
            # and nothing to start - ignoring the press is the honest answer.
            return
        if state.get("running_version"):
            _quit_running_game()
            return
        if not version_dropdown.value:
            picker.open()
            return
        _start_selected_game()

    def _launch_another(e=None):
        if launch_another_button.disabled or not state.get("running_version"):
            return
        selected = version_dropdown.value
        if not selected or selected in state["running_sessions"]:
            picker.open(launch_choice=_start_selected_game)
        else:
            _start_selected_game()

    def _start_selected_game():
        now = time.monotonic()
        if now - _play_click_gate["at"] < _PLAY_CLICK_COOLDOWN:
            logging.getLogger(__name__).info(
                "play: click ignored (%.2fs cooldown)", _PLAY_CLICK_COOLDOWN)
            return
        _play_click_gate["at"] = now
        # Only a click that actually STARTED something keeps the cooldown.
        # Previously every click armed it, so a click that merely showed a
        # validation error / "still installing" notice also swallowed the
        # user's corrected retry 0.3 s later - the intermittent "Play does
        # nothing" report. An early return releases the gate immediately.
        try:
            started = on_play_click()
        except Exception as ex:
            _play_click_gate["at"] = 0.0
            logging.getLogger(__name__).exception("play: click handler failed")
            # Flet swallows handler exceptions, which is exactly how a failed
            # click used to look like a dead button. Say something instead.
            try:
                _show_snack(f"Couldn't start: {ex}", duration=6000)
            except Exception:
                pass
            return
        if started is False:
            _play_click_gate["at"] = 0.0
        logging.getLogger(__name__).info(
            "play: click version=%s started=%s",
            version_dropdown.value, started is not False)

    def _launch_button_style():
        return ft.ButtonStyle(
            bgcolor=ACCENT, color=ON_ACCENT, elevation=0, shape=theme.block(0),
            padding=ft.Padding.symmetric(horizontal=8),
            side={ft.ControlState.FOCUSED: ft.BorderSide(1, TEXT_DIM)},
            visual_density=ft.VisualDensity.COMPACT,
        )

    play_button = ft.FilledButton(
        content=ft.Row(
            [play_button_icon, play_button_text], tight=True, spacing=6,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        height=52, expand=True, style=_launch_button_style(),
        on_click=_main_action_click, data="play-launch",
    )
    launch_another_button = ft.FilledButton(
        content=ft.Row([
            ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED, size=15, color=ON_ACCENT),
            ft.Text(i18n.t("PLAY ANOTHER"), size=12, color=ON_ACCENT,
                    font_family=FONT_BODY, weight=ft.FontWeight.W_700,
                    text_align=ft.TextAlign.CENTER, expand_loose=True, expand=True,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        ], alignment=ft.MainAxisAlignment.CENTER, spacing=4, tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER),
        height=52, expand=True, style=_launch_button_style(), disabled=True, visible=False,
        tooltip=theme.hover_hint("Start a different instance alongside the running game"),
        on_click=_launch_another, data="launch-another-instance",
    )
    play_action_host = ft.Container(
        content=ft.Row([play_button, launch_another_button, instance_switch], spacing=1),
        height=play_button.height, data="play-actions",
        bgcolor=BG, border_radius=RADIUS, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )

    # Text to show any issues with the selected version (e.g., incomplete install)
    version_issue_text = ft.Text("", size=12, color=DANGER, visible=False)

    # Repair actions live in Mods -> Installed's quiet Check & repair flow.
    # Crash reports offer the website Doctor and log-copy/support actions.
    # Launch-time configuration checks remain non-interactive.

    # When the selected version+loader is one an installed modpack owns, show
    # the pack's real name here. Without it a pack reads only as its bare MC
    # version + loader (e.g. "1.20.1 (Fabric)"), so the user can't tell which
    # pack they're about to launch - see go_to_pack / update_pack_badge.
    pack_name_text = ft.Text("", size=12, color=ACCENT, weight=ft.FontWeight.W_600,
                             font_family=FONT_MONO)
    pack_name_badge = ft.Container(
        content=ft.Row(
            [ft.Icon(ft.Icons.INVENTORY_2_ROUNDED, color=ACCENT, size=15), pack_name_text],
            spacing=8,
        ),
        visible=False,
    )

    # --- Helper functions for the Play tab ---

    def _fixing_selected():
        """Is Cubeon's background mod repair working on the selected profile?

        The claim is the version id the doctor was started for, so a repair
        running for ANOTHER instance never freezes this button.
        """
        claim = state.get("fixing_mods")
        return bool(claim) and claim == version_dropdown.value

    def _pack_installing_selected():
        """Is a modpack install writing the selected INSTANCE right now?

        The claim comes from cubeon.modpacks' in-flight registry, not a UI
        flag, so it is true whichever surface started the install (Modpacks
        tab, Settings > Import). It is deliberately scoped to the exact
        version id / profile being written: installing a 26.2 pack must never
        disable the Play button on an unrelated 26.3 instance that shares
        nothing but a version number prefix. Never raises - a transient
        backend hiccup must not wedge the button.
        """
        try:
            vid = version_dropdown.value
            return bool(vid and core.pack_install_for_instance(vid))
        except Exception:
            return False

    def set_button_mode(mode):
        """
        Changes the play button's appearance based on the current state.
        Modes:
          - 'install': no instance selected; open the instance picker (cyan)
          - 'retry_install': incomplete install; retry its download (cyan)
          - 'play': ready to launch (green)
          - 'download': version not installed, offer download (cyan)
          - 'busy': install in flight - the button IS Cancel (red, active)
          - 'launching' / 'cancelling' / 'ending': transient, non-stoppable
            waits (disabled, hourglass)
          - 'running': the game process is currently open - the button IS
            Quit Game (red, active)
          - 'working': a live game session and an install in flight outrank
            play/download; 'working' is the post-install doctor/mod repair
            (nothing to cancel, so it is disabled rather than a stop button)
          - 'installing': a modpack install (Modpacks tab or Settings >
            Import) is still writing THIS instance. Disabled, not a Cancel -
            that install owns its own progress bar and cancel button.
          - 'incomplete': installed but broken (disabled, error icon)

        Foreground colour is set per-mode alongside the fill, not just once at
        creation: the play/download fills are light (green/cyan) so they take
        dark ON_ACCENT text, but the disabled busy/running/incomplete fills are
        dark (SURFACE_HI) - leaving the text dark there rendered it nearly
        invisible (dark-on-dark). Each disabled state now also carries a
        *semantic* colour so the button's meaning reads at a glance: dim = a
        transient wait, green = the game is live, red = a broken install.
        """
        def paint(bg, fg):
            play_button.style.bgcolor = {ft.ControlState.DEFAULT: bg, ft.ControlState.DISABLED: bg}
            play_button.style.color = fg
            play_button_icon.color = fg
            play_button_text.color = fg

        # Two claims outrank "ready to play", and they are enforced HERE rather
        # than at every caller, because a stray paint is exactly how the user
        # ended up staring at PLAY while the game was running (2026-10-16) and
        # while Cubeon was still installing mods / running the doctor. Any
        # selection refresh, a prefetch finishing, or an exit-path reset for a
        # version nobody is looking at could repaint "play" over a live claim.
        # Clicking that button QUITS the running game - the click routes on
        # running_version - so the lie is expensive, not cosmetic.
        if state.get("java_runtime_busy"):
            mode = "java"
        elif state.get("ending_session"):
            mode = "ending"
        elif state.get("launching_version"):
            mode = "launching"
        elif state.get("installing_version"):
            mode = "busy"
        elif state.get("running_version"):
            mode = "running"
        elif mode in ("install", "retry_install", "play", "download", "install_loader"):
            if _pack_installing_selected():
                mode = "installing"
            elif _fixing_selected():
                mode = "working"

        if mode == "busy":
            cancel_event = _install_cancels.get(state.get("installing_version"))
            if cancel_event is not None and cancel_event.is_set():
                mode = "cancelling"

        if mode == "install":
            paint(INFO, ON_ACCENT)
            play_button_icon.icon = ft.Icons.ADD_ROUNDED
            play_button_text.value = "INSTALL"
            play_button.disabled = False
        elif mode == "play":
            paint(ACCENT, ON_ACCENT)
            play_button_icon.icon = ft.Icons.PLAY_ARROW_ROUNDED
            play_button_text.value = i18n.t("PLAY")
            play_button.disabled = False
        elif mode == "retry_install":
            paint(INFO, ON_ACCENT)
            play_button_icon.icon = ft.Icons.DOWNLOAD_ROUNDED
            play_button_text.value = "RETRY INSTALL"
            play_button.disabled = False
        elif mode == "download":
            paint(INFO, ON_ACCENT)  # diamond cyan = download, not play (on-palette)
            play_button_icon.icon = ft.Icons.DOWNLOAD_ROUNDED
            play_button_text.value = "DOWNLOAD & PLAY"
            play_button.disabled = False
        elif mode == "install_loader":
            # Same cyan as download: this arm's Play to fetch something new
            # (a mod loader) rather than relaunch what's already on disk.
            paint(INFO, ON_ACCENT)
            play_button_icon.icon = ft.Icons.DOWNLOAD_ROUNDED
            _ldr_label = core.SUPPORTED_LOADERS.get(
                state.get("mod_loader") or "", "loader").upper()
            play_button_text.value = f"INSTALL {_ldr_label} & PLAY"
            play_button.disabled = False
        elif mode == "busy":
            # While an install runs the main button IS the cancel button -
            # the old separate Cancel pill next to the progress bar competed
            # with the big button and was easy to miss.
            paint(_STOP_BG, DANGER)
            play_button_icon.icon = ft.Icons.CANCEL_ROUNDED
            play_button_text.value = i18n.t("CANCEL")
            play_button.disabled = False
        elif mode in ("launching", "cancelling", "ending", "java"):
            # Transient waits where stopping is no longer (or not yet)
            # possible: the install phase is over and the game is spawning
            # (launching), a cancel has been requested and the worker is
            # aborting (cancelling), a quit was requested and the process is
            # going down (ending). Disabled, quiet, honest.
            paint(SURFACE_HI, TEXT_DIM)
            play_button_icon.icon = ft.Icons.HOURGLASS_TOP_ROUNDED
            play_button_text.value = {
                "launching": "LAUNCHING...",
                "cancelling": "CANCELLING...",
                "ending": "ENDING...",
                "java": i18n.t("CHECKING JAVA..."),
            }[mode]
            play_button.disabled = True
        elif mode == "running":
            # The main button IS the quit button while the game is live.
            # The old disabled "GAME RUNNING..." left the user with no way
            # to end the game from the launcher at all.
            paint(SURFACE, theme.DANGER_HI)
            play_button_icon.icon = ft.Icons.STOP_CIRCLE_ROUNDED
            play_button_text.value = i18n.t("QUIT GAME")
            play_button.disabled = False
            vid = _quit_target()
            play_button.tooltip = theme.hover_hint(
                f"Close {_dropdown_label(vid) or vid or 'Minecraft'}. "
                "Unsaved progress since the game's last autosave is lost.")
        elif mode == "working":
            # Cubeon is still busy with this profile (the post-install doctor /
            # mod repair, cubeon/doctor.py). Nothing to cancel here - unlike an
            # install - but the button must not claim PLAY until the work is
            # done: that is the "PLAY came very early, while it was installing
            # mods and fixing with the doctor" report (2026-10-16). Disabled,
            # with the reason in the tooltip.
            # NOT disabled (2026-10-18). This used to grey the button out for as
            # long as the doctor ran, which is a repair pass over every mod, pack
            # and shader on the profile WITH a network check per item - and one
            # that, before the packformat temp-file fix, could fail on a broken
            # resource pack and leave the claim up until the 120s ceiling. The
            # live report was "I cannot click the play button": a disabled
            # Container swallows clicks silently, so the user got no launch, no
            # error, no clue. Repair is housekeeping, not a lock: the click is
            # accepted and launch_game runs its own verify pass, which is the
            # same doctor work on the critical path anyway. The button keeps
            # saying PLAY and simply explains what else is happening.
            paint(ACCENT, ON_ACCENT)
            play_button_icon.icon = ft.Icons.PLAY_ARROW_ROUNDED
            play_button_text.value = i18n.t("PLAY")
            play_button.disabled = False
            play_button.tooltip = theme.hover_hint(
                "Cubeon is also checking this profile's mods in the background - Play launches anyway.")
        elif mode == "installing":
            # A pack install is still writing this instance (base version,
            # loader, then every mod into its profile). It is NOT cancellable
            # from here - the Modpacks tab / Import owns that progress and its
            # Cancel - so this is a disabled wait, never a lying CANCEL. Play
            # returns the moment the installer's listener clears the claim.
            paint(SURFACE_HI, TEXT_DIM)
            play_button_icon.icon = ft.Icons.HOURGLASS_TOP_ROUNDED
            play_button_text.value = i18n.t("INSTALLING...")
            play_button.disabled = True
            play_button.tooltip = theme.hover_hint(
                "Cubeon is still installing this instance - Play unlocks when it finishes.")
        else:  # incomplete
            paint(SURFACE_HI, DANGER)
            play_button_icon.icon = ft.Icons.ERROR_OUTLINE_ROUNDED
            play_button_text.value = "INCOMPLETE INSTALL"
            play_button.disabled = True
        if mode not in ("running", "working", "installing"):
            play_button.tooltip = None
        split = mode in ("running", "ending") and bool(state.get("running_version"))
        play_button_text.size = 13 if split else 15
        play_button_icon.size = 16 if split else 22
        launch_another_button.disabled = mode != "running"
        launch_another_button.visible = split
        # Scoped repaint: every icon/text/fill mutated above lives inside
        # play_button, so diffing just its subtree (~3 controls) paints the
        # change instead of page.update()'s whole-page diff (~hundreds of
        # controls re-sent over the websocket on every selection change).
        # Same visibility guarantee: refresh() routes through the loop like
        # the patched page.update() does, from any thread.
        thread_safe_ui.refresh(play_action_host)

    def _sync_play_button():
        """Repaint the big button from the live state - one authority.

        The callers that used to hand-pick a mode ("play" if installed, else
        "download") could paint a mode the state did not support, which is how
        a finishing prefetch or an exit-path reset repainted PLAY over a live
        claim - a running game, an install in flight, or the post-install
        doctor still fixing mods (both reported 2026-10-16). This recomputes
        from the same state those claims live in, and set_button_mode()
        re-checks the claims anyway, so the two can only agree.
        """
        vid = version_dropdown.value
        if state.get("running_version"):
            set_button_mode("running")
            return
        if state.get("installing_version"):
            set_button_mode("busy")
            return
        if _pack_installing_selected():
            # A pack install owns this instance's disk. The guard inside
            # set_button_mode enforces it for every paint; this early return
            # just keeps the intent visible here too.
            set_button_mode("installing")
            return
        if _fixing_selected():
            set_button_mode("working")
            return
        meta = (state.get("installed_meta") or {}).get(vid) if vid else None
        if meta and meta.get("incomplete"):
            set_button_mode("download" if rust_engine.is_instance(vid) else "retry_install")
        elif vid and vid in state["installed"]:
            pending = state.get("pending_loader_install") or {}
            if pending.get("version_id") == vid and pending.get("loader"):
                set_button_mode("install_loader")
            else:
                set_button_mode("play")
        elif vid:
            set_button_mode("download")
        else:
            set_button_mode("install")

    def _refresh_pack_index():
        """Rebuild the pack-name lookups from disk.

        Two keys on purpose: the legacy shared profile is identified by
        ``(mc_version, loader)``, but instance isolation lets two packs share
        that pair while owning separate launch ids. Preferring the launch id
        keeps the Play tab naming the pack the user actually selected.
        Cheap (a handful of small ``_modpack.json`` files); called whenever the
        version list is rebuilt so the Play tab can name an installed pack.
        """
        try:
            packs = core.list_installed_modpacks()
        except Exception:
            packs = []
        state["pack_index"] = {
            (p.get("mc_version"), p.get("loader")): p.get("name")
            for p in packs if p.get("mc_version")
        }
        state["pack_index_by_version"] = {
            p.get("version_id"): p.get("name")
            for p in packs if p.get("version_id") and p.get("name")
        }

    def _rescan_installed():
        """Re-read what is on disk into the shared state and repaint the
        surfaces that render it.

        The install worker adds each stage to ``state["installed"]`` as it
        lands, but the version panel and the hero's meta chips render
        ``state["installed_meta"]`` - a different mapping that only a full
        refresh_version_list() rebuilt. So a version that was just installed
        did not show up in the panel until something unrelated refreshed it.
        Deliberately NOT refresh_version_list(): that
        also re-runs the selection, the mods / server refreshes and the doctor,
        which would fight the install worker mid-flight. This is one directory
        listing plus a cheap rebuild of the (imageless) rows.
        """
        try:
            versions = core.get_installed_versions()
        except Exception:
            # Leave state as the worker left it - a failed scan must not be
            # able to un-install something in the UI.
            logging.getLogger(__name__).warning("installed scan failed",
                                               exc_info=True)
            return
        state["installed"] = {v["id"] for v in versions}
        state["installed_meta"] = {v["id"]: v for v in versions}
        _refresh_pack_index()
        try:
            update_hero()   # rebuilds the instance list (new rows included)
        except Exception:
            logging.getLogger(__name__).warning("instance repaint failed",
                                               exc_info=True)

    def update_pack_badge():
        """Show the pack name badge iff the selected version is a modpack.

        Prefer the launch id: two isolated packs can share one
        ``(mc_version, loader)`` profile pair, and the old pair-only lookup
        named the wrong pack for whichever one was not the first. The pair is
        still the fallback for packs installed before instance isolation.

        Scoped repaint only. This runs on every version selection (including
        every instance-row click); the old whole-page ``page.update()``
        re-diffed the entire ~9,000-line tree to change one badge.
        """
        vid = version_dropdown.value
        name = (state.get("pack_index_by_version") or {}).get(vid) if vid else None
        if not name:
            name = state.get("pack_index", {}).get(
                (state.get("selected_mc_version"), state.get("mod_loader")))
        if name:
            pack_name_text.value = name
            pack_name_badge.visible = True
        else:
            pack_name_badge.visible = False
        thread_safe_ui.refresh(pack_name_badge)

    _install_locks: dict[str, threading.Lock] = {}

    def _install_lock(version_id: str) -> threading.Lock:
        """One lock per version id so a background prefetch and an actual
        Play click can never run Mojang's installer for the same version
        concurrently (duplicated downloads, interleaved writes)."""
        lock = _install_locks.get(version_id)
        if lock is None:
            lock = threading.Lock()
            _install_locks[version_id] = lock
        return lock

    # Selection is read-only. Downloads start only through the main action.
    _deleted_versions: set[str] = set()
    _deleting_versions: set[str] = set()

    class _InstallCancelled(Exception):
        """Raised from an install progress callback to abort a cancelled
        install. mll's own installer does stop when a callback raises, so this
        is the actual cancellation mechanism - but install_version() re-wraps
        callback exceptions as a generic RuntimeError, so callers must decide
        "cancelled vs failed" from the event, never the exception type."""

    _install_cancels: dict[str, threading.Event] = {}

    def _cancel_event(version_id: str) -> threading.Event:
        """One cancellation flag per version id, shared by the background
        prefetch and the Play-click install so cancelling reaches whichever
        of the two is actually running."""
        ev = _install_cancels.get(version_id)
        if ev is None:
            ev = threading.Event()
            _install_cancels[version_id] = ev
        return ev

    def on_version_selected():
        """
        Called when the user selects a version from the dropdown.
        It checks if the version is installed, and if it's complete or incomplete.
        Then it updates the play button mode accordingly.
        """
        picker.sync_label()   # the compact button mirrors the real dropdown
        version_id = version_dropdown.value
        state["selected_version"] = version_id  # keep Mods/Servers tabs in sync with the dropdown
        if _sync_ram_selection is not None:
            _sync_ram_selection()
        # Sync Rename/Delete FIRST and in their own guard: one failing repaint
        # below must never leave the pair disabled, which made the Delete
        # button silently ignore every click.
        try:
            _sync_instance_actions(version_id)
        except Exception:
            logging.getLogger(__name__).warning(
                "rename/delete state sync failed", exc_info=True)
        _remember_instance_selection(version_id)
        _sync_engine_navigation()
        # A pending loader install is armed against one specific version. If
        # the user switches versions, that arm no longer applies - clear it so
        # lock_loader_to_installed / the Play button don't advertise installing
        # Fabric (etc.) onto whatever version is now selected.
        if (state.get("pending_loader_install") or {}).get("version_id") != version_id:
            state["pending_loader_install"] = None
        # Same for an explicit loader choice: it belongs to the version it was
        # made on, so switching versions must not carry it over.
        if (state.get("loader_choice") or {}).get("version_id") != version_id:
            state["loader_choice"] = None
        # Separate "clean" numeric version for anything that keys off a mods
        # profile folder. version_id is the raw launch id and for
        # TLauncher/manually-installed instances that's frequently something
        # like "1.20.1-forge-47.2.0" rather than a bare "1.20.1" - using it
        # directly as a profile key silently pointed the Mods tab and
        # sync_mods_to_game() at an empty folder that nothing else ever
        # wrote to, which is why installed mods didn't show up or apply.
        state["selected_mc_version"] = core.extract_mc_version(version_id) if version_id else None
        # Rename/Delete only apply to a version that's actually installed
        # (an online-only entry has nothing on disk to manage yet).
        _sync_instance_actions(version_id)
        # Each entry repaints a different surface from the SAME selection. One
        # failing surface (a stale mods profile, a tab that is not built yet)
        # must not abort the rest - especially update_hero() and the Play button
        # below. Letting an exception escape here is what could leave the Play
        # card showing the PREVIOUS instance after a delete, and then make
        # every later selection look like it did nothing.
        for _paint_label, _paint in (
            ("mods", refresh_mods_list),
            ("browse", refresh_browse_for_new_profile),
            ("loader", lambda: refresh_loader_support(version_id)),
            ("servers", refresh_server_status_panel),
            ("pack badge", update_pack_badge),
            ("hero", update_hero),   # hero title/meta follow the selection
            ("server tab", lambda: (
                refresh_server_tab(background=True)
                if active_tab["value"] in SERVER_GROUP_KEYS or pending_tab in SERVER_GROUP_KEYS else None)),
        ):
            try:
                _paint()
            except Exception:
                logging.getLogger(__name__).warning(
                    "selection repaint (%s) failed", _paint_label, exc_info=True)
        meta = state["installed_meta"].get(version_id)
        if meta and meta.get("incomplete"):
            # The instance was interrupted or lost files; offer a repair install.
            version_issue_text.value = meta.get("issue", "This install is missing files.")
            version_issue_text.visible = True
            set_button_mode("download" if rust_engine.is_instance(version_id) else "retry_install")
        elif version_id and version_id in state["installed"]:
            # Installed and complete - ready to play, unless a loader install
            # is armed for this exact version (pending), in which case Play
            # must advertise the install it's about to perform.
            version_issue_text.visible = False
            pending = state.get("pending_loader_install") or {}
            if pending.get("version_id") == version_id and pending.get("loader"):
                set_button_mode("install_loader")
            else:
                set_button_mode("play")
        else:
            # Selecting a version only prepares the visible download action.
            version_issue_text.visible = False
            if version_id:
                set_button_mode("download")
            else:
                # No instance is selected: offer the picker entry point.
                set_button_mode("install")
        # No automatic doctor pass here. Selecting an instance used to start a
        # full online mod check in the background, which could disable the Play
        # button ("FIXING MODS…") for up to two minutes and pop review dialogs
        # the user never asked for. Dependency/conflict repair belongs to an
        # explicit install or the "Check & repair" action; picking an instance is
        # not consent to scan or change its mods.

    def _select_version_ui():
        """Repaint everything that follows the selected version, safely.

        `on_version_selected` is the single selection entry point used by the
        dropdown, the instance panel and the post-delete refresh. A repaint
        failure inside it must not escape into a click handler: the caller
        still has to run its own page.update(), or the dropdown/panel keeps
        showing the old instance and every later click looks dead.
        """
        try:
            on_version_selected()
        except Exception:
            logging.getLogger(__name__).warning(
                "version selection repaint failed", exc_info=True)

    def refresh_version_list(online=False, _available_versions=None, _latest_release=None,
                             _installed_versions=None):
        """
        Populates the version dropdown with available versions.

        If online=False (default): shows only locally installed versions.
        If online=True: fetches the full list from Mojang (may take a moment).

        This function is called at startup, when the user clicks "Browse online versions",
        or when the "Show snapshots" checkbox changes.
        """
        if online and _available_versions is None:
            # Network requests must not hold up the picker's click handler.
            def _fetch():
                try:
                    versions = core.get_available_versions(
                        include_snapshots=show_snapshots.value,
                        include_old=bool(state.get("legacy_ok")))
                    latest = core.get_latest_release()
                except Exception:
                    with thread_safe_ui.TREE_LOCK:
                        picker.set_offline()
                    return
                with thread_safe_ui.TREE_LOCK:
                    refresh_version_list(True, versions, latest)
            threading.Thread(target=_fetch, daemon=True,
                             name="instance-version-list").start()
            return

        # Startup reuses its just-read snapshot. Later refreshes read current disk state.
        installed = (core.get_installed_versions() if _installed_versions is None
                     else _installed_versions)
        if _installed_versions is not None and any(v["id"] in _deleted_versions for v in installed):
            installed = core.get_installed_versions()
        state["installed"] = {v["id"] for v in installed}
        state["installed_meta"] = {v["id"]: v for v in installed}
        _refresh_pack_index()  # keep the version+loader -> pack-name map current

        if not online:
            # Offline mode: only installed versions. Keep the selected
            # installed instance, including a saved legacy selection;
            # other legacy entries still require the Legacy preference.
            _labels = cfg.get("version_labels") or {}
            options = []
            entries = []
            for v in installed:
                vid = v["id"]
                if (not state.get("legacy_ok") and _is_legacy_version(vid)
                        and vid != state.get("selected_version")):
                    continue
                # The dropdown option keeps the plain "name ⚠/●" text (other
                # code mirrors it onto the button label); the picker gets the
                # richer descriptor it groups and tags rows with.
                info = instance_info.describe(vid, v, _labels.get(vid),
                                              with_mods=False, play_store={})
                mark = "⚠" if info["incomplete"] else "●"
                options.append(ft.dropdown.Option(key=vid, text=f"{info['display_name']}  {mark}"))
                entries.append({
                    "id": vid, "text": info["display_name"], "installed": True,
                    "loader": info["loader"], "loader_label": info["loader_label"],
                    "incomplete": info["incomplete"], "type": "", "release_time": None,
                })
            # If EVERYTHING installed is below the legacy cutoff, the filter
            # above hid the entire list: the Play tab then said "No versions
            # installed yet" while the instance panel still listed them, and
            # picking one from the panel made the label disagree again on the
            # next refresh. Deleting the last modern instance exposed exactly
            # that. Show the hidden versions (with the legacy note) rather than
            # claim nothing is installed.
            showing_legacy_only = bool(installed) and not options
            if showing_legacy_only:
                for v in installed:
                    vid = v["id"]
                    info = instance_info.describe(vid, v, _labels.get(vid),
                                                  with_mods=False, play_store={})
                    mark = "⚠" if info["incomplete"] else "●"
                    options.append(ft.dropdown.Option(
                        key=vid, text=f"{info['display_name']}  {mark}"))
                    entries.append({
                        "id": vid, "text": info["display_name"], "installed": True,
                        "loader": info["loader"], "loader_label": info["loader_label"],
                        "incomplete": info["incomplete"], "type": "",
                        "release_time": None,
                    })
            version_dropdown.options = options
            picker.set_source(entries, online=False)
            legacy_note.visible = (state.get("legacy_ok", False)
                                   or showing_legacy_only)

            # Select the first option or the previously selected version
            if options:
                if state["selected_version"] and any(o.key == state["selected_version"] for o in options):
                    version_dropdown.value = state["selected_version"]
                else:
                    version_dropdown.value = options[0].key
                _select_version_ui()
            else:
                version_dropdown.value = None
                version_dropdown.hint_text = "No versions installed yet"
                # Nothing is selectable, so there is no instance - clear the
                # stale selection in state too. It was primed from
                # config["last_version"] at startup, and leaving it set points
                # the Mods tab / sync at the OLD version's profile folder
                # (whose mods are still on disk), so it would show "X installed"
                # and mark browse rows as already downloaded with no instance
                # actually selected.
                state["selected_version"] = None
                state["selected_mc_version"] = None
                # Everything that drew the version that just went away has to be
                # reset too - this branch is reached when the LAST installed
                # instance is deleted, and it used to only redraw the mods /
                # hero parts. The compact Game-version button kept reading
                # "1.21.11  ●" after that version was gone (it mirrors the
                # dropdown, and nothing re-labelled it here), the rename/delete
                # pair stayed lit and clickable, and a pack badge / issue note
                # belonging to the deleted install could stay on screen.
                picker.sync_label()
                _sync_instance_actions(None)
                version_issue_text.visible = False
                update_pack_badge()
                refresh_mods_list()
                refresh_browse_for_new_profile()
                # The loader switcher and the big button belong to the
                # selection that just disappeared too. Without this the status
                # line could stay on "Checking loader availability..." forever
                # (its worker had been started for the deleted version) and the
                # button could stay INCOMPLETE INSTALL / INSTALL FABRIC & PLAY.
                loader_toggle.disabled = False
                refresh_loader_support(None)
                update_hero()
                _sync_play_button()
            page.update()
            return

        # Online mode: fetch versions from Mojang
        versions = _available_versions

        # Build options: show installed versions with a "●" marker. Legacy
        # entries are skipped unless opted in or already selected/installed. The
        # picker additionally gets the loader / snapshot / release-date tags.
        _labels = cfg.get("version_labels") or {}
        options = []
        entries = []
        for v in versions:
            vid = v["id"]
            if (not state.get("legacy_ok") and _is_legacy_version(vid)
                    and not (vid in state["installed"] and vid == state.get("selected_version"))):
                continue
            is_installed = vid in state["installed"]
            tag = "  ●" if is_installed else ""
            # A renamed instance keeps its nickname in the online list too, so
            # it reads the same in both places. Installed entries also fall
            # back to the friendly display name ("1.21.11 (Fabric)") instead
            # of the raw launch id.
            label = _labels.get(vid) if is_installed else None
            if not label and is_installed:
                label = (state.get("installed_meta") or {}).get(vid, {}).get("display_name")
            options.append(ft.dropdown.Option(key=vid, text=f"{label or vid}{tag}"))
            if is_installed:
                info = instance_info.describe(
                    vid, (state.get("installed_meta") or {}).get(vid, v),
                    _labels.get(vid), with_mods=False, play_store={})
                loader = info["loader"]
                loader_label = info["loader_label"]
                incomplete = info["incomplete"]
            else:
                # A Mojang row that isn't on disk cannot carry a loader tag or
                # a broken-install warning. Calling describe() for all ~800
                # manifest entries meant a version-folder stat per row on the
                # UI thread for no information.
                loader, loader_label, incomplete = "vanilla", "Vanilla", False
            entries.append({
                "id": vid, "text": label or vid, "installed": is_installed,
                "loader": loader, "loader_label": loader_label,
                "incomplete": incomplete, "type": v.get("type") or "",
                "release_time": v.get("releaseTime"),
            })

        # Mojang's manifest does not know about loader installs, isolated
        # modpack clones, or foreign-launcher ids. Without this merge, opening
        # "New instance" dropped the selected instance from the dropdown and
        # silently moved the selection (and the instance-list highlight) to the
        # latest release. Installed-only rows go first so they read as the
        # user's own list; the picker hides them from its "new" view anyway.
        listed = {e["id"] for e in entries}
        for v in installed:
            vid = v.get("id")
            if not vid or vid in listed:
                continue
            if (not state.get("legacy_ok") and _is_legacy_version(vid)
                    and vid != state.get("selected_version")):
                continue
            info = instance_info.describe(vid, v, _labels.get(vid),
                                          with_mods=False, play_store={})
            options.insert(0, ft.dropdown.Option(
                key=vid, text=f"{info['display_name']}  {'⚠' if info['incomplete'] else '●'}"))
            entries.insert(0, {
                "id": vid, "text": info["display_name"], "installed": True,
                "loader": info["loader"], "loader_label": info["loader_label"],
                "incomplete": info["incomplete"], "type": "", "release_time": None,
            })

        version_dropdown.options = options
        latest = _latest_release
        picker.set_source(entries, online=True, latest=latest)
        legacy_note.visible = state.get("legacy_ok", False)

        # Set the dropdown value to either the previously selected, the latest release, or the first
        if state["selected_version"] and any(o.key == state["selected_version"] for o in options):
            version_dropdown.value = state["selected_version"]
        elif options:
            version_dropdown.value = latest if any(o.key == latest for o in options) else options[0].key
        _select_version_ui()
        thread_safe_ui.refresh(picker.panel)
        thread_safe_ui.refresh(version_dropdown)

    def set_status(text, busy=False):
        """Updates the status text and dot in the sidebar's brand block.

        The dot colour is derived from the text rather than passed in, because
        every failure path already calls set_status("Crashed") / ("Error") and
        none of them knew to ask for a different colour - so a crashed launcher
        showed the word CRASHED next to the same healthy green dot as READY.
        Deriving it means the indicator can't disagree with the label.
        """
        label = text.upper()
        status_text.value = label
        if label in ("CRASHED", "ERROR"):
            status_dot.bgcolor = DANGER
        elif busy:
            status_dot.bgcolor = ACCENT_DIM
        else:
            status_dot.bgcolor = ACCENT
        # Two tiny controls in the sidebar's brand block; repaint just them.
        thread_safe_ui.refresh(status_text)
        thread_safe_ui.refresh(status_dot)

    def on_cancel_install():
        """Requests cancellation of the install the main button (in CANCEL
        mode) refers to.

        This only flips the flag - the installing worker notices it between
        download steps AND mid-file (versions.install_version patches mll's
        downloader with a per-chunk check when a cancel event is armed), so
        the request lands within a second or two instead of at the next file
        boundary. Launching is deliberately NOT cancellable; by then the flag
        is disarmed and the button is in the honest 'launching' state.
        """
        vid = state.get("installing_version")
        ev = _install_cancels.get(vid) if vid else None
        if ev is None:
            return
        ev.set()
        # The button is the cancel affordance: flip it to a disabled
        # "CANCELLING..." so a second click can't re-arm; the worker repaints
        # the honest mode once the abort lands.
        set_button_mode("cancelling")
        progress_label.value = "Cancelling..."
        progress_stage.value = "CANCELLING"
        _launch_toast("Cancelling...", stage="CANCELLING", kind="warning",
                      duration=0, with_progress=True)

    def _quit_target():
        selected = version_dropdown.value
        return selected if selected in state["running_sessions"] else state["running_version"]

    def _show_running_indicator():
        count = len(state["running_sessions"])
        progress_bar.visible = progress_spinner.visible = progress_percent.visible = False
        progress_label.visible = progress_card.visible = False
        progress_stage.value = "RUNNING" if count else "STOPPED"
        set_status("Running" if count else "Ready")

    def _quit_running_game(prompt_session=None):
        """Stop the selected running instance, or the newest if none is selected."""
        from cubeon import watchdog
        with thread_safe_ui.TREE_LOCK:
            vid = prompt_session["version"] if prompt_session is not None else _quit_target()
            rec = state["running_sessions"].get(vid)
            if not rec or any(state.get(key) for key in (
                    "ending_session", "installing_version", "launching_version")):
                return
            if prompt_session is not None and rec["session_id"] != prompt_session["session_id"]:
                return
            state["ending_session"] = rec["session_id"]
            set_button_mode("ending")
            set_status("Stopping", busy=True)

        def _work():
            try:
                stopped = watchdog.terminate(rec["pid"], rec["session_id"])
            except Exception:
                stopped = False
            with thread_safe_ui.TREE_LOCK:
                try:
                    _reconcile_running_button()
                finally:
                    state["ending_session"] = None
                    _sync_play_button()
                if not stopped and rec["version"] in state["running_sessions"]:
                    set_status("Running")
                    _show_snack("Couldn't stop Minecraft. You can try Quit again.")
            _sync_game_presence()

        try:
            threading.Thread(target=_work, daemon=True, name="quit-game").start()
        except Exception:
            with thread_safe_ui.TREE_LOCK:
                state["ending_session"] = None
                _sync_play_button()
            _show_snack("Couldn't start stopping Minecraft. Try Quit again.")

    def _begin_install_and_launch(version_id, username, install_loader=None,
                                  icon_choice=None):
        """Paints the busy state and hands off to the install worker.

        The worker verifies Java and prepares a managed fallback before
        writing game files, using the same progress and cancellation controls.
        """
        # Claim the install slot for this version before painting anything
        # busy. This is the single funnel for install/Play requests, so a second press for
        # the SAME version lands here too: the button can repaint itself
        # enabled out from under a click (a prefetch finishing, or
        # on_version_selected firing from the picker, a toggle, a rename, a
        # delete or a modpack handoff), and without this the second press
        # starts a second worker that races the first on the install lock,
        # double-downloads, and repaints over the first one's progress.
        #
        # The progress card and cancel button describe one attempt. Claim
        # their slot atomically for every install/Play request.
        icon_choice = dict(icon_choice or {})
        creating_copy = bool(icon_choice.get("reuse_version"))
        with thread_safe_ui.TREE_LOCK, _launch_state_lock:
            if instance_storage.blocked():
                return False
            if state.get("java_runtime_busy"):
                _show_snack(i18n.t("Wait for the Java check to finish before playing."))
                return False
            if _deleting_versions:
                _show_snack("An instance is being deleted. Wait for it to finish before playing.")
                return False
            if state.get("ending_session"):
                _show_snack("Wait for the game to stop before launching another instance.")
                return False
            if version_id in state["running_sessions"] and not creating_copy:
                _show_snack("This instance is already running. Choose another one.")
                return False
            if state.get("installing_version"):
                _show_snack("An installation is already in progress", duration=4000)
                return False
            if state.get("launching_version"):
                _show_snack("An instance is still launching - wait for it to "
                            "finish", duration=4000)
                return False
            if state.get("fixing_mods"):
                _show_snack("Mod changes are still in progress. Wait for them to finish before playing.")
                return False
            # A pack install (Modpacks tab / Import) is writing this version
            # right now. This is the second way in - on_play_click checks it
            # too, but instance creation can enter here directly, so the
            # guard has to live here as well (and under the same lock as the
            # claim, so the two can't interleave).
            _pack_name = None
            try:
                _pack_name = core.pack_install_for_instance(version_id)
            except Exception:
                # Fail CLOSED. If the in-flight registry cannot be read, we
                # cannot prove no pack is writing this instance - and launching
                # a half-written profile breaks it. Refuse, and say so.
                logging.getLogger(__name__).warning(
                    "pack-install guard could not read the registry; "
                    "refusing the launch", exc_info=True)
                _pack_name = "A modpack"
            if _pack_name:
                _show_snack(f"{_pack_name} is still installing - wait for it "
                            "to finish, then press Play", duration=5000)
                return False
            _deleted_versions.discard(version_id)  # explicit reinstall
            install_loader = install_loader or state.get("mod_loader") or "vanilla"
            _cancel_event(version_id).clear()
            state["installing_version"] = version_id

        # Update UI to "busy" state. progress_label is reset explicitly: it may
        # still be holding the previous launch's crash message, and leaving a
        # stale "Crashed: ..." line under a new progress bar reads as though the
        # new attempt failed instantly.
        set_button_mode("busy")
        progress_bar.visible = True
        # Reset the bar itself, not just its label. It carries state from the
        # previous run (the last launch ended on value=None, the indeterminate
        # "running" pulse) and its `data` still holds that run's phase maximum.
        # Start indeterminate on purpose: "Preparing" may involve no measurable
        # work at all - an already-installed version reports no progress. A
        # determinate bar pinned at 0% through that reads as frozen; the pulse
        # says "working", and the first real progress_cb makes it determinate.
        set_bar(None)
        progress_bar.data = 1
        progress_label.value = "Preparing"
        progress_title.value = (
            "Minecraft 26.3 · Rust Beta" if rust_engine.is_instance(version_id) else
            f"Minecraft {core.resolve_mc_version(version_id)}"
            f" · {core.SUPPORTED_LOADERS.get(install_loader, install_loader)}")
        progress_stage.value = "PREPARING"
        progress_card.visible = False
        progress_label.visible = True
        progress_spinner.visible = True
        set_status("Preparing", busy=True)
        _launch_toast("Preparing", stage="PREPARING", kind="info",
                      duration=0, with_progress=True, begin=True)
        page.update()

        # Start the installation/launch in a background thread. If the thread
        # cannot even be created, release the claim made above: the worker's
        # finally is what normally clears it, and it will never run here, which
        # would otherwise leave that version permanently un-launchable.
        try:
            threading.Thread(
                target=lambda: do_install_and_launch(version_id, username,
                                                     install_loader, icon_choice),
                daemon=True).start()
        except Exception:
            if state.get("installing_version") == version_id:
                state["installing_version"] = None
            progress_bar.visible = False
            progress_spinner.visible = False
            progress_stage.value = "FAILED"
            progress_label.value = "Couldn't start installation. Try again."
            _sync_play_button()
            _launch_toast("Couldn't start installation. Try again.",
                          stage="FAILED", kind="error", duration=6000)
            raise

        return True

    def on_play_click(*, compatibility_target=None, version_override=None, icon_choice=None):
        """Validate the player name and hand off the selected launch."""
        if instance_storage.blocked() or state.get("java_runtime_busy"):
            return False
        # Settings is the only editor; launch with its last saved name.
        username = (cfg.get("username") or "").strip()
        ok, err = core.validate_username(username)
        if not ok:
            _show_snack(f"{err} Change your username in Settings → Account.", duration=5000)
            return False

        version_id = (compatibility_target[3] if compatibility_target else
                      version_override or version_dropdown.value)
        if not version_id:
            # A silent no-op here reads as a dead button. Say what is missing.
            _show_snack("Pick an instance first, then press Play", duration=4000)
            return False

        # Between the end of the install phase and the game actually spawning
        # there is no install to cancel and no process to quit, but the launch
        # is already committed: a second press here used to start a second
        # game (double playtime, profile lock contention).
        if state.get("launching_version"):
            set_button_mode("launching")
            _show_snack("An instance is still launching - wait for it to "
                        "finish", duration=4000)
            return False

        # The version panel can invoke this directly too. An incomplete
        # install must re-enter the download path instead of launching with a
        # missing client jar; the main action advertises RETRY INSTALL.
        _meta = (state.get("installed_meta") or {}).get(version_id)
        if _meta and _meta.get("incomplete") and not rust_engine.is_instance(version_id):
            # The ordinary install worker skips ids already in state["installed"].
            # Remove this broken entry so the button retries the missing game
            # files before launching, while leaving its metadata available for
            # the user's selected version and progress display.
            state["installed"].discard(version_id)
            version_issue_text.visible = False
            thread_safe_ui.refresh(version_issue_text)

        # A pack install (Modpacks tab / Settings > Import) is writing this
        # version's folder and its (mc, loader) profile right now. Its disk
        # state only LOOKS complete - the base version and loader land first,
        # the mods come after - so launching here is the reported "it said
        # installed while it was still installing mods, and that broke
        # everything". Refuse, and repaint the button to say so rather than
        # leaving a PLAY that silently does nothing.
        _installing_pack = None
        try:
            _installing_pack = core.pack_install_for_instance(version_id)
        except Exception:
            # Same fail-closed rule as _begin_install_and_launch: an unreadable
            # registry is not permission to launch a possibly half-written
            # instance (the old `pass` here was the guard silently failing open).
            logging.getLogger(__name__).warning(
                "pack-install guard could not read the registry; "
                "refusing the launch", exc_info=True)
            _installing_pack = "A modpack"
        if _installing_pack:
            _sync_play_button()
            _show_snack(f"{_installing_pack} is still installing - wait for "
                        "it to finish, then press Play", duration=5000)
            return False

        # Save the last selected version without changing the Settings username.
        if not version_override:
            cfg["last_version"] = version_id
        core.save_config(cfg)
        if friends_service is not None:
            try:
                friends_service.reconcile_username()
            except Exception:
                logging.getLogger(__name__).debug("username reconciliation failed", exc_info=True)

        # The worker checks Java before installing files; the UI stays responsive.
        return _begin_install_and_launch(version_id, username,
            install_loader=(compatibility_target[2] if compatibility_target else
                            (icon_choice or {}).get("loader")),
            icon_choice=icon_choice)

    state['run_content_anyway'] = lambda target: on_play_click(compatibility_target=target)

    _launch_state_lock = threading.RLock()
    _running_liveness = {"stop": None}
    _presence_lock = threading.Lock()

    def _sync_game_presence():
        # Read the current live game after taking the lock so an older exit
        # cannot overwrite the presence of a newer game.
        with _presence_lock:
            sessions = state["running_sessions"]
            active = sessions.get(next(reversed(sessions), None))
            if active and active.get("game_dir"):
                from cubeon import paths
                with _launch_state_lock:
                    if not state.get("launching_version") and state["running_sessions"] is sessions:
                        paths.set_active_game_dir(active["game_dir"])
            if friends_service is not None:
                try:
                    friends_service.set_version(active["version"] if active else None)
                except Exception:
                    logging.getLogger(__name__).debug("game friends presence failed", exc_info=True)
            try:
                username = ((active or {}).get("username") or cfg.get("username") or "")
                activity = {"state": "In the launcher"}
                if active:
                    vid = active["version"]
                    mc = active.get("mc_version") or core.resolve_mc_version(vid)
                    loader = (active.get("loader") or
                              instance_info.describe(vid, state["installed_meta"].get(vid),
                                                     with_mods=False, play_store={})["loader"])
                    activity = {"state": f"{mc} ({instance_info.loader_label(loader)})",
                                "start": int((active.get("started") or time.time()) * 1000)}
                _rpc.set_activity(
                    **activity, large_image=_discord_img, large_text=_discord_img_text,
                    small_image=_discord_img,
                    small_image_provider=lambda: core.get_discord_face_url(username),
                    small_text=username,
                )
            except Exception:
                logging.getLogger(__name__).debug("game Discord presence failed", exc_info=True)

    def _reset_button_after_worker(version_id):
        """Repaint the main button after an install worker ends in cancel or
        error. The old code always painted for the worker's version - but the
        user may have selected a DIFFERENT version mid-install (the guard in
        on_version_selected keeps the button honest meanwhile), and then the
        reset painted a mode for a version nobody is looking at. Selection
        unchanged: the simple recompute; changed: the full selection refresh
        (which also re-arms prefetch for the newly-selected version)."""
        if version_dropdown.value == version_id:
            _sync_play_button()
        else:
            try:
                on_version_selected()
            except Exception:
                _sync_play_button()

    def do_install_and_launch(version_id, username, install_loader=None, icon_choice=None):
        """
        This runs in a background thread. It handles:
          - Verifying installed Java or preparing a managed runtime first
          - Installing the version if not already present
          - Installing Fabric if selected and supported
          - Launching the game with the chosen version
        It uses callbacks to update the UI (progress, status).
        """
        # A game also needs the local Friends bridge so the in-game mod can
        # publish presence and handle invites. Load it on this worker instead
        # of paying the import/service cost during idle launcher startup. The
        # optional social layer must never prevent the core game launch.
        try:
            _ensure_friends_runtime()
        except Exception:
            logging.getLogger(__name__).warning(
                "Friends runtime unavailable; continuing game launch",
                exc_info=True)

        # Cancellation wiring, set up BEFORE the try so the finally block can
        # always clean it up. Registered on state so on_cancel_install finds
        # the right version even if the user changes the dropdown mid-install.
        play_started = time.perf_counter()
        _startup_mark("Play: worker started", since=play_started)
        cancel = _cancel_event(version_id)
        native = rust_engine.is_instance(version_id)
        icon_choice = dict(icon_choice or {})
        resolved_java = None
        compatibility_issue = None
        cancellable = {"on": True}  # disarmed once the launch phase begins

        def _check_cancel():
            """Abort the install at the next step boundary. During the install
            itself the progress callbacks call this per file, which is what
            actually stops mll; the explicit calls below cover the step
            boundaries where no callback would otherwise fire."""
            if cancellable["on"] and cancel.is_set():
                raise _InstallCancelled()

        _deleted_versions.discard(version_id)  # explicit reinstall
        state["installing_version"] = version_id

        try:
            target_version = version_id
            loader_id = install_loader or state["mod_loader"]
            if native:
                loader_id = "vanilla"
            if not native:
                # Java probes can take seconds per executable. Keep them off the
                # click handler, cancellable, and before any game-file writes.
                _check_cancel()
                mc_version = core.resolve_mc_version(version_id)
                installed_choice = instance_info.describe(
                    version_id, (state.get("installed_meta") or {}).get(version_id),
                    with_mods=False, play_store={})
                keep_loader = (version_id in state["installed"] and
                               installed_choice["loader"] == loader_id and
                               not installed_choice["incomplete"])
                if (loader_id != "vanilla" and not keep_loader and
                        not core.is_loader_supported(loader_id, core.resolve_mc_version(version_id))):
                    raise RuntimeError(
                        f"{core.SUPPORTED_LOADERS.get(loader_id, loader_id)} does not support "
                        f"Minecraft {core.resolve_mc_version(version_id)}. "
                        "Choose another version or loader in New instance.")

            # Define callback functions that update UI elements from the
            # background thread. Progress repaints are control-level:
            # install progress arrives once per FILE (a version is ~4000
            # files), so each repaint diffs just the progress row instead
            # of the full mounted tree. They are rate-limited as well: 4000
            # marshalled repaints is enough queued work to keep the window
            # from answering input for the whole download (the "it freezes"
            # report), and a progress bar cannot be read at 4000 fps anyway.
            # Anything that ends a phase paints with force=True, so the last
            # state is never the one that got coalesced away.
            _REPAINT_INTERVAL = 0.1  # seconds; 10 fps
            _repaint_at = {"t": 0.0}

            def _paint_progress(force=False):
                now = time.monotonic()
                if not force and now - _repaint_at["t"] < _REPAINT_INTERVAL:
                    return
                _repaint_at["t"] = now
                _launch_toast(
                    progress_label.value or _status_text(),
                    stage=progress_stage.value,
                    kind="info",
                    duration=0,
                    with_progress=True,
                )

            # "Time left" is measured, never assumed: the estimator watches how
            # fast the fraction has actually moved (see cubeon/eta.py). The
            # label is always rebuilt from the LAST raw status text, so the
            # per-file name mll sends stays visible beside the estimate.
            _eta = cubeon_eta.EtaEstimator()
            _status_line = {"text": "Preparing"}

            def _status_text():
                eta = _eta.text()
                return f"{_status_line['text']} · {eta}" if eta else _status_line["text"]

            def status_cb(text):
                _check_cancel()
                # Third-party status text can carry an object repr (requests
                # does - see cubeon/status_text.py); it never reaches the UI.
                _status_line["text"] = cubeon_status.human(text)
                with thread_safe_ui.TREE_LOCK:
                    progress_label.value = _status_text()
                _paint_progress()

            def progress_cb(val):
                _check_cancel()
                mx = progress_bar.data or 1
                # Clamped: each install phase reports its own max, and a phase
                # that emits progress before its setMax lands would otherwise
                # divide by the previous phase's (smaller) max and overshoot.
                set_bar(val / mx if mx else 0)
                _eta.note(val, mx)
                with thread_safe_ui.TREE_LOCK:
                    progress_label.value = _status_text()
                _paint_progress()

            def max_cb(val):
                _check_cancel()
                with thread_safe_ui.TREE_LOCK:
                    progress_bar.data = val
                _eta.reset()
                set_bar(None)
                _paint_progress()

            if native:
                loader_id = "vanilla"
                launch_mc = rust_engine.VERSION
                rust_engine.install(cfg=cfg, cancel=cancel, status_cb=status_cb,
                                    progress_cb=progress_cb, max_cb=max_cb)
                _check_cancel()
                _rescan_installed()
                _adopt_installed_instance(version_id, "vanilla")
                if icon_choice.get("version_id") == version_id:
                    _save_new_instance_icon(icon_choice, "rust", version_id)
                _paint_progress(force=True)
            else:
                # A working existing JVM wins; otherwise prepare the required
                # runtime before game/loader files, with the same Cancel button.
                _check_cancel()
                with thread_safe_ui.TREE_LOCK:
                    progress_stage.value = "JAVA"
                    progress_bar.data = 1
                _paint_progress(force=True)
                max_cb(1)
                resolved_java = core.jre.ensure_java_for_version(
                    mc_version, cfg.get("java_path"), loader=loader_id,
                    progress_cb=lambda done, total: progress_cb(done / (total or 1)),
                    status_cb=status_cb, cancel_check=_check_cancel)
                _check_cancel()

                # Serialize filesystem writes for this version, with cancellable waits.
                _check_cancel()
                if version_id not in state["installed"]:
                    progress_stage.value = "GAME FILES"
                    _paint_progress(force=True)
                    lock = _install_lock(version_id)
                    # Wait in short slices so cancellation remains responsive.
                    while not lock.acquire(timeout=0.25):
                        _check_cancel()
                        status_cb("Waiting for another installation to finish")
                    try:
                        # A cancel may have arrived while waiting for the lock.
                        _check_cancel()
                        if version_id not in state["installed"]:
                            core.install_version(version_id, progress_cb, status_cb,
                                                 max_cb, cancel_event=cancel,
                                                 # Java was verified above; skip
                                                 # a second Mojang runtime copy.
                                                 explicit_java=True)
                            state["installed"].add(version_id)
                            # Publish it immediately: a fresh install is a new
                            # instance, and the version panel is keyed on the full
                            # metadata map, not on state["installed"].
                            _rescan_installed()
                            _paint_progress(force=True)  # never coalesce the end
                    finally:
                        lock.release()

                # If a mod loader is selected, install it if supported - but only
                # if it isn't already installed for this version, otherwise every
                # single launch re-downloads/reinstalls it for no reason.
                loader_id = install_loader or state["mod_loader"]
                launch_mc = core.resolve_mc_version(version_id)
                selected_instance = instance_info.describe(
                    version_id, state.get("installed_meta", {}).get(version_id), with_mods=False)
                if version_id in state["installed"] and selected_instance["loader"] != "vanilla":
                    loader_id = selected_instance["loader"]
                    launch_mc = selected_instance["base_version"]
                try:
                    for pack in core.list_installed_modpacks():
                        if pack.get("version_id") == version_id:
                            launch_mc = pack.get("mc_version") or launch_mc
                            loader_id = pack.get("loader") or loader_id
                            break
                except Exception:
                    pass
                # Loader support is a property of the *Minecraft version*, not of
                # the raw launch id. version_id can be a loader install row like
                # "fabric-loader-0.19.5-26.1.2" (or a TLauncher-style renamed id);
                # asking is_loader_supported/find_installed_loader_version with
                # that raw id would report "unsupported" and point the existing-
                # install lookup at an empty profile even though the loader is
                # right there. The numeric base is what those checks mean.
                base_version = launch_mc
                if loader_id != "vanilla":
                    loader_label = core.SUPPORTED_LOADERS.get(loader_id, loader_id)
                    keep_selected = (version_id in state["installed"]
                                     and not selected_instance["incomplete"]
                                     and selected_instance["loader"] == loader_id)
                    if keep_selected or core.is_loader_supported(loader_id, base_version):
                        # If the selected row IS already a launchable install of
                        # this loader (a cloned pack instance, the canonical
                        # fabric-loader-... row, an imported TLauncher id), launch
                        # that exact id. Replacing it with the canonical lookup
                        # would silently launch a different instance - and, after
                        # instance isolation, a different mod profile.
                        existing_id = core.find_installed_loader_version(state["installed"], loader_id, base_version)
                        if keep_selected:
                            target_version = version_id
                        elif existing_id:
                            target_version = existing_id
                        else:
                            status_cb(f"Installing {loader_label} loader")
                            progress_stage.value = "MOD LOADER"
                            set_bar(None)
                            _paint_progress(force=True)
                            target_version = core.install_mod_loader(
                                loader_id, base_version, progress_cb, status_cb,
                                max_cb, cancel_event=cancel)
                            _check_cancel()
                            state["installed"].add(target_version)
                            # The loader install is its own launchable instance row
                            # (e.g. "fabric-loader-0.19.5-26.1.2") - without this it
                            # only appeared after some later full list refresh.
                            _rescan_installed()
                            _paint_progress(force=True)  # never coalesce the end
                    else:
                        raise RuntimeError(
                            f"{loader_label} does not support Minecraft {base_version}. "
                            "Choose another version or loader in New instance.")

                reuse_version = icon_choice.get("reuse_version")
                if reuse_version:
                    _check_cancel()
                    status_cb("Creating a separate instance")
                    target_version = instance_info.create_fresh_instance(
                        version_id, reuse_version, loader_id)
                    launch_mc = base_version = reuse_version
                    state["installed"].add(target_version)
                    _rescan_installed()

                # The loader install is done (or was skipped) - the pending arm
                # that put Play into "INSTALL FABRIC & PLAY" mode has served its
                # purpose and must be cleared, so the button returns to a normal
                # "play"/"running" state and lock_loader_to_installed doesn't
                # keep re-arming it on the next version re-selection.
                if (icon_choice.get("version_id") == version_id
                        and icon_choice.get("loader") == loader_id):
                    _save_new_instance_icon(icon_choice, loader_id, target_version)
                if (state.get("pending_loader_install") or {}).get("version_id") == version_id:
                    state["pending_loader_install"] = None

                # A loader install is its own launchable instance. The click that
                # started this worker ran on the base vanilla row, so without this
                # the card/dropdown (and cfg["last_version"] on the next start)
                # kept pointing at vanilla - the "I downloaded Fabric but got
                # vanilla" report. Adopt what we actually installed/selected.
                if target_version != version_id:
                    _adopt_installed_instance(target_version, loader_id)

                # Now that the version (and loader, if any) is installed, the
                # loader choice is locked in - refresh the cached support map and
                # re-lock the switcher so it can't be changed after the fact.
                # (No coalesced-progress flush needed anymore: the progress
                # callbacks repaint their own controls directly.)
                support = dict(loader_check_cache.get(version_id, {}))
                for lid in LOADER_IDS:
                    if lid == "vanilla":
                        continue
                    installed_now = bool(core.find_installed_loader_version(state["installed"], lid, base_version))
                    supported_prev = support.get(lid, (True, False))[0]
                    support[lid] = (supported_prev, installed_now)
                loader_check_cache[version_id] = support
                if version_dropdown.value == version_id:
                    lock_loader_to_installed(version_id, support)
                    style_loader_segments(support)

            # Everything installable is on disk now. From here on the work is
            # local setup + spawning the game, which cannot be interrupted
            # safely - disarm cancellation and flip the button to the honest
            # disabled state so it stops promising an abort that is no longer
            # possible.
            _check_cancel()
            cancellable["on"] = False
            with _launch_state_lock:
                state["installing_version"] = None
                state["launching_version"] = target_version
            set_button_mode("launching")

            # Launch the game
            progress_label.value = "Launching"
            progress_stage.value = "LAUNCHING"
            set_bar(None)
            _launch_toast("Launching", stage="LAUNCHING", kind="info",
                          duration=0, with_progress=True)
            set_status("Running", busy=True)

            # Has the game already exited? launch_game() is non-blocking, so a
            # process that dies immediately reaches on_exit() while this thread
            # is still mid-launch. Both writers check this under the lock so the
            # last word about the run belongs to whichever event really happened
            # last - see the guarded block after launch_game() returns.
            exited = {"done": False, "published": False}
            _exit_lock = threading.Lock()

            # Define callback when game process exits - this is the only place
            # that should put the button back to "play", since launch_game()
            # itself is non-blocking (it spawns the process and returns right
            # away on a background watcher thread).
            def _show_crash_report(reason, lines, session_id):
                """Surface the game's own log instead of one line of text.

                The full log is on disk (cubeon/launch.py tails it); read the
                tail of it so the dialog can show what the game actually said.
                Bounded read: a mod that spams a stack trace every tick can
                produce megabytes, and the dialog only renders ~60k chars.
                """
                try:
                    from cubeon.paths import CUBEON_HOME
                except Exception:
                    CUBEON_HOME = None
                log_text = "\n".join(lines or [])
                log_path = None
                if CUBEON_HOME and session_id:
                    candidate = os.path.join(
                        CUBEON_HOME, f"game-{session_id}.log")
                    if os.path.isfile(candidate):
                        log_path = candidate
                        try:
                            size = os.path.getsize(candidate)
                            with open(candidate, "r", encoding="utf-8",
                                      errors="replace") as fh:
                                if size > 300_000:
                                    fh.seek(size - 300_000)
                                    fh.readline()  # drop the partial line
                                full = fh.read()
                            if full.strip():
                                log_text = full
                        except OSError:
                            pass  # keep the in-memory tail
                label = f"Minecraft {core.resolve_mc_version(target_version) or version_id}"
                try:
                    mc_version = (core.resolve_mc_version(target_version)
                                  if target_version else None)
                except Exception:
                    mc_version = None
                try:
                    loader = instance_info.detect_loader(target_version)
                except Exception:
                    loader = "vanilla"
                try:
                    state["last_crash"] = {
                        "version_id": target_version,
                        "reason": reason,
                        "log_text": log_text,
                        "log_path": log_path,
                    }
                except Exception:
                    pass

                def _open():
                    from ui.crash_report import show_crash_dialog

                    show_crash_dialog(
                        page, reason=reason, log_text=log_text,
                        version_label=label, log_path=log_path,
                        show_snack=_show_snack,
                        mc_version=mc_version, loader=loader,
                        version_id=target_version, launcher_state=state)

                # Mounting a dialog from the watcher thread must happen on the
                # UI loop; fall back to a direct call on harnesses without one
                # (show_crash_dialog swallows its own failures).
                async def _open_async():
                    _open()

                try:
                    page.run_task(_open_async)
                except Exception:
                    _open()

            def on_exit(code, lines=None, session_id=None):
                with thread_safe_ui.TREE_LOCK, _exit_lock:
                    exited["done"] = True
                    try:
                        _handle_game_exit(code, lines, session_id)
                    except Exception:
                        logging.getLogger(__name__).warning("game exit repaint failed", exc_info=True)
                try:
                    core.milestones_end_play_session(session_id=session_id)
                    if state.get("active_tab") == "stats":
                        _cb("stats", "refresh")(background=True)
                except Exception:
                    pass
                _sync_game_presence()

            def _handle_game_exit(code, lines, session_id):
                from cubeon import watchdog
                intentional_stop = watchdog.consume_intentional_stop(session_id)
                current = state["running_sessions"].get(target_version)
                if current and current["session_id"] != session_id:
                    return
                if current:
                    with _launch_state_lock:
                        sessions = dict(state["running_sessions"])
                        sessions.pop(target_version)
                        _set_running_sessions(sessions)

                stopped = code in (-15, 143) and not intentional_stop
                crashed = bool(code) and not intentional_stop and not stopped
                # An older game exiting must leave the current launch's progress alone.
                showing_other_launch = exited["published"] and (
                    state.get("installing_version") or state.get("launching_version"))
                try:
                    if not showing_other_launch:
                        if current:
                            _follow_running_selection({target_version})
                        if crashed or stopped:
                            progress_stage.value = "CRASHED" if crashed else "STOPPED"
                            progress_bar.visible = progress_spinner.visible = progress_percent.visible = False
                            reason = _explain_exit(code, lines)
                            progress_label.value = reason
                            progress_label.visible = progress_card.visible = False
                            _launch_toast(
                                reason,
                                title="Minecraft crashed" if crashed else "Minecraft stopped",
                                stage=progress_stage.value,
                                kind="error" if crashed else "warning",
                                duration=0 if crashed else 8000,
                            )
                            set_status("Crashed" if crashed else "Stopped")
                        else:
                            _show_running_indicator()
                            if exited["published"]:
                                cubeon_toast.dismiss(page, "launch")
                            else:
                                _launch_toast("Minecraft closed", duration=4000)
                    if crashed:
                        _show_crash_report(_explain_exit(code, lines), lines, session_id)
                finally:
                    _sync_play_button()
                    picker.refresh_rows()

            # Keep LAUNCHING claimed throughout backend setup and spawning.
            # The pack lookup above may have changed the resolved loader; carry
            # that SAME loader into launch_game so a vanilla fallback or pack
            # override cannot stage one loader and launch with another.
            launch_loader = loader_id

            # Watch the live game log for an offline-session kick. Cubeon hands
            # the game accessToken "0", so any server that actually verifies the
            # session kicks the player. Two shapes show up in the log:
            #   * the vanilla key `disconnect.loginFailedInfo.invalidSession`
            #     (client gave up, or a strict online-mode server), and
            #   * Velocity's own "You are not logged into your Minecraft
            #     account..." (a cracked-enabled proxy that forwarded the login
            #     but rejected it server-side after hasJoined returned 204).
            # Both are meaningless to a player who thinks the server allows
            # cracked. Translate into a plain-English toast that names the
            # server AND - the confusing case - says when the username itself is
            # a real Minecraft account (cracked servers block premium names to
            # stop impersonation, so the fix is a different username). The
            # premium check is a quick Mojang lookup run on a daemon thread so
            # the log tail never blocks; _show_snack is thread-safe. Server name
            # comes from the game's own most-recent "Connecting to X" line.
            _session_watch = {"server": None, "shown": False}

            def _explain_offline_kick(server, name):
                def _worker():
                    try:
                        from cubeon import remotes as _remotes
                        premium = _remotes.resolve_ign(name) is not None
                    except Exception:  # noqa: BLE001 - network/parse: unknown
                        premium = None
                    if premium:
                        msg = (f"{server} treats your username '{name}' as "
                               f"premium-only, because '{name}' is a real "
                               f"Minecraft account name. Cracked-enabled "
                               f"servers still block premium names to stop "
                               f"impersonation. In the launcher, switch to a "
                               f"non-premium username (Account) and rejoin.")
                    elif premium is False:
                        msg = (f"{server} requires a premium Minecraft "
                               f"account, or wants cracked players to "
                               f"register first. Cubeon is offline-only, so a "
                               f"strict online-mode server can't be joined - "
                               f"but cracked-enabled servers (like mazer.club) "
                               f"work fine.")
                    else:
                        msg = (f"{server} rejected the offline login. Cubeon "
                               f"is offline-only, so it can't join strict "
                               f"online-mode servers; cracked-enabled servers "
                               f"may work.")
                    _show_snack(msg, duration=13000)

                threading.Thread(target=_worker, daemon=True).start()

            def _game_log_cb(line):
                if "Connecting to " in line:
                    try:
                        _session_watch["server"] = \
                            line.split("Connecting to ", 1)[1].split(",")[0].strip()
                    except Exception:
                        pass
                kicked = ("loginFailedInfo.invalidSession" in line
                          or "not logged into your Minecraft account" in line)
                if kicked and not native and not _session_watch["shown"]:
                    _session_watch["shown"] = True
                    server = _session_watch["server"] or "That server"
                    _explain_offline_kick(server, username)

            # Java is prepared when an instance is *installed*, but Play can be
            # reached with nothing suitable: a profile copied from another PC, a
            # managed runtime folder that was cleared, or Settings pointing at a
            # JDK too new for an old version. Prepare it here too, so a first
            # play on this machine is a download - never a Java error loop where
            # pressing Play again can only repeat the same failure.
            if not native:
                with thread_safe_ui.TREE_LOCK:
                    progress_stage.value = "JAVA"
                    progress_label.value = "Preparing Java"
                    progress_label.visible = True
                _launch_toast("Preparing Java", stage="JAVA", kind="info",
                              duration=0, with_progress=True)
                _startup_mark("Play: checking Java", since=play_started)
                resolved_java = core.jre.prepare_launch_java(
                    target_version, cfg.get("java_path"), status_cb=status_cb)
                _startup_mark("Play: Java ready", since=play_started)
                with thread_safe_ui.TREE_LOCK:
                    progress_stage.value = "LAUNCHING"
                    progress_label.value = "Launching"
                _launch_toast("Launching", stage="LAUNCHING", kind="info",
                              duration=0, with_progress=True)

            game = core.launch_game(
                target_version, username,
                launcher_config.instance_ram_mb(cfg, target_version, system_ram_mb),
                cfg["width"], cfg["height"],
                cfg.get("java_path") if native else resolved_java, on_exit=on_exit,
                # Clean numeric version, not the raw launch id - this is the
                # same profile key the Mods tab and modpack installer use.
                # Passing version_id here (as before) meant a TLauncher-style
                # id like "1.20.1-forge-47.2.0" synced from a different,
                # always-empty profile every launch, so mods never applied.
                mc_version=launch_mc, loader=launch_loader,
                cfg=cfg, status_cb=status_cb, log_cb=_game_log_cb,
            )

            _startup_mark("Play: game process launched", since=play_started)
            session_id = getattr(game, "session_id", None)
            with thread_safe_ui.TREE_LOCK, _exit_lock, _launch_state_lock:
                if exited["done"]:
                    return
                exited["published"] = True
                state["launching_version"] = None
                _set_running_sessions({**state["running_sessions"], target_version: {
                    "version": target_version, "session_id": session_id,
                    "pid": getattr(game, "pid", None), "username": username,
                    "mc_version": launch_mc, "loader": "rust" if native else launch_loader,
                    "game_dir": getattr(game, "game_dir", None), "started": time.time(),
                }})
                _sync_play_button()
                _show_running_indicator()
                _watch_game_liveness()
            _sync_game_presence()
            _started_loader = instance_info.loader_label(
                "rust" if native else launch_loader)
            _launch_toast(
                f"{_started_loader} {launch_mc}" if launch_mc else target_version,
                title="Minecraft started",
                kind="ok",
                duration=4000,
            )

            # Remember this launch for the instance panel's "played" label (see
            # cubeon/instances.py). `target_version` is what actually launched,
            # not `version_id`: selecting vanilla can redirect to an installed
            # loader sibling, and the old call stamped the wrong card with
            # "just now". Best-effort - never blocks the launch.
            try:
                instance_info.mark_played(target_version)
                with thread_safe_ui.TREE_LOCK:
                    _refresh_play_instances(force=True)
            except Exception:
                logging.getLogger(__name__).debug("instance play date update failed", exc_info=True)
            try:
                # The panel's rows carry "played <time>"; if it is open, keep
                # that label live instead of waiting for the next reopen.
                picker.refresh_rows()
            except Exception:
                pass

            from cubeon import ui_sounds
            ui_sounds.play("launch")

        except ModCompatibilityError as ex:
            compatibility_issue = ex
            progress_label.value = "Review mod compatibility before playing"
            progress_label.visible = False
            progress_spinner.visible = False
            progress_bar.visible = False
            progress_percent.visible = False
            progress_stage.value = "NEEDS ATTENTION"
            set_status("Mods need attention")
            _launch_toast("Review mod compatibility before playing",
                          stage="NEEDS ATTENTION", kind="warning", duration=6000)
        except Exception as ex:
            # A cancel arrives here as a generic error: install_version wraps
            # whatever its callbacks raise, so the event - not the exception
            # type - is the source of truth for "user chose to stop". A cancel
            # is a choice, not a failure, so it gets its own message and no
            # scary traceback.
            if cancel.is_set() and cancellable["on"]:
                # The installer owns cleanup. Keep a verified base version if
                # cancellation happened later, while adding the loader.
                _rescan_installed()
                progress_label.value = "Install cancelled"
                progress_label.visible = False
                progress_spinner.visible = False
                progress_bar.visible = False
                progress_percent.visible = False
                progress_stage.value = "CANCELLED"
                set_status("Ready")
                _launch_toast("Install cancelled", stage="CANCELLED",
                              kind="info", duration=4000)
                return
            # If anything goes wrong, show error and reset button. The message
            # has to stay on screen - this is the only report the user ever
            # gets, and it used to be lost whenever the repaint didn't land.
            if native:
                logging.getLogger(__name__).error("Cubeon Rust install or launch failed", exc_info=True)
                progress_label.value = cubeon_status.human(str(ex))[:300]
            elif isinstance(ex, FileNotFoundError):
                # The mod-loader installers are the one place we execute
                # another program. A Java that was moved/removed between the
                # resolution in mod_loaders.loader_java() and the exec used to
                # land here as the bare "FileNotFoundError: [WinError 2] The
                # system cannot find the file specified" (the 2026-09-24
                # report), which says nothing about what to do.
                progress_label.value = (
                    "Couldn't start the mod loader installer - the Java it "
                    "needs has moved or been removed. Reinstall Java, or point "
                    "Cubeon at it in Settings, then try again.")[:180]
            else:
                progress_label.value = cubeon_status.human(str(ex))[:300]
            progress_label.visible = False
            progress_spinner.visible = False
            progress_bar.visible = False
            progress_percent.visible = False
            progress_stage.value = "FAILED"
            _rescan_installed()
            set_status("Error")
            _launch_toast(progress_label.value, stage="FAILED",
                          kind="error", duration=8000)
            traceback.print_exc()  # full trace to the console for bug reports
        finally:
            # Whatever happened - success, crash, cancel, or the early return
            # after a launch that died instantly - no install is in flight
            # any more. The button's paint is owned by the paths above (the
            # cancel/error resets, or the running state on success).
            cancellable["on"] = False
            with _launch_state_lock:
                if state.get("installing_version") == version_id:
                    state["installing_version"] = None
                # On the successful path running_version took over before this
                # (see above); any other exit - cancel, error, or a game that
                # died before the spawn - must release the launch claim here.
                if state.get("launching_version") == target_version:
                    state["launching_version"] = None
            _reset_button_after_worker(version_id)
            if compatibility_issue is not None:
                from ui.content_checks import show_content_issues
                show_content_issues(page, state, compatibility_issue.target, compatibility_issue.report,
                                    runtime_versions=compatibility_issue.runtime_versions)

    # --- Server status panel - the right column below the grass block was
    # dead space, and "is my server running" is a genuinely useful thing to
    # surface right here: it's the same version selector Console uses
    # (state["selected_version"]), so this reads live server state without
    # needing its own separate polling loop. ---

    server_status_dot = ft.Container(width=9, height=9, border_radius=RADIUS, bgcolor=TEXT_DIM)
    server_status_text = ft.Text("No server for this version", size=13, color=TEXT_DIM,
                                 font_family=FONT_MONO, weight=ft.FontWeight.W_600)
    server_status_open_console = ft.Container(
        content=ft.Text("Open Console →", size=12, color=ACCENT, weight=ft.FontWeight.W_600),
        ink=False, visible=False,
        on_click=lambda e: switch_tab("server_console"),
    )

    def refresh_server_status_panel():
        version_id = state.get("selected_version")
        try:
            running = bool(version_id) and core.is_server_running(version_id)
        except Exception:
            running = False
        with thread_safe_ui.TREE_LOCK:
            if version_id != state.get('selected_version'):
                return
            if not version_id:
                server_status_dot.bgcolor = TEXT_DIM
                server_status_text.value = "Pick a version to see server status"
                server_status_open_console.visible = False
            elif running:
                server_status_dot.bgcolor = ACCENT
                server_status_text.value = "Server running for this version"
                server_status_open_console.visible = True
            else:
                server_status_dot.bgcolor = TEXT_DIM
                server_status_text.value = "Server not running"
                server_status_open_console.visible = True
        # Three tiny controls changed - a whole-page diff here ran on every
        # version selection / instance-row click for no reason.
        thread_safe_ui.refresh(server_status_panel)

    server_status_panel = ft.Container(
        content=ft.Column(
            [
                section_label("Server status"),
                ft.Row([server_status_dot, server_status_text], spacing=8,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                server_status_open_console,
            ],
            spacing=12,
        ),
        bgcolor=SURFACE, border=ft.border.Border.all(1, BORDER),
        border_radius=RADIUS, padding=24, width=280,
    )

    # -----------------------------------------------------------------
    # MANAGE INSTANCE - rename (nickname) or delete the selected version.
    # "Instance" here == an installed Minecraft version (the dropdown above).
    # Rename stores a per-id label in config (version_labels) instead of
    # renaming the on-disk folder, so it can never break a launch or the
    # loader detection that parses the id. Delete removes only that version's
    # own folder; shared mod profiles, skins, and worlds are left alone.
    # -----------------------------------------------------------------
    def _open_dialog(dlg):
        # Shared cross-Flet dialog plumbing (see cubeon/dialogs.py) - Flet
        # 0.86 exposes show_dialog()/pop_dialog(), not the older open/close.
        cubeon_dialogs.open_dialog(page, dlg)

    def _close_dialog(dlg):
        cubeon_dialogs.close_dialog(page, dlg)

    # Every dialogs.show_snack(...) in the app now slides in top-right.
    cubeon_toast.install(page)
    from cubeon import ui_sounds
    ui_sounds.configure(cfg, resolve_assets_dir())

    def _show_snack(msg, *, duration=4000, action=None, action_label=None):
        """Toast popup used everywhere (thread-safe, never raises).

        text_color is TEXT, never ON_ACCENT: ON_ACCENT is designed to sit on
        the bright ACCENT fill, and on the dark SURFACE_HI toast its contrast
        was 1.06:1 - invisible text, the exact bug that motivates the WCAG-AA
        checks in tools/test_ui_smoke.py. TEXT on SURFACE_HI is 15.7:1.
        """
        cubeon_dialogs.show_snack(page, msg, duration=duration, action=action,
                                  action_label=action_label,
                                  bgcolor=SURFACE_HI, text_color=TEXT)

    def _selected_installed_id():
        """The selected version id iff it's actually installed, else None -
        renaming or deleting an online-only entry that isn't downloaded yet
        is meaningless."""
        vid = version_dropdown.value
        return vid if (vid and vid in state["installed"]) else None

    def on_rename_instance(e=None, vid=None):
        vid = vid or _selected_installed_id()
        if not vid:
            set_status("Install this version before renaming it")
            return
        meta = state["installed_meta"].get(vid, {})
        default_name = meta.get("display_name", vid)
        current = (cfg.get("version_labels") or {}).get(vid) or default_name
        name_field = ft.TextField(
            value=current, label="Instance name", autofocus=True,
            border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
            label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI,
            border_radius=RADIUS, max_length=48,
        )

        def save(e=None):
            new_name = (name_field.value or "").strip()
            labels = dict(cfg.get("version_labels") or {})
            if new_name and new_name != default_name:
                labels[vid] = new_name
            else:
                # Blank, or the same as the default, clears any custom label.
                labels.pop(vid, None)
            cfg["version_labels"] = labels
            core.save_config(cfg)
            _close_dialog(dlg)
            # Optimistically carry the new name into the live state FIRST, so
            # the hero title and the panel label can never disagree with the
            # dropdown while refresh_version_list() re-scans disk. (The
            # 2026-10-26 report: a renamed instance kept its old name after
            # switching until some unrelated refresh rebuilt everything.)
            meta = state.get("installed_meta", {}).get(vid)
            if isinstance(meta, dict):
                meta["display_name"] = new_name or default_name
            version_dropdown.options = [
                ft.dropdown.Option(
                    key=o.key,
                    text=(f"{(new_name or default_name)}  "
                          f"{'⚠' if (state.get('installed_meta') or {}).get(o.key, {}).get('incomplete') else '●'}")
                    if o.key == vid else o.text)
                for o in (version_dropdown.options or [])
            ]
            refresh_version_list()
            # Redraw the panel unconditionally (not only while open): a stale
            # row left in the closed sheet could be clicked later and would
            # switch to the OLD name.
            try:
                picker.rebuild()
            except Exception:
                logging.getLogger(__name__).warning(
                    "instance panel repaint after rename failed", exc_info=True)
            try:
                picker.sync_label()
                update_hero()
            except Exception:
                logging.getLogger(__name__).warning(
                    "rename repaint failed", exc_info=True)
            set_status("Instance renamed")

        name_field.on_submit = save
        dlg = ft.AlertDialog(
            modal=True, bgcolor=SURFACE,
            title=ft.Text(i18n.t("Rename instance"), color=TEXT, weight=ft.FontWeight.W_800),
            content=ft.Container(
                content=ft.Column(
                    [
                        name_field,
                        ft.Text("Leave blank to use the original instance name.",
                                size=12, color=TEXT_DIM),
                    ],
                    spacing=8, tight=True,
                ),
                width=380,
            ),
            actions=[
                ft.TextButton(i18n.t("Cancel"), on_click=lambda e: _close_dialog(dlg)),
                ft.TextButton(i18n.t("Save"), on_click=save, style=ft.ButtonStyle(color=ACCENT)),
            ],
        )
        _open_dialog(dlg)

    def _loader_installs_for(vid):
        """Installed loader instances that inherit from the vanilla `vid`.

        Deleting a vanilla version used to leave its Fabric/Forge/... installs
        behind: the folder still existed but could no longer launch (its base
        client jar was gone), and the Play tab kept offering a dead instance.
        The user asked for the cascade explicitly (2026-10-26).

        Only returns installed loader profiles that actually reference this
        version. Separate installs of the same game version may use another jar.
        """
        try:
            dependents = set(core.dependents_of(vid))
        except Exception:
            dependents = set()
        if not dependents:
            return []
        try:
            installed = core.get_installed_versions()
        except Exception:
            installed = list((state.get("installed_meta") or {}).values())
        out = []
        for v in installed or []:
            other = v.get("id") or v.get("version_id")
            if other not in dependents:
                continue
            if other not in (state.get("installed") or set()):
                continue
            try:
                loader = instance_info.describe(
                    other, v, None, with_mods=False,
                    play_store={}).get("loader")
            except Exception:
                continue
            if loader and loader != "vanilla":
                out.append(other)
        return out

    def _delete_blocker(vid):
        """Never remove a base needed by a live launch, even after confirmation."""
        try:
            affected = {vid, *core.dependents_of(vid)}
            from cubeon import watchdog
            live = {*state["running_sessions"], state.get("installing_version"),
                    state.get("launching_version")}
            live.update(rec.get("version") for rec in watchdog.live_sessions())
            if affected & live:
                return "Can't delete this instance while it or a dependent instance is in use."
            if any(core.pack_install_for_instance(v) for v in affected):
                return "Can't delete this instance while a modpack is installing it or a dependent instance."
        except Exception:
            logging.getLogger(__name__).warning("delete safety check failed", exc_info=True)
            return "Couldn't verify whether this instance is in use. Try deleting it again."
        return None

    def on_delete_instance(e=None, vid=None):
        vid = vid or _selected_installed_id()
        if not vid:
            set_status("Install this version before deleting it")
            return
        blocker = _delete_blocker(vid)
        if blocker:
            set_status(blocker)
            return
        meta = state["installed_meta"].get(vid, {})
        label = (cfg.get("version_labels") or {}).get(vid) or meta.get("display_name", vid)
        # A vanilla base owns its loader installs: deleting "1.21.11" must also
        # remove "fabric-loader-0.19.5-1.21.11" (they share the client jar and
        # the loader folder is dead without it). Only computed for vanilla -
        # deleting a loader instance must never touch its base.
        try:
            is_vanilla = instance_info.describe(
                vid, meta, None, with_mods=False,
                play_store={}).get("loader") in (None, "vanilla")
        except Exception:
            is_vanilla = False
        dependents = _loader_installs_for(vid) if is_vanilla else []
        # Instances whose version JSON inherits from this one keep their own
        # folder, but cannot launch once the base client jar is gone.
        try:
            inheritors = core.dependents_of(vid)
        except Exception:
            inheritors = []
        not_cascaded = [d for d in inheritors if d not in dependents]
        # Isolated instances (modpack clones/private profiles) own a folder full
        # of mods that only they use. It is NOT shared, so it can be offered for
        # deletion - but only with an explicit tick in this dialog.
        try:
            private_profile = core.private_profile_for_deletion(vid)
        except Exception:
            private_profile = None
        delete_profile_cb = ft.Checkbox(
            label=("Also delete this instance's mods and settings ("
                   f"{private_profile[1] / (1024 * 1024):.0f} MB)" if private_profile else ""),
            value=False, active_color=DANGER,
        ) if private_profile else None

        def _forget_one(dead):
            """Forget disk metadata off the UI lock, then reconcile controls."""
            try:
                core.forget_modpack_for_version(dead)
            except Exception:
                pass
            try:
                instance_info.forget_played(dead)
            except Exception:
                pass
            with thread_safe_ui.TREE_LOCK:
                _deleted_versions.add(dead)
                state["installed"].discard(dead)
                (state.get("installed_meta") or {}).pop(dead, None)
                if version_dropdown.value == dead:
                    version_dropdown.value = None
                version_dropdown.options = [
                    o for o in (version_dropdown.options or []) if o.key != dead]
                labels = dict(cfg.get("version_labels") or {})
                if labels.pop(dead, None) is not None:
                    cfg["version_labels"] = labels
                for preference in ("instance_icons", "instance_covers"):
                    artwork = cfg.get(preference)
                    if isinstance(artwork, dict) and dead in artwork:
                        cfg[preference] = {key: value for key, value in artwork.items() if key != dead}
                instance_ram = cfg.get("instance_ram")
                if isinstance(instance_ram, dict) and dead in instance_ram:
                    cfg["instance_ram"] = {vid: value for vid, value in instance_ram.items() if vid != dead}
                if cfg.get("last_version") == dead:
                    cfg["last_version"] = None
                if state.get("selected_version") == dead:
                    state["selected_version"] = None

        def confirm(e=None):
            _close_dialog(dlg)
            with thread_safe_ui.TREE_LOCK, _launch_state_lock:
                if instance_storage.blocked():
                    set_status("Can't delete right now: a download or install is "
                               "using the versions folder. Try again in a moment.")
                    return
                if _deleting_versions:
                    set_status("An instance is already being deleted")
                    return
                blocker = _delete_blocker(vid)
                if blocker:
                    set_status(blocker)
                    return
                _deleting_versions.add(vid)
            # Only the explicit checkbox authorizes private-profile removal.
            remove_profile = bool(delete_profile_cb and delete_profile_cb.value)
            set_status(f"Deleting {label}", busy=True)

            def work():
                try:
                    _delete_confirmed(remove_profile)
                except Exception:
                    logging.getLogger(__name__).exception("instance deletion failed")
                    set_status("Couldn't finish deleting the instance. Check the launcher log and try again.")
                finally:
                    with _launch_state_lock:
                        _deleting_versions.discard(vid)

            try:
                threading.Thread(target=work, daemon=True, name="delete-instance").start()
            except Exception:
                with _launch_state_lock:
                    _deleting_versions.discard(vid)
                set_status("Couldn't start deleting the instance. Try again.")

        def _delete_confirmed(remove_profile):
            blocker = _delete_blocker(vid)
            if blocker:
                set_status(blocker)
                return
            # Re-read ownership before deleting the sidecar; another instance
            # may have begun sharing this profile while the dialog was open.
            current_profile = core.private_profile_for_deletion(vid) if remove_profile else None
            # Delete the vanilla base first; if THAT fails for a real reason,
            # its loader installs are left intact too (nothing half-cascaded).
            try:
                core.delete_version(vid, allow_damaged=True)
            except ValueError as ve:
                # "That version folder no longer exists" means the folder is
                # already gone (a previous delete half-finished, or the user
                # removed it outside the app). The only useful thing left to do
                # is forget it in the UI - raising here is what left a deleted
                # instance stuck on screen forever, unable to be cleared.
                if "no longer exists" not in str(ve):
                    set_status(str(ve))
                    return
            except OSError as ex:
                set_status(f"Couldn't delete {label}: {ex}")
                return
            # Cascade: a vanilla install's loader folders cannot launch once
            # the base client jar is gone, so remove them with it. Re-derive
            # the list here (the dialog may have been open a while) and skip
            # anything currently running/installing.
            if is_vanilla:
                for dep in _loader_installs_for(vid):
                    if _delete_blocker(dep):
                        logging.getLogger(__name__).info(
                            "cascade: keeping %s (in use)", dep)
                        continue
                    try:
                        core.delete_version(dep, allow_damaged=True)
                    except ValueError as ve:
                        if "no longer exists" not in str(ve):
                            logging.getLogger(__name__).warning(
                                "cascade: could not delete %s: %s", dep, ve)
                            continue
                    except OSError as ex:
                        logging.getLogger(__name__).warning(
                            "cascade: could not delete %s: %s", dep, ex)
                        continue
                    _forget_one(dep)
            # Explicit tick only. `private_profile_for_deletion` already
            # refused shared/legacy profiles, and a second instance using the
            # same key makes it return None.
            if (remove_profile and current_profile and private_profile
                    and current_profile[0] == private_profile[0]):
                try:
                    core.delete_instance_profile(current_profile[0])
                except ValueError as ex:
                    logging.getLogger(__name__).warning(
                        "could not delete instance profile: %s", ex)
            # Remove the deleted id from every selection/config surface.
            _forget_one(vid)
            with thread_safe_ui.TREE_LOCK:
                try:
                    refresh_installed_packs()
                except Exception:
                    pass
                try:
                    core.save_config(cfg)
                except Exception:
                    logging.getLogger(__name__).warning(
                        "could not save config after delete", exc_info=True)
                try:
                    refresh_version_list()
                except Exception:
                    # The scan/repaint must never leave the Play tab pointing at
                    # the deleted instance. Pick whatever is still installed.
                    logging.getLogger(__name__).warning(
                        "refresh after delete failed", exc_info=True)
                    remaining = [i for i in (state.get("installed_meta") or {})
                                 if i != vid]
                    if remaining:
                        try:
                            _pick_version(remaining[0])
                        except Exception:
                            logging.getLogger(__name__).warning(
                                "fallback selection after delete failed",
                                exc_info=True)
                            try:
                                update_hero()
                            except Exception:
                                pass
                            try:
                                page.update()
                            except Exception:
                                pass
                    else:
                        version_dropdown.value = None
                        state["selected_version"] = None
                        _sync_instance_actions(None)
                        try:
                            update_hero()
                        except Exception:
                            pass
                        try:
                            page.update()
                        except Exception:
                            pass
                # Re-draw the panel rows unconditionally. When the sheet is closed
                # this clears the old children, so a stale row can never be clicked
                # later (that click used to select - and silently re-download - the
                # instance that had just been deleted).
                try:
                    picker.rebuild()
                except Exception:
                    logging.getLogger(__name__).warning(
                        "instance panel repaint after delete failed", exc_info=True)
                set_status(f"Deleted {label}")

        dlg = ft.AlertDialog(
            modal=True, bgcolor=SURFACE,
            title=ft.Text("Delete instance?", color=TEXT, weight=ft.FontWeight.W_800),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Text(f"This permanently deletes '{label}' and its files from "
                                "your versions folder.", size=13, color=TEXT),
                        *([ft.Text(
                            "Its loader install"
                            + ("s" if len(dependents) != 1 else "")
                            + " will be removed too: "
                            + ", ".join(dependents),
                            size=12, color=DANGER)] if dependents else []),
                        *([ft.Text(
                            ("Another instance needs" if len(not_cascaded) == 1
                             else f"{len(not_cascaded)} other instances need")
                            + " this version and will stop launching if it is "
                            "deleted: " + ", ".join(not_cascaded),
                            size=12, color=DANGER)] if not_cascaded else []),
                        ft.Text("Your mods, skins, and worlds are not affected.",
                                size=12, color=TEXT_DIM),
                        *([delete_profile_cb, ft.Text(
                            "This instance keeps its own mod list: tick to remove "
                            "that folder too (it is used only by this instance).",
                            size=12, color=TEXT_DIM)] if delete_profile_cb else []),
                    ],
                    spacing=8, tight=True,
                ),
                width=380,
            ),
            actions=[
                ft.TextButton(i18n.t("Cancel"), on_click=lambda e: _close_dialog(dlg)),
                ft.TextButton(i18n.t("Delete"), on_click=confirm, style=ft.ButtonStyle(color=DANGER)),
            ],
        )
        _open_dialog(dlg)

    from cubeon import instance_covers
    cover_picker = None
    cover_job = False

    def _instance_cover_ids():
        ids = cfg.get("instance_covers")
        return ids if isinstance(ids, dict) else {}

    def _save_instance_cover(version, cover_id, cover=None):
        previous = _instance_cover_ids()
        covers = dict(previous)
        if cover_id is None:
            covers.pop(version, None)
        else:
            covers[version] = cover_id
        cfg["instance_covers"] = covers
        try:
            core.save_config(cfg)
        except OSError:
            cfg["instance_covers"] = previous
            show_snack(i18n.t("Couldn't save the instance cover."))
            return
        if version == version_dropdown.value:
            _sync_backdrop(version, ready_cover=cover)
        _sync_instance_actions(version_dropdown.value)

    def _pick_instance_cover(e=None):
        nonlocal cover_picker, cover_job
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            version = version_dropdown.value
            if cover_job or version not in state["installed"]:
                return
            cover_job = True
            _sync_instance_actions(version)

        def finish(result=None, error=None):
            nonlocal cover_job
            with thread_safe_ui.TREE_LOCK:
                cover_job = False
                if error:
                    show_snack(f"Couldn't import the cover. {error}")
                elif result and version in state["installed"]:
                    _save_instance_cover(version, *result)
                _sync_instance_actions(version_dropdown.value)

        def picked(files):
            if not files:
                finish()
                return
            path = getattr(files[0], "path", None)
            if not path:
                finish(error="Choose an image saved on this computer.")
                return

            def work():
                try:
                    result = instance_covers.import_cover(path)
                except (OSError, ValueError) as error:
                    finish(error=error if isinstance(error, ValueError) else "The selected file couldn't be read.")
                else:
                    finish(result=result)

            try:
                threading.Thread(target=work, daemon=True, name="instance-cover-import").start()
            except RuntimeError as error:
                finish(error=error)

        try:
            if cover_picker is None:
                cover_picker = ft.FilePicker()
            cover_picker.on_result = lambda event: picked(event.files)
            run_file_picker(
                page, cover_picker, on_files=picked, on_error=lambda error: finish(error=error),
                dialog_title=i18n.t("Choose an instance cover"), allow_multiple=False,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=list(instance_covers.EXTENSIONS),
            )
        except Exception as error:
            finish(error=error)

    def _reset_instance_cover(e=None):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            version = version_dropdown.value
            if not cover_job and version in state["installed"] and version in _instance_cover_ids():
                _save_instance_cover(version, None)

    upload_cover_btn = ft.IconButton(
        ft.Icons.ADD_PHOTO_ALTERNATE_OUTLINED, icon_color=TEXT_DIM, icon_size=18,
        tooltip=theme.hover_hint(i18n.t("Upload cover image")), on_click=_pick_instance_cover,
        width=40, height=40, data="play-upload-cover",
    )
    reset_cover_btn = ft.IconButton(
        ft.Icons.RESTORE_ROUNDED, icon_color=TEXT_DIM, icon_size=18,
        tooltip=theme.hover_hint(i18n.t("Use version artwork")), on_click=_reset_instance_cover,
        width=40, height=40, disabled=True, opacity=.4, data="play-reset-cover",
    )
    rename_instance_btn = ft.IconButton(
        ft.Icons.EDIT_ROUNDED, icon_color=TEXT_DIM, icon_size=18,
        tooltip=theme.hover_hint(i18n.t("Rename instance")), on_click=on_rename_instance,
        style=ft.ButtonStyle(color={ft.ControlState.HOVERED: TEXT}),
    )
    delete_instance_btn = ft.IconButton(
        ft.Icons.DELETE_ROUNDED,
        # A quiet red (not the full DANGER flood) so the destructive affordance
        # reads as destructive before anyone hovers it.
        icon_color=ft.Colors.with_opacity(0.9, DANGER),
        icon_size=18,
        tooltip=theme.hover_hint("Delete instance"), on_click=on_delete_instance,
        # Secondary until the pointer is on it - the destructive action then
        # reads red without the row looking alarming at rest.
        style=ft.ButtonStyle(color={ft.ControlState.HOVERED: DANGER}),
    )

    def _sync_instance_actions(version_id):
        """Keep actions in sync with the selected installed instance."""
        installed_sel = bool(version_id and version_id in state["installed"])
        cover_enabled = installed_sel and not cover_job
        for control, enabled in (
            (rename_instance_btn, installed_sel),
            (delete_instance_btn, installed_sel),
            (upload_cover_btn, cover_enabled),
            (reset_cover_btn, cover_enabled and version_id in _instance_cover_ids()),
        ):
            disabled = not enabled
            opacity = 0.4 if disabled else 1
            if control.disabled != disabled or control.opacity != opacity:
                control.disabled = disabled
                control.opacity = opacity
                thread_safe_ui.refresh(control)

    folder_open_lock = threading.Lock()

    def _open_minecraft_folder(e=None):
        if not folder_open_lock.acquire(blocking=False):
            return
        version_id = state.get("selected_version")

        def _open():
            try:
                from cubeon import desktop_runtime, paths
                desktop_runtime.open_folder(paths.game_dir_for(version_id), windows_explorer=True)
            except Exception as error:
                _show_snack(f"Couldn't open Minecraft folder: {error}", duration=6000)
            finally:
                folder_open_lock.release()

        try:
            threading.Thread(target=_open, daemon=True, name="cubeon-minecraft-folder").start()
        except RuntimeError as error:
            folder_open_lock.release()
            _show_snack(f"Couldn't open Minecraft folder: {error}", duration=6000)

    folder_instance_btn = ft.IconButton(
        ft.Icons.FOLDER_ROUNDED, icon_color=TEXT_DIM, icon_size=18,
        tooltip=theme.hover_hint(i18n.t("Open Minecraft folder")),
        on_click=_open_minecraft_folder, width=40, height=40, data="play-open-folder",
    )

    # -----------------------------------------------------------------
    # PLAY TAB LAYOUT
    #
    # Structure (top to bottom):
    #   PLAY title
    #   HERO PANEL  - the launcher proper: big instance title + meta line,
    #                 account/version controls side by side, loader switcher
    #                 left and a right-aligned PLAY button (~340px) so the
    #                 primary action has weight without becoming a runway.
    # The page ends with the hero card: switching, renaming, and removing
    # instances all live in the right-hand version panel (ui/versions.py).
    # -----------------------------------------------------------------

    # Hero panel widgets -----------------------------------------------------
    hero_title = ft.Text("Minecraft", size=38, color=TEXT, font_family=FONT_DISPLAY,
                         max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
    hero_version_text = ft.Text("", size=12, color=ft.Colors.with_opacity(0.75, TEXT), font_family=FONT_MONO,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
    hero_loader_chip_text = ft.Text("Vanilla", size=12, color=ACCENT,
                                    weight=ft.FontWeight.W_600, font_family=FONT_MONO)
    hero_loader_chip = ft.Container(
        content=hero_loader_chip_text,
        bgcolor=ACCENT_TINT, border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(horizontal=8, vertical=4),
    )
    hero_client_support = ClientSupportBadge()

    # -----------------------------------------------------------------
    # VERSION ART - the Play tab's visual identity.
    #
    _key_art_sizes = version_art.key_art_sizes(resolve_assets_dir())
    _cover_request = None
    _cover_size = None

    def _backdrop_width(src):
        viewport = (getattr(page, "width", None) or _gw, getattr(page, "height", None) or _gh)
        pixel_ratio = getattr(getattr(page, "media", None), "device_pixel_ratio", None)
        size = _key_art_sizes.get(src) if isinstance(src, str) else _cover_size
        return cover_cache_width(size, viewport, pixel_ratio)

    _initial_cover = version_art.key_art_src(
        core.resolve_mc_version(version_dropdown.value) or version_dropdown.value)
    _backdrop_layer = ft.Image(
        src=_initial_cover, cache_width=_backdrop_width(_initial_cover),
        left=0, top=0, width=_gw, height=_gh, data="window-backdrop",
        fit=ft.BoxFit.COVER, filter_quality=ft.FilterQuality.HIGH,
        gapless_playback=True, exclude_from_semantics=True,
    )

    def _update_backdrop(src=None):
        with thread_safe_ui.TREE_LOCK:
            src = _backdrop_layer.src if src is None else src
            cache_width = _backdrop_width(src)
            if (src, cache_width) == (_backdrop_layer.src, _backdrop_layer.cache_width):
                return
            _backdrop_layer.src = src
            _backdrop_layer.cache_width = cache_width
            thread_safe_ui.refresh(_backdrop_layer)

    def _on_backdrop_media_change(e):
        ft.context.disable_auto_update()
        _update_backdrop()

    page.on_media_change = _on_backdrop_media_change

    def _sync_backdrop(version, *, ready_cover=None):
        nonlocal _cover_request, _cover_size
        minecraft_version = core.resolve_mc_version(version) or version
        cover_id = _instance_cover_ids().get(version)
        request = (version, minecraft_version, cover_id)
        with thread_safe_ui.TREE_LOCK:
            if version != version_dropdown.value:
                return
            if _cover_request == request and ready_cover is None:
                return
            _cover_request = request

        def apply(cover):
            nonlocal _cover_size
            with thread_safe_ui.TREE_LOCK:
                if _cover_request is not request:
                    return
                _cover_size = cover.size if cover else None
                chrome_backdrop.set_version(minecraft_version, frost=cover.frost if cover else None)
                _update_backdrop(cover.sharp if cover else version_art.key_art_src(minecraft_version))

        if ready_cover is not None or not instance_covers.valid_id(cover_id):
            apply(ready_cover)
            return

        def load():
            apply(instance_covers.load_cover(cover_id))

        try:
            threading.Thread(target=load, daemon=True, name="instance-cover-load").start()
        except RuntimeError:
            apply(None)

    def _refresh_hero_banner(version):
        # Keep the sharp Play cover and the shared blurred artwork in sync.
        _sync_backdrop(version)

    # Repaint the big button the moment a pack install claims or releases an
    # instance (Modpacks tab / Import). Without this a disabled "INSTALLING..."
    # could outlive a cancelled install, or a finished one would keep saying it
    # until some unrelated repaint. The handler is thread-safe (see
    # thread_safe_ui) and reads live state, so it is correct from any caller.
    try:
        core.add_pack_install_listener(_sync_play_button)
    except Exception:
        logging.getLogger(__name__).warning("pack install listener not wired",
                                            exc_info=True)

    def update_hero():
        """Syncs the hero's big title / meta chips with the current version +
        loader selection. Called wherever those change (version pick, loader
        lock-in after install detection, manual loader switch)."""
        vid = version_dropdown.value
        meta = state["installed_meta"].get(vid) if vid else None
        custom = (cfg.get("version_labels") or {}).get(vid) if vid else None
        # describe() is the one source of truth: it merges the user's nickname,
        # the instance sidecar and the scanned display name. Reading the raw
        # installed_meta here is what could leave the hero on the PREVIOUS
        # name after a rename + switch.
        display = None
        if vid:
            try:
                display = instance_info.describe(
                    vid, meta, custom, with_mods=False,
                    play_store={})["display_name"]
            except Exception:
                display = (meta or {}).get("display_name")
        # A renamed/customised instance leads with its own name; otherwise the
        # title is the version and its installed loader, as on the picker.
        if custom or (display and display != vid):
            hero_title.value = custom or display
        elif vid:
            hero_title.value = _dropdown_label(vid).rstrip(" ●⚠")
        else:
            hero_title.value = "Minecraft"
        hero_version_text.value = vid or "no version selected"
        if rust_engine.is_instance(vid):
            hero_title.value = custom or "Minecraft 26.3"
            hero_version_text.value = "26.3"
        hero_loader_chip_text.value = core.SUPPORTED_LOADERS.get(
            state.get("mod_loader") or "vanilla", "Vanilla")
        hero_loader_chip.visible = bool(vid)
        if rust_engine.is_instance(vid):
            hero_loader_chip_text.value = "Rust · Beta"
        hero_client_support.set_version(
            vid, "rust" if rust_engine.is_instance(vid) else state.get("mod_loader") or "vanilla")
        from cubeon.mods import is_modpack_profile
        try:
            loader = state.get("mod_loader") or "vanilla"
            modded_profile = loader in {"fabric", "quilt", "forge", "neoforge"}
            fps_boost_tile.visible = bool(vid) and not rust_engine.is_instance(vid) and not (
                is_modpack_profile(state.get("selected_mc_version"), loader, vid))
            fps_boost_heading.value = "Performance" if modded_profile else "Graphics"
            fps_boost_tile.tooltip = theme.hover_hint(
                "Adds compatible performance mods and applies video settings."
                if modded_profile else
                "Applies Cubeon's video preset to this vanilla instance. Performance mods need a modded instance.")
        except (OSError, ValueError, RuntimeError):
            # Damaged instances must still render their repair controls.
            fps_boost_tile.visible = False
        _refresh_hero_banner(vid)
        # Plain ft.Text controls only repaint when updated. The selection path
        # deliberately avoids page.update() (it diffs every mounted tab), so
        # without these the new instance name stayed invisible until some
        # unrelated full repaint - the user saw it only after switching to
        # another tab and back. One control-level patch each.
        for _painted in (hero_title, hero_version_text, hero_loader_chip,
                         hero_loader_chip_text, hero_client_support, version_issue_text, fps_boost_tile):
            thread_safe_ui.refresh(_painted)

    fps_boost_heading = ft.Text(
        i18n.t("Performance"), size=12, color=TEXT_DIM,
        font_family=FONT_BODY, weight=ft.FontWeight.W_500)
    fps_boost_tile = ft.Container(
        content=ft.Row(
            [
                ft.Row([
                    fps_boost_heading,
                    fps_boost_switch,
                ], spacing=4, tight=True),
                ft.Container(fps_boost_options, scale=0.92),
            ],
            spacing=6, run_spacing=2, wrap=True,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(left=4),
        tooltip=theme.hover_hint(
            "Adds compatible performance mods on modded instances. Sync game settings reapplies the video preset "
            "at every launch. Off restores previous unchanged graphics settings at next launch."),
        data="play-fps-tile",
    )

    picker.instance_actions.controls = []
    picker.instance_actions.visible = False
    instance_tools = ft.Container(
        ft.Row([folder_instance_btn, upload_cover_btn, reset_cover_btn,
                rename_instance_btn, delete_instance_btn], spacing=0, tight=True),
        bgcolor=ft.Colors.with_opacity(.72, BG), border_radius=RADIUS_LG,
        padding=4, data="play-instance-tools",
    )
    hero_title.weight = ft.FontWeight.W_400
    play_header = ft.Column([
        ft.Row([hero_title]),
        ft.Row([hero_loader_chip, hero_client_support, pack_name_badge,
                hero_version_text], spacing=10),
        version_issue_text,
        loader_status_text,
    ], spacing=10)
    play_home = PlayHome(
        art=_backdrop_layer, hero=play_header, title=hero_title,
        action=play_action_host, actions=instance_tools,
        fps=fps_boost_tile,
    )

    def _fit_play(layout, repaint=True):
        content = layout.content
        play_home.fit(*layout.content_size(), viewport=layout.viewport,
                      art_inset=(content.left, content.top), repaint=repaint)

    play_tab = play_home.root

    # -----------------------------------------------------------------
    # (The skin section now lives inside the Profile dialog - see the
    # "Signed in as" click target near the top of main(), which builds it
    # via build_skin_section() from skin_tab.py.)
    # -----------------------------------------------------------------

    # -----------------------------------------------------------------
    # MODS TAB - manage installed mods and browse/download new ones (see mods_tab.py)
    # -----------------------------------------------------------------
    # -----------------------------------------------------------------
    # Start with lightweight viewports. Local panes can warm on hover;
    # callbacks stay no-ops until the corresponding builder finishes.
    # -----------------------------------------------------------------
    _tab_cbs: dict = {}   # tab key -> the builder's callbacks, once built
    server_views_ready = False
    mods_tab = ft.Container(expand=True)
    modpacks_tab = ft.Container(expand=True)
    server_overview_tab = ft.Container(expand=True)
    server_console_tab = ft.Container(expand=True)
    server_plugins_tab = ft.Container(expand=True)
    server_settings_tab = ft.Container(expand=True)
    stats_tab_host = ft.Container(expand=True)
    chat_tab_host = ft.Container(expand=True)
    settings_tab = ft.Container(expand=True)
    screenshots_return_tab = {"value": "play"}
    screenshots_tab = ft.Column(
        spacing=0, expand=True, data="screenshots-page",
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )

    def _cb(key, name):
        """A builder callback that stays a no-op until its tab is built."""
        def call(*a, **k):
            cbs = _tab_cbs.get(key)
            if cbs:
                return cbs[name](*a, **k)
        return call

    refresh_mods_list = _cb("mods", "refresh")
    load_recommended_mods = _cb("mods", "recommend")
    refresh_browse_for_new_profile = _cb("mods", "browse")
    refresh_installed_packs = _cb("modpacks", "installed")
    load_popular_modpacks = _cb("modpacks", "popular")
    refresh_server_tab = _cb("server", "refresh")

    def _content_backdrop(body, *, tint=None):
        with thread_safe_ui.TREE_LOCK:
            content = launcher_layout.content
            return chrome_backdrop.content_panel(body, left=content.left, top=content.top, tint=tint)

    def _switch_loader_for_mods(loader_id):
        """The loader is fixed at install time (2026-10-26 user ask).

        The Shaders tab used to flip the Play tab's loader behind the user's
        back. That is exactly the "change the modloader on startup" behaviour
        that was removed: a Vanilla instance stays Vanilla, and a loader is
        only chosen when a new instance is downloaded. Tell the user what to
        do instead and leave the selection alone.
        """
        if state.get("mod_loader") == loader_id:
            return True
        set_status("This instance's loader is fixed. Create a new "
                   f"{core.SUPPORTED_LOADERS.get(loader_id, loader_id)} "
                   "instance to use it.")
        return False

    def _build_mods_tab():
        from ui.mods_tab import build_mods_tab

        def prepare_modpacks(_key, generation):
            _ensure_tab('modpacks')
            with thread_safe_ui.TREE_LOCK:
                if (not pack_entry.is_current(generation) or active_tab['value'] != 'mods'
                        or not modpacks_tab.visible or 'modpacks' not in _tab_cbs):
                    return
                modpacks_tab.content.on_detail_change = mods_tab.content.pack_detail_changed
                if modpacks_tab._pending_mount:
                    modpacks_tab._pending_mount = False
                    thread_safe_ui.refresh(modpacks_tab)
            refresh_installed_packs(background=True)
            if not state.get('modpacks_loaded'):
                state['modpacks_loaded'] = True
                load_popular_modpacks()

        pack_entry = TabEntryQueue(page, prepare_modpacks)

        def open_modpacks():
            if modpacks_tab.content is None:
                modpacks_tab.content = loading_rows('Loading modpacks…')
            pack_entry.request('modpacks')

        content, refresh, recommend, browse = build_mods_tab(
            page, cfg, state, version_dropdown,
            section_label=section_label,
            switch_loader=_switch_loader_for_mods,
            modpacks_content=modpacks_tab, on_modpacks_open=open_modpacks,
            on_client_mod_change=_set_client_mod_enabled,
            backdrop=_content_backdrop,
            **THEME,
        )
        with thread_safe_ui.TREE_LOCK:
            mods_tab.content = content
            _tab_cbs["mods"] = {"refresh": lambda: refresh(background=True, navigation=True), "recommend": recommend,
                                "browse": browse}

    # -----------------------------------------------------------------
    # STATS TAB - responsive playtime overview, timeline and server activity.
    # Read-only snapshots of existing state; see ui/stats_tab.py.
    # -----------------------------------------------------------------
    def _build_stats_tab():
        from ui.stats_tab import build_stats_tab

        content, refresh = build_stats_tab(
            page, cfg, state,
            section_label=section_label,
            go_to_tab=switch_tab,
            initial_background=False,
            **THEME,
        )
        with thread_safe_ui.TREE_LOCK:
            stats_tab_host.content = content
            _tab_cbs["stats"] = {"refresh": refresh}

    # Friends is an optional, process-scoped service. Keep its sizeable
    # websocket/crypto/P2P dependency graph out of the idle launcher, then
    # initialize the same service on the first feature that needs it.
    friends_service = None
    friends_client = None
    _friends_module = None
    _friends_runtime_lock = threading.RLock()

    # -----------------------------------------------------------------
    # CHAT TAB - the launcher's social surface: automatic Cubeon identity,
    # friend roster + requests, and encrypted DMs. Talks straight to the
    # process-scoped FriendsService (the same object the in-game mod reaches
    # through the local bridge); see ui/chat_tab.py. Built lazily so no poll
    # thread starts until the user opens the tab.
    # -----------------------------------------------------------------
    def _build_chat_tab():
        _ensure_friends_runtime()
        from ui.chat_tab import build_chat_tab

        content, refresh = build_chat_tab(
            page, cfg, state, friends_service,
            section_label=section_label,
            show_notice=lambda text, error: cubeon_toast.show(
                page, text, kind="error" if error else "info"),
            **THEME,
        )
        with thread_safe_ui.TREE_LOCK:
            chat_tab_host.content = content
            _tab_cbs["chat"] = {"refresh": refresh}
    # -----------------------------------------------------------------
    # MODPACKS TAB - install a whole Modrinth .mrpack (version + loader +
    # mods + config) in one click (see modpacks_tab.py / cubeon/modpacks.py).
    # -----------------------------------------------------------------
    def go_to_pack(meta):
        """Handoff from the Modpacks tab: after a pack installs (or when the
        user taps an installed pack's Play), make it the active version on the
        Play tab and jump there.

        Once installed, a modpack is a normal launchable instance. Packs
        installed before instance isolation share the (mc_version, loader)
        profile; new packs own a cloned version folder with a private profile
        recorded in its sidecar. Selecting the pack's own launch id is what
        makes the launch sync read that exact profile, so the pack's mods AND
        the skin/cape mod load. The numeric MC version is only a fallback for
        legacy installs whose version row disappeared."""
        refresh_version_list()
        mc = meta.get("mc_version")
        loader = meta.get("loader") or "vanilla"
        # Prime the loader BEFORE selecting the version: on_version_selected ->
        # refresh_loader_support -> lock_loader_to_installed reads
        # state["mod_loader"] and keeps it when installed, so a version carrying
        # more than one loader still locks to this pack's loader.
        if loader in LOADER_IDS:
            state["mod_loader"] = loader
            loader_toggle.selected_index = LOADER_IDS.index(loader)
        # Prefer the pack's own launchable id. An isolated pack owns a cloned
        # version folder and a private mod profile; selecting the bare numeric
        # version would point Play (and the launch sync) at a different
        # instance. Fall back to the numeric version only for legacy installs
        # whose version_id row is gone, then to the raw id as a last resort.
        options = {o.key for o in (version_dropdown.options or [])}
        pack_id = meta.get("version_id")
        if pack_id and pack_id in options:
            target = pack_id
        elif mc and mc in options:
            target = mc
        else:
            target = pack_id
        if target and target in options:
            version_dropdown.value = target
            state["selected_version"] = target
            on_version_selected()  # also derives/sets state["selected_mc_version"]
        switch_tab("play")
        page.update()

    def _build_modpacks_tab():
        from ui.modpacks_tab import build_modpacks_tab

        content, installed, popular = build_modpacks_tab(
            page, cfg, state,
            section_label=section_label, go_to_pack=go_to_pack, embedded=True,
            **THEME,
        )
        with thread_safe_ui.TREE_LOCK:
            modpacks_tab._pending_mount = True
            modpacks_tab.content = content
            _tab_cbs["modpacks"] = {"installed": installed, "popular": popular}

    # -----------------------------------------------------------------
    # SERVERS GROUP - host a local server for the selected version.
    # The server panes share the selected instance and its hosting lifecycle.
    # -----------------------------------------------------------------
    def _build_server_tab():
        _ensure_friends_runtime()
        from ui.server_tab import build_server_tab

        overview, console, settings, plugins, refresh = build_server_tab(
            page, cfg, state,
            section_label=section_label, pixel_divider=pixel_divider, on_ready=_server_views_ready,
            on_open_settings=lambda e: switch_tab("server_settings"),
            **THEME,
        )

        with thread_safe_ui.TREE_LOCK:
            server_overview_tab.content = overview
            server_console_tab.content = console
            server_settings_tab.content = settings
            server_plugins_tab.content = plugins
            _tab_cbs["server"] = {"refresh": refresh}

    def _build_screenshots_tab():
        from ui.screenshot_gallery import build_screenshot_gallery_tab

        content, refresh = build_screenshot_gallery_tab(
            page, on_back=lambda e: switch_tab(screenshots_return_tab["value"]),
            initial_scan=False,
        )
        with thread_safe_ui.TREE_LOCK:
            screenshots_tab.controls[:] = [content]
            _tab_cbs["screenshots"] = {"refresh": refresh}

    def _build_profile_tab():
        rebuild_skin_section()
        with thread_safe_ui.TREE_LOCK:
            _tab_cbs["profile"] = {"refresh": refresh_profile_tab}

    def _ensure_tab(key):
        """Build a lazy tab once and leave failures retryable."""
        if key in _tab_cbs or key not in _TAB_BUILDERS:
            return
        try:
            _TAB_BUILDERS[key]()
            return key in _tab_cbs
        except Exception:
            traceback.print_exc()

    # -----------------------------------------------------------------
    # FRIENDS - unique Cubeon name, presence (online + which version they're
    # playing), friend requests, and P2P worlds.
    #
    # There is no Friends *tab*: the UI is the in-game "Cubeon Friends" mod
    # (see mod/), which draws Minecraft's own widgets and talks to the launcher
    # over the localhost bridge. Friends belong in the game's pause menu, where
    # you actually are when you want to invite someone - not behind an
    # alt-tab. FriendsService owns everything the tab used to: the realtime
    # client's callbacks, the P2P state machine, and the bridge endpoints. It's
    # created here and lives for the whole process so presence keeps flowing no
    # matter which tab is showing. See cubeon/friends_service.py.
    # -----------------------------------------------------------------
    # Development builds run the Friends bridge/service. Public builds omit
    # it entirely, so they make no Friends network connection or localhost
    # bridge and remain a normal launcher while the feature is in development.
    #
    # Process-scoped (like the Discord presence above): the process can be
    # relaunched in place (Settings > Restart, GPU-crash recovery), so
    # several sessions can exist in ONE process over its life. The
    # service must not be rebuilt per session - FriendsClient.on() has no
    # unregister, so a second instance would double every event, and a
    # second local_api server would steal the mod's token file. Instead the
    # first session's instances are kept; only their cfg/state references
    # are re-pointed at the current session's dicts (both are plain dicts
    # the service reads live).
    def _ensure_friends_runtime():
        """Load and start Friends only when a feature actually needs it."""
        nonlocal friends_service, friends_client, _friends_module

        with _friends_runtime_lock:
            if not friends_enabled():
                friends_service = None
                friends_client = None
                return None, None

            if _friends_module is None:
                from cubeon import friends as _friends_module

            if _session_runtime["friends_service"] is None:
                from cubeon.friends_service import FriendsService

                _session_runtime["friends_client"] = _friends_module.FriendsClient()
                _session_runtime["friends_service"] = FriendsService(
                    cfg, state, _session_runtime["friends_client"])
            else:
                _svc = _session_runtime["friends_service"]
                _svc.cfg = cfg
                _svc.state = state
                _svc._save_config = lambda: core.save_config(cfg)

            friends_service = _session_runtime["friends_service"]
            friends_client = _session_runtime["friends_client"]
            friends_service.set_notice_handler(lambda text, error=False: _show_snack(text))
            if not friends_service._started:
                friends_service.start()
            if friends_service is not None:
                try:
                    friends_service.reconcile_username()
                except Exception:
                    logging.getLogger(__name__).debug(
                        "username reconciliation failed", exc_info=True)
            if friends_client is not None and friends_client.is_available:
                try:
                    _friends_module.ensure_identity()
                except Exception:
                    traceback.print_exc()
                friends_client.connect()
            return friends_service, friends_client

    # -----------------------------------------------------------------
    # SETTINGS TAB
    # -----------------------------------------------------------------

    # RAM slider - bounded by *this machine's* actual RAM instead of a
    # hardcoded 16384 MB ceiling. That hardcoded max was the bug: a machine
    # with only 8 GB total could still drag the slider up to 16 GB and hand
    # Java an -Xmx bigger than physically available RAM, which reliably
    # crashes Minecraft (or thrashes the whole OS) instead of failing with
    # a clear message.
    #
    # Fix:
    #   - max = detected system RAM (so you can never select more than you
    #     actually have)
    #   - default / recommended point = half of system RAM, shown as a
    #     labelled tick and used to seed new configs
    #   - going above the half point still works (some people do want to
    #     push higher) but shows an explicit warning instead of pretending
    #     it's a normal position on the slider
    system_ram_mb = core.get_system_ram_mb()
    recommended_ram_mb = core.recommended_max_ram_mb(system_ram_mb)
    # Keep a sane minimum (Minecraft won't launch well under ~1GB) and never
    # let max fall below min, e.g. a very low-RAM host.
    ram_min_mb = launcher_config.MIN_CLIENT_RAM_MB
    ram_max_mb = launcher_config.client_ram_max_mb(system_ram_mb)
    _ram_divisions = (ram_max_mb - ram_min_mb) // launcher_config.CLIENT_RAM_STEP_MB
    initial_ram = launcher_config.instance_ram_mb(cfg, version_dropdown.value, system_ram_mb)

    # The old version drew a static green-to-red gradient bar UNDER a fully
    # transparent Slider. That's what made it look broken: the gradient's red
    # end always sat at the right edge of the track regardless of the actual
    # value, so a slider sitting at its minimum still showed mostly
    # yellow/red - visually implying "almost maxed out" while the label right
    # below it said the opposite. The transparent thumb was also nearly
    # invisible against the dark track, so there was nothing to actually look
    # at to see where the slider currently was.
    #
    # Fixed by letting Slider draw its own active/inactive track (so the
    # colored portion genuinely stops at the thumb) and giving the thumb a
    # solid, visible color. The active color still shifts green -> red, but
    # now the red kicks in only once you cross the recommended half-point,
    # not just from raw slider position.
    def _ram_color(value: float) -> str:
        """Green up to the recommended half-point, then blends toward red
        as you push further above it, reaching full red at the max."""
        if value <= recommended_ram_mb:
            return ACCENT
        span = max(ram_max_mb - recommended_ram_mb, 1)
        frac = (value - recommended_ram_mb) / span
        frac = max(0.0, min(1.0, frac))
        lo = tuple(int(ACCENT[i:i + 2], 16) for i in (1, 3, 5))
        hi = tuple(int(DANGER[i:i + 2], 16) for i in (1, 3, 5))
        mixed = tuple(round(lo[c] + (hi[c] - lo[c]) * frac) for c in range(3))
        return "#{:02x}{:02x}{:02x}".format(*mixed)

    ram_slider = ft.Slider(
        min=ram_min_mb, max=ram_max_mb, divisions=_ram_divisions, value=initial_ram,
        active_color=_ram_color(initial_ram), inactive_color=SURFACE_HI,
        thumb_color=_ram_color(initial_ram),
        label="{value} MB",
        interaction=ft.SliderInteraction.TAP_AND_SLIDE,
    )
    ram_range_row = ft.Row(
        [
            ft.Text(f"{ram_min_mb} MB", size=11, color=TEXT_DIM, font_family=FONT_MONO),
            ft.Text(f"Recommended: {recommended_ram_mb} MB (half of {system_ram_mb} MB detected)",
                    size=11, color=TEXT_DIM, font_family=FONT_MONO),
            ft.Text(f"{ram_max_mb} MB", size=11, color=TEXT_DIM, font_family=FONT_MONO),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )
    ram_label = ft.Text(f"{initial_ram} MB maximum", size=13, color=TEXT_DIM, font_family=FONT_MONO)
    ram_instance_note = ft.Text(size=12, color=TEXT_DIM, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS)
    ram_warning = ft.Text(
        "",
        size=12, color=DANGER, font_family=FONT_MONO, visible=False,
    )

    def _update_ram_warning(value: int):
        if value > recommended_ram_mb:
            ram_warning.value = (
                f"⚠ Above the recommended {recommended_ram_mb} MB. "
                "Leave memory for your system and other apps."
            )
            ram_warning.tooltip = theme.hover_hint(
                "Allocating too much RAM to Minecraft can starve your computer "
                "and other apps, or cause instability.")
            ram_warning.visible = True
        else:
            ram_warning.visible = False

    def _ram_choice(vid):
        if not vid:
            return cfg.get("ram_mb")
        preferences = cfg.get("instance_ram")
        return preferences.get(vid) if isinstance(preferences, dict) else None

    def _set_ram_choice(vid, value):
        if not vid:
            cfg["ram_mb"] = value
            return
        preferences = cfg.get("instance_ram")
        choices = dict(preferences) if isinstance(preferences, dict) else {}
        if value is None:
            choices.pop(vid, None)
        else:
            choices[vid] = value
        cfg["instance_ram"] = choices

    _ram_saved = {"version": None, "value": _ram_choice(None)}

    def _paint_ram_value(value, *, thumb):
        if thumb:
            ram_slider.value = value
            ram_slider.active_color = ram_slider.thumb_color = _ram_color(value)
            thread_safe_ui.refresh(ram_slider)
        ram_label.value = f"{value} MB maximum"
        _update_ram_warning(value)
        thread_safe_ui.refresh(ram_label)
        thread_safe_ui.refresh(ram_warning)

    def _persist_ram_choice():
        vid, previous = _ram_saved["version"], _ram_saved["value"]
        current = _ram_choice(vid)
        if current == previous:
            return None
        try:
            core.save_config(cfg)
        except Exception as error:
            _set_ram_choice(vid, previous)
            return error
        _ram_saved["value"] = current
        return None

    def on_ram_change(e):
        """Update the launch setting and visuals without disk writes per tick.

        Launch reads cfg, so it must match the displayed value even if a
        keyboard change or interrupted drag has not delivered change_end.
        Disk persistence stays deferred to release or focus loss.
        Keep the native thumb moving without sending its value back mid-drag.
        Only the readout/warning repaint; colors update once on release.
        """
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            value = int(ram_slider.value)
            vid = _ram_saved["version"]
            if value != launcher_config.instance_ram_mb(cfg, vid, system_ram_mb):
                _set_ram_choice(vid, value)
            _paint_ram_value(value, thumb=False)

    def on_ram_change_end(e):
        """Persist the allocation once, when the user lets go of the slider.

        Guarded so a read-only config (or a full disk) surfaces as a message
        instead of an exception escaping a UI handler, which Flet swallows -
        leaving the user staring at a slider that "didn't stick".
        """
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            on_ram_change(e)
            error = _persist_ram_choice()
            _paint_ram_value(launcher_config.instance_ram_mb(
                cfg, _ram_saved["version"], system_ram_mb), thumb=True)
            if error is not None:
                ram_warning.value = f"⚠ Couldn't save the RAM setting: {error}"
                ram_warning.tooltip = theme.hover_hint(ram_warning.value)
                ram_warning.visible = True
                thread_safe_ui.refresh(ram_warning)

    def _sync_ram_selection():
        with thread_safe_ui.TREE_LOCK:
            selected = version_dropdown.value
            vid = selected if selected in state["installed"] else None
            is_rust = rust_engine.is_instance(vid)
            label = ("Rust manages its own memory." if is_rust else
                     (_dropdown_label(vid) or vid) if vid else "Default for new instances")
            if ram_instance_note.value == label and _ram_saved["version"] == vid:
                return
            if _persist_ram_choice() is not None:
                _show_snack("Couldn't save the previous instance's RAM setting.")
            _ram_saved.update(version=vid, value=_ram_choice(vid))
            ram_instance_note.value = label
            ram_slider.disabled = is_rust
            _paint_ram_value(launcher_config.instance_ram_mb(cfg, vid, system_ram_mb), thumb=True)
            thread_safe_ui.refresh(ram_instance_note)
            refresh_memory = getattr(ram_slider, "cubeon_refresh_memory", None)
            if refresh_memory is not None:
                refresh_memory()

    ram_slider.on_change = on_ram_change
    # on_change_end exists in this Flet generation (0.86.x) and fires on drag
    # release / keyboard step. Unknown control attrs are silently dropped by
    # Flet, so this is a no-op on a build without it rather than a crash.
    ram_slider.on_change_end = on_ram_change_end
    ram_slider.on_blur = on_ram_change_end

    # Width and height input fields
    width_field = ft.TextField(
        value=str(cfg["width"]), label="Width", width=140,
        border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
        keyboard_type=ft.KeyboardType.NUMBER,
    )
    height_field = ft.TextField(
        value=str(cfg["height"]), label="Height", width=140,
        border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
        keyboard_type=ft.KeyboardType.NUMBER,
    )
    # Java path input (optional)
    java_path_field = ft.TextField(
        value=cfg.get("java_path") or "", label=i18n.t("Java path"),
        hint_text="Leave blank to auto-detect",
        border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
    )

    # Extra JVM flags the player can add on top of Cubeon's tuned defaults,
    # e.g. "-Dsome.prop=value -XX:MaxGCPauseMillis=100". One line, split on
    # whitespace (quotes respected). Saved like every other Settings field.
    custom_jvm_field = ft.TextField(
        value=cfg.get("custom_jvm_flags") or "", label=i18n.t("Custom JVM flags"),
        hint_text="e.g. -Dsome.prop=value -XX:MaxGCPauseMillis=100",
        border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
    )

    def save_settings(e=None):
        """Saves width/height/java_path/custom JVM flags from the UI fields
        to the config file. Called on field blur/submit by the Settings tab
        (instant save - there is no Save button anymore)."""
        values = {}
        for key, field, default, minimum, maximum in (
            ("width", width_field, 1280, 320, 7680),
            ("height", height_field, 720, 240, 4320),
        ):
            try:
                value = int(field.value)
            except (TypeError, ValueError, OverflowError):
                value = default
            values[key] = max(minimum, min(maximum, value))
        values["java_path"] = (java_path_field.value or "").strip() or None
        values["custom_jvm_flags"] = (custom_jvm_field.value or "").strip()
        # Normalize only after publication succeeds. A failed save leaves the
        # editable text and the launch configuration at their prior values.
        candidate = dict(cfg)
        candidate.update(values)
        core.save_config(candidate)
        cfg.update(values)
        for key, field in (("width", width_field), ("height", height_field)):
            field.value = str(values[key])
            thread_safe_ui.refresh(field)
        return True

    # Client and skin-loader switches save independently; launch preparation
    # applies each preference before staging the active instance's mods.
    client_mod_cb = ft.Switch(
        value=bool(cfg.get("client_mod_enabled", True)),
        active_color=ACCENT, scale=0.85, data="cubeon-client-enabled",
    )
    csl_cb = ft.Switch(value=bool(cfg.get("csl_enabled", True)),
                       active_color=ACCENT, scale=0.85, data="csl-enabled")

    def _game_feature_change(key, control, label):
        def changed(e):
            with thread_safe_ui.TREE_LOCK:
                existed, previous = key in cfg, cfg.get(key, True)
                cfg[key] = bool(control.value)
                try:
                    core.save_config(cfg)
                except Exception:
                    if existed:
                        cfg[key] = previous
                    else:
                        cfg.pop(key, None)
                    control.value = previous
                    set_status(f"Could not save {label} settings")
                    saved = False
                else:
                    set_status(f"{label} {'enabled' if control.value else 'disabled'}. Applies on the next launch.")
                    saved = True
                thread_safe_ui.refresh(control)
                if key == 'client_mod_enabled' and mods_tab.content is not None:
                    mods_tab.content.refresh_client_preference()
                return saved
        return changed

    client_mod_cb.on_change = _game_feature_change("client_mod_enabled", client_mod_cb, "Cubeon Client")
    csl_cb.on_change = _game_feature_change("csl_enabled", csl_cb, "CustomSkinLoader")

    def _set_client_mod_enabled(enabled):
        with thread_safe_ui.TREE_LOCK:
            client_mod_cb.value = bool(enabled)
            return client_mod_cb.on_change(None)

    def _save_launcher_preferences(values, error):
        with thread_safe_ui.TREE_LOCK:
            previous = {key: (key in cfg, cfg.get(key)) for key in values}
            cfg.update(values)
            try:
                core.save_config(cfg)
            except Exception:
                for key, (existed, value) in previous.items():
                    if existed:
                        cfg[key] = value
                    else:
                        cfg.pop(key, None)
                set_status(error)
                return False
            return True

    # Custom window frame (Windows + Linux, 2026-10-26: the user asked for the
    # branded frame on Linux too). The frame is applied while the window is
    # still HIDDEN at startup, so this needs a relaunch - the same contract as
    # the glass background above. Built only on the platforms that support it:
    # a toggle that can never do anything is worse than no toggle. See
    # cubeon/winchrome.py for the platform policy.
    custom_chrome_cb = None
    if sys.platform == "win32" or sys.platform.startswith("linux"):
        custom_chrome_cb = ft.Switch(
            value=bool(winchrome.custom_chrome_enabled(cfg)),
            active_color=ACCENT, scale=0.85,
        )

        def on_custom_chrome_change(e):
            ft.context.disable_auto_update()
            with thread_safe_ui.TREE_LOCK:
                if not _save_launcher_preferences(
                    {winchrome.CONFIG_KEY: bool(custom_chrome_cb.value), "custom_window_chrome_chosen": True},
                    "Couldn't save the title bar setting"):
                    custom_chrome_cb.value = bool(winchrome.custom_chrome_enabled(cfg))
                else:
                    set_status("Custom window frame " +
                               ("on - restart Cubeon to apply" if custom_chrome_cb.value
                                else "off - restart Cubeon to apply"))
                thread_safe_ui.refresh(custom_chrome_cb)

        custom_chrome_cb.on_change = on_custom_chrome_change

    # "Tidy up files": runs cubeon/maintenance.py's organizer on demand. It is
    # idempotent and never touches game content, so the button is always safe
    # to press; it reports what it did in the status line. The same pass also
    # runs automatically at startup unless auto_organize_files is turned off.
    def run_tidy_up(e=None):
        set_status("Tidying up Cubeon's files…")

        def _work():
            try:
                rep = maintenance_mod.organize(apply=True)
                set_status(maintenance_mod.summary(rep, applied=True))
            except Exception:
                logging.getLogger(__name__).warning("tidy up failed", exc_info=True)
                set_status("Couldn't tidy the files - see the log for details")

        threading.Thread(target=_work, name="cubeon-tidy-up", daemon=True).start()

    tidy_btn = ft.Container(
        content=ft.Text("Tidy up files", color=TEXT, weight=ft.FontWeight.W_600, size=14),
        bgcolor=SURFACE_HI, border=ft.border.Border.all(1, BORDER), border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(vertical=12),
        alignment=ft.Alignment.CENTER, ink=False, on_click=run_tidy_up,
    )

    # Java probing can take eight seconds per broken executable. Settings'
    # informational label must not hold the splash open; populate it after paint.
    detected_java_label = ft.Text(
        i18n.t("Detected automatically"), size=11.5, color=TEXT_FAINT,
        font_family=FONT_MONO, rtl=False, max_lines=2,
        overflow=ft.TextOverflow.ELLIPSIS,
    )

    def _java_runtime_ready(java_path):
        detected_java_label.value = f"{i18n.t('Found')}: {java_path}"
        detected_java_label.tooltip = theme.hover_hint(java_path)
        thread_safe_ui.refresh(detected_java_label)

    # -----------------------------------------------------------------
    # BACKUP SYSTEM (Settings tab)
    # -----------------------------------------------------------------
    # Backs up config, mod profiles, skins/capes, profile picture, and
    # local server configs into a single zip under CUBEON_HOME/backups.
    # World saves are excluded by default (opt-in) since they live under
    # the shared .minecraft dir and can be many GB. See cubeon/backup.py.
    backup_settings = core.backup_module.load_backup_settings()

    backup_status_text = ft.Text("", size=12, color=TEXT_DIM, font_family=FONT_MONO)

    def _refresh_backup_status():
        existing = core.backup_module.list_backups()
        if not existing:
            value = "No backups yet."
        else:
            newest = existing[0]
            import datetime
            when = datetime.datetime.fromtimestamp(newest.created_ts).strftime("%Y-%m-%d %H:%M")
            value = (f"{len(existing)} backup(s) saved. Most recent: {when} "
                     f"({core.backup_module.human_size(newest.size_bytes)}).")
        with thread_safe_ui.TREE_LOCK:
            backup_status_text.value = value
            backup_status_text.tooltip = theme.hover_hint(value)
            backup_status_text.color = TEXT_DIM
            thread_safe_ui.refresh(backup_status_text)

    _refresh_backup_status()

    backup_enabled_switch = ft.Switch(
        value=backup_settings["enabled"], active_color=ACCENT, scale=0.85,
    )

    frequency_dropdown = ft.Dropdown(
        value=backup_settings["frequency"],
        label="How often",
        options=[
            ft.dropdown.Option("manual", "Manual only"),
            ft.dropdown.Option("daily", "Daily"),
            ft.dropdown.Option("weekly", "Weekly"),
        ],
        border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        bgcolor=SURFACE_HI, border_radius=RADIUS, expand=True,
        disabled=not backup_settings["enabled"],
    )

    include_saves_switch = ft.Switch(
        value=backup_settings["include_saves"], active_color=ACCENT, scale=0.85,
    )

    keep_last_field = ft.TextField(
        value=str(backup_settings["keep_last"]),
        label="Keep last", hint_text="0 = keep all",
        width=150, border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
        label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
        keyboard_type=ft.KeyboardType.NUMBER,
        disabled=not backup_settings["enabled"],
    )

    def _persist_backup_settings():
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            candidate = dict(backup_settings)
            try:
                keep = max(0, int(keep_last_field.value or 5))
            except (ValueError, TypeError, OverflowError):
                backup_enabled_switch.value = backup_settings["enabled"]
                frequency_dropdown.value = backup_settings["frequency"]
                include_saves_switch.value = backup_settings["include_saves"]
                keep_last_field.error = "Enter a whole number. Use 0 to keep all."
                for control in (backup_enabled_switch, frequency_dropdown, include_saves_switch, keep_last_field):
                    thread_safe_ui.refresh(control)
                return False
            frequency = frequency_dropdown.value
            if frequency not in ("manual", "daily", "weekly"):
                frequency = backup_settings["frequency"]
            candidate.update(enabled=bool(backup_enabled_switch.value), frequency=frequency,
                             include_saves=bool(include_saves_switch.value), keep_last=keep)
            try:
                if candidate != backup_settings:
                    core.backup_module.save_backup_settings(candidate)
            except Exception:
                backup_enabled_switch.value = backup_settings["enabled"]
                frequency_dropdown.value = backup_settings["frequency"]
                include_saves_switch.value = backup_settings["include_saves"]
                keep_last_field.value = str(backup_settings["keep_last"])
                keep_last_field.error = None
                set_status("Couldn't save backup settings")
                saved = False
            else:
                backup_settings.update(candidate)
                keep_last_field.value = str(keep)
                keep_last_field.error = None
                set_status("Backup settings saved")
                saved = True
            frequency_dropdown.disabled = keep_last_field.disabled = not backup_settings["enabled"]
            for control in (backup_enabled_switch, frequency_dropdown, include_saves_switch, keep_last_field):
                thread_safe_ui.refresh(control)
            return saved

    def on_backup_enabled_change(e):
        return _persist_backup_settings()

    def on_backup_setting_change(e):
        return _persist_backup_settings()

    backup_enabled_switch.on_change = theme.toggle_wrap(on_backup_enabled_change, backup_enabled_switch)
    frequency_dropdown.on_select = on_backup_setting_change
    include_saves_switch.on_change = theme.toggle_wrap(on_backup_setting_change, include_saves_switch)
    keep_last_field.on_blur = on_backup_setting_change
    keep_last_field.on_submit = on_backup_setting_change

    backup_busy = {"value": False}

    def _sync_backup_busy():
        for control in (backup_now_btn, restore_btn):
            control.disabled = backup_busy["value"]
            target = getattr(control, "cubeon_keyboard_button", None)
            if target is not None:
                target.disabled = control.disabled
                thread_safe_ui.refresh(target)
            thread_safe_ui.refresh(control)

    def _finish_backup_action(message):
        try:
            _refresh_backup_status()
        except Exception:
            logging.getLogger(__name__).warning("could not refresh backup list", exc_info=True)
        with thread_safe_ui.TREE_LOCK:
            backup_busy["value"] = False
            backup_now_btn.content.value = "Back up now"
            restore_btn.content.controls[1].value = "Restore from a backup zip..."
            _sync_backup_busy()
            if message.startswith(("Backup failed", "Restore failed", "Couldn't start")):
                backup_status_text.value = message
                backup_status_text.tooltip = theme.hover_hint(message)
                backup_status_text.color = DANGER
                thread_safe_ui.refresh(backup_status_text)
            set_status(message)

    def run_backup_now(e):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if backup_busy["value"]:
                return
            backup_busy["value"] = True
            include_saves = bool(include_saves_switch.value)
            backup_now_btn.content.value = "Backing up..."
            _sync_backup_busy()

        def worker():
            try:
                result = core.backup_module.create_backup(include_saves=include_saves)
                message = result.message if result.ok else f"Backup failed: {result.message}"
            except Exception as error:
                logging.getLogger(__name__).warning("backup failed", exc_info=True)
                message = f"Backup failed: {error}"
            _finish_backup_action(message)

        try:
            threading.Thread(target=worker, name="cubeon-manual-backup", daemon=True).start()
        except Exception as error:
            _finish_backup_action(f"Couldn't start backup: {error}")

    backup_now_btn = ft.Container(
        content=ft.Text("Back up now", color=BG, weight=ft.FontWeight.W_700, size=14),
        bgcolor=ACCENT, border_radius=RADIUS, padding=ft.padding.Padding.symmetric(vertical=12),
        alignment=ft.Alignment.CENTER, ink=False, on_click=run_backup_now, expand=True,
    )

    def open_backups_folder(e):
        """Opens the backups folder in the OS file browser so the user can
        find/copy zips manually (e.g. onto external storage)."""
        import subprocess
        import sys as _sys
        folder = core.backup_module.BACKUPS_DIR
        try:
            os.makedirs(folder, exist_ok=True)
            if _sys.platform == "win32":
                os.startfile(folder)  # noqa
            elif _sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as ex:
            set_status(f"Couldn't open folder: {ex}")

    open_folder_btn = ft.Container(
        content=ft.Text("Open backups folder", color=TEXT, weight=ft.FontWeight.W_600, size=14),
        bgcolor=SURFACE_HI, border=ft.border.Border.all(1, BORDER), border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(vertical=12),
        alignment=ft.Alignment.CENTER, ink=False, on_click=open_backups_folder, expand=True,
    )

    minecraft_files_pane = ft.Column([
        section_label("Minecraft files"),
        ft.TextButton("Organize Minecraft files…", on_click=lambda e: _show_storage_migration()),
    ], spacing=4, visible=False)

    restore_file_picker = ft.FilePicker()

    def on_restore_picked(e):
        # Old-Flet path: pick_files() ran synchronously and the result
        # arrives here via on_result. See on_pfp_picked() above for why
        # this stays untyped rather than annotated as
        # ft.FilePickerResultEvent (missing on some pinned Flet builds).
        do_restore(e.files)

    restore_file_picker.on_result = on_restore_picked

    # Same version-spanning registration dance used for the pfp/skin
    # FilePickers above - newer Flet self-registers Services, older Flet
    # needs the explicit page.overlay append.
    _restore_registered = False
    _services_list = getattr(page, "_services", None)
    _already_registered = (
        _services_list is not None
        and hasattr(_services_list, "_services")
        and restore_file_picker in _services_list._services
    )
    _register_fn = getattr(page, "register_service", None)
    if _already_registered:
        _restore_registered = True
    elif callable(_register_fn):
        try:
            _register_fn(restore_file_picker)
            _restore_registered = True
        except Exception:
            _restore_registered = False
    if not _restore_registered:
        try:
            if restore_file_picker not in page.overlay:
                page.overlay.append(restore_file_picker)
        except Exception:
            pass

    def do_restore(files):
        if not files:
            return
        picked = files[0]
        path = getattr(picked, "path", None)
        if not path:
            set_status("Couldn't read the selected file's path")
            return

        with thread_safe_ui.TREE_LOCK:
            if backup_busy["value"]:
                return
            backup_busy["value"] = True
            restore_btn.content.controls[1].value = "Restoring backup..."
            _sync_backup_busy()

        def worker():
            try:
                result = core.backup_module.restore_backup(path)
                message = result.message if result.ok else f"Restore failed: {result.message}"
            except Exception as error:
                logging.getLogger(__name__).warning("restore failed", exc_info=True)
                message = f"Restore failed: {error}"
            _finish_backup_action(message)

        try:
            threading.Thread(target=worker, name="cubeon-restore-backup", daemon=True).start()
        except Exception as error:
            _finish_backup_action(f"Couldn't start restore: {error}")

    def pick_restore_file(e):
        ft.context.disable_auto_update()
        if backup_busy["value"]:
            return
        run_file_picker(
            page, restore_file_picker, on_files=do_restore,
            allow_multiple=False, allowed_extensions=["zip"],
        )

    restore_btn = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.RESTORE_ROUNDED, size=15, color=TEXT_FAINT),
                ft.Text("Restore from a backup zip...", color=TEXT_DIM, expand=True,
                        weight=ft.FontWeight.W_600, size=13, max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS, text_align=ft.TextAlign.CENTER),
            ],
            spacing=8, tight=True, alignment=ft.MainAxisAlignment.CENTER,
        ),
        border=ft.border.Border.all(1, BORDER), border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(vertical=8),
        alignment=ft.Alignment.CENTER, ink=False, on_click=pick_restore_file,
    )

    # Small Minekube credit - a quiet icon on the Settings header row, not
    # a button demanding attention. Cubeon's entire server + sharing stack
    # (Paper hosting tunnels, public addresses) runs on Minekube Connect's
    # software and network, and that deserves a visible "this is what we
    # run on" link where server owners configure things. Clicking it opens
    # an in-launcher card (who they are and why Cubeon backs them) instead
    # of teleporting straight to the web; the card carries the website
    # button.
    def _open_minekube_website():
        """Opens Minekube's site, with the same browser-open fallback as
        every other external link in the app: if no browser can be opened,
        show the URL in a snackbar instead of failing silently."""
        import webbrowser
        try:
            if webbrowser.open("https://connect.minekube.com/"):
                return
        except Exception:
            logging.getLogger(__name__).warning("background worker error", exc_info=True)
        _show_snack("Minekube's site: https://connect.minekube.com/",
                    duration=8000)

    def _open_minekube_info(e=None):
        """The credit card: who Minekube is, why Cubeon backs them, and the
        one button that actually leaves the app."""

        def _web(_e=None):
            _close_dialog(dlg)
            _open_minekube_website()

        dlg = ft.AlertDialog(
            modal=True, bgcolor=SURFACE,
            title=ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(ft.Icons.DNS_ROUNDED, color=ACCENT,
                                        size=24),
                        width=40, height=40, bgcolor=ACCENT_TINT,
                        border_radius=RADIUS, alignment=ft.Alignment.CENTER,
                    ),
                    ft.Column(
                        [
                            ft.Text("Minekube Connect", size=18, color=TEXT,
                                    font_family=FONT_DISPLAY),
                            ft.Text("Why Cubeon backs them", size=11,
                                    color=TEXT_DIM),
                        ],
                        spacing=4, tight=True,
                    ),
                ],
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "Minekube is open source, and their service "
                            "gives everyone - not just Cubeon - a free "
                            "public address for a server hosted on your "
                            "own machine. No port-forwarding trickery, "
                            "for anyone.",
                            size=13, color=TEXT_DIM,
                        ),
                        ft.Container(height=4),
                        ft.Text(
                            "Our server sharing runs on their network, and "
                            "that's why Cubeon backs them. If hosting with "
                            "us has helped you, a quick look at their site "
                            "keeps that going.",
                            size=13, color=TEXT_DIM,
                        ),
                    ],
                    tight=True, spacing=8,
                ),
                width=400,
            ),
            actions=[
                ft.TextButton(i18n.t("Close"),
                              on_click=lambda e: _close_dialog(dlg),
                              style=ft.ButtonStyle(color=TEXT_DIM)),
                ft.FilledButton(
                    "Open their website",
                    icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                    on_click=_web,
                    style=ft.ButtonStyle(
                        color=ON_ACCENT, bgcolor=ACCENT,
                        shape=ft.RoundedRectangleBorder(radius=RADIUS)),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        _open_dialog(dlg)

    # --- Cubeon Web (user ask, 2026-10-16: a Settings link to the site) -----
    # The public site is the static site in web/, deployed on Vercel. It lives
    # in the Settings rail next to the Minekube credit - the two outbound links
    # in one place. CUBEON_WEB_URL can be overridden for a fork or a staging
    # deploy without touching this file.
    CUBEON_WEB_URL = (os.environ.get("CUBEON_WEB_URL")
                      or "https://www.ylet.online/")

    def _open_cubeon_web(e=None):
        """Opens the site, with the same browser-open fallback as every other
        external link in the app: if no browser can be opened, show the URL in
        a snackbar instead of failing silently."""
        import webbrowser
        try:
            if webbrowser.open(CUBEON_WEB_URL):
                return
        except Exception:
            logging.getLogger(__name__).warning("background worker error", exc_info=True)
        _show_snack(f"Cubeon Web: {CUBEON_WEB_URL}", duration=8000)

    cubeon_web_link = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.PUBLIC_ROUNDED, size=16, color=TEXT_DIM),
                ft.Text("Cubeon Web", size=13, color=TEXT_DIM,
                        weight=ft.FontWeight.W_500),
            ],
            spacing=12, tight=True,
        ),
        padding=ft.padding.Padding.symmetric(horizontal=12, vertical=8),
        border_radius=RADIUS,
        ink=False,
        tooltip=theme.hover_hint(CUBEON_WEB_URL),
        on_click=_open_cubeon_web,
        # Matches the rail rows: the hover wash fades rather than snapping.
        animate=ft.Animation(150, ft.AnimationCurve.EASE_OUT_CUBIC),
    )

    minekube_badge = ft.IconButton(
        ft.Icons.DNS_ROUNDED,
        icon_size=16, icon_color=TEXT_DIM,
        tooltip=theme.hover_hint("We back Minekube - open source, free addresses"),
        on_click=_open_minekube_info,
    )

    # -----------------------------------------------------------------
    # RESTART TO APPLY
    #
    # The seasonal palette this relaunch path was built for is gone; the
    # machinery stays because language and title-bar changes still need it.
    # -----------------------------------------------------------------
    # Full-window "Restarting…" cover, shown the instant the Restart button is
    # clicked and held until the native window goes away. Same proven pattern
    # as the account scrim (left/top/right/bottom=0 in page.overlay, opacity
    # animated): without it the window blinks out on `window.close()` and the
    # user sees no acknowledgement at all between the old and the new process.
    _restart_heading = ft.Text("Restarting Cubeon…", size=14, color=TEXT,
                               font_family=FONT_BODY)
    _restart_detail = ft.Text(i18n.t("Applying your settings."), size=11.5, color=TEXT_DIM)
    restart_overlay = ft.Container(
        bgcolor=ft.Colors.with_opacity(0.72, "#000000"),
        left=0, top=0, right=0, bottom=0,
        opacity=0,
        visible=False,
        ink=False,
        alignment=ft.Alignment.CENTER,
        animate_opacity=ft.Animation(170, ft.AnimationCurve.EASE_OUT),
        content=ft.Column(
            [
                ft.ProgressRing(width=26, height=26, stroke_width=3,
                                color=ACCENT),
                ft.Container(height=4),
                _restart_heading,
                _restart_detail,
            ],
            spacing=8, tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
    )
    page.overlay.append(restart_overlay)

    # Tracks whether a native close is currently in flight, so a re-click can
    # retry after a failure but two rapid clicks cannot double-fire.
    _restart_state = {"closing": False}

    def _restore_restart_ui():
        """Undo the 'Restarting…' cover WITHOUT touching the relaunch request.

        The request is the user's intent, not the UI's: it stays armed so the
        __main__ loop (or the window-gone watchdog) still re-execs. Only the
        cosmetics are undone.
        """
        _restart_state["closing"] = False
        restart_btn.disabled = False
        restart_note.value = "Close and reopen Cubeon to apply."
        restart_overlay.opacity = 0
        restart_overlay.visible = False
        for _c in (restart_btn, restart_note,
                   restart_overlay):
            thread_safe_ui.refresh(_c)

    def _on_restart_click(e=None):
        """Ask the __main__ loop to relaunch Cubeon after this session ends.

        The re-exec happens THERE, never here: execv from inside main() would
        replace the interpreter while the flet client is still running, and
        `_kill_flet_client()` (which only runs in __main__) would never get to
        clean it up - leaving a ghost window. So this sets the request, shows
        the "Restarting…" cover, and asks the window to close, nothing more.
        """
        if _update_exit.is_set() or state.get("launcher_update_closing"):
            return
        try:
            core.save_config(cfg)
        except Exception:
            pass  # an unwritable config must not block the relaunch
        if _relaunch["request"] is None:
            # No request event (an unusual entry point): fall back to advice
            # rather than pretending to act.
            _show_snack("Close Cubeon and open it again to apply your "
                        "settings.", duration=6000)
            return
        # Idempotent: arming is the click's real effect. A click after a close
        # that raised must be able to try again, so this is NOT guarded by
        # is_set() - only a close already in flight short-circuits below.
        _relaunch["request"].set()
        if _restart_state["closing"]:
            return  # a close is already underway: don't double-schedule it
        _restart_state["closing"] = True
        restart_btn.disabled = True
        restart_note.value = "Restarting…"
        restart_overlay.visible = True
        restart_overlay.opacity = 1
        for _c in (restart_btn, restart_note,
                   restart_overlay):
            thread_safe_ui.refresh(_c)

        async def _restart_close_after_beat():
            # Let the cover fade in BEFORE the native close, so the transition
            # reads as an intentional restart instead of the UI blinking out.
            # The request stays armed for the __main__ loop either way; this
            # only paces the native close.
            #
            # Two attempts: a raise here does NOT mean the close failed - the
            # desktop client can tear the session down while the invoke is
            # still awaiting its reply (on Windows a programmatic close
            # delivers a "close" event, which runs _kill_flet_client
            # MID-AWAIT), and the window is usually already gone. The old code
            # cleared _relaunch["request"] on a raise, which turned a
            # successful close into "closes but never reopens". Retrying
            # covers the other case - the window really did stay up - without
            # ever discarding the user's restart request.
            for _attempt in range(2):
                try:
                    await asyncio.sleep(0.4 if _attempt == 0 else 0.6)
                    if await _window_closer.close():
                        _restart_state["closing"] = False
                        return
                except Exception:
                    continue
            _restore_restart_ui()

        try:
            page.run_task(_restart_close_after_beat)
        except Exception:
            # No event loop to schedule on: fall back to the immediate close.
            _restart_state["closing"] = False
            if not _window_closer.request():
                _restore_restart_ui()

    restart_btn = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.RESTART_ALT_ROUNDED, size=15, color=ON_ACCENT),
                ft.Text(i18n.t("Restart to apply"), color=ON_ACCENT,
                        weight=ft.FontWeight.W_700, size=13),
            ],
            spacing=8, tight=True, alignment=ft.MainAxisAlignment.CENTER,
        ),
        bgcolor=ACCENT, border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(vertical=12, horizontal=16),
        ink=False, on_click=_on_restart_click,
    )
    restart_note = ft.Text(
        "Close and reopen Cubeon to apply.", size=11.5, color=TEXT_FAINT,
    )


    def _fastclient_import_finished(result):
        installed = core.get_installed_versions()
        with thread_safe_ui.TREE_LOCK:
            refresh_version_list(_installed_versions=installed)
            _pick_version(result["version_id"])

    def _fastclient_import_busy():
        if state.get("running_version") or state.get("installing_version") or state.get("launching_version"):
            return "Finish the current game or install before importing."
        return None

    # The Account section of Settings: avatar + name + badges, the username
    # field, and the picture actions. It used to be a strip ABOVE the settings
    # rail; as a section it stops eating the popup's height.
    account_pane = ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        profile_avatar_with_parrot,
                        ft.Column(
                            [profile_dialog_username, account_badges],
                            spacing=4, tight=True, expand=True,
                        ),
                    ],
                    spacing=16,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.ResponsiveRow([ft.Container(
                    profile_username_field, height=72, col={"xs": 12, "wide": 8}),
                ], breakpoints={"xs": 0, "wide": 540}, spacing=0),
                ft.Row([
                    theme.keyboard_target(profile_pfp_upload_btn, "Upload profile picture"),
                    theme.keyboard_target(profile_pfp_remove_btn, "Remove profile picture"),
                ], spacing=8, run_spacing=8, wrap=True, data="account-picture-actions"),
                profile_pfp_status,
            ],
            spacing=12, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        padding=ft.Padding.only(bottom=8),
    )

    def _apply_launcher_layout(positions):
        with thread_safe_ui.TREE_LOCK:
            finished = tab_reveal.finish()
            launcher_layout.place(positions)
            cubeon_toast.place_history(page, launcher_layout.bar_edge, rtl=bool(getattr(page, "rtl", False)))
            chrome_backdrop.place_content(launcher_layout.content.left, launcher_layout.content.top)
            size = launcher_layout.content_size()
            _tab_layer(active_tab['value']).viewport.open(size)
            if finished:
                _select_server_pane(active_tab['value'])
            thread_safe_ui.refresh(launcher_layout.control)
            if finished and pending_tab is None:
                entry_queue.request(active_tab['value'])
            _fit_play(launcher_layout)

    def _build_settings_tab():
        from ui.import_section import build_import_section
        from ui.java_runtime import build_java_runtime_pane
        from ui.settings_tab import build_settings_tab

        java_runtime_pane = build_java_runtime_pane(
            page, cfg=cfg, launcher_state=state,
            get_version=lambda: version_dropdown.value,
            get_java_path=lambda: java_path_field.value,
            on_ready=_java_runtime_ready, on_busy_change=lambda: _sync_play_button(),
        )
        import_pane = build_import_section(
            page, cfg, section_label=section_label,
            on_instance_imported=_fastclient_import_finished,
            instance_import_busy=_fastclient_import_busy,
            **THEME,
        )
        content = build_settings_tab(
            page, cfg,
            assets_dir=resolve_assets_dir(), artwork_version=state.get('selected_mc_version'),
            on_layout_change=_apply_launcher_layout,
            on_replay_onboarding=lambda: _show_onboarding(replay=True),
            account_pane=account_pane,
            on_account_selected=_request_account_badges,
            section_label=section_label, pixel_divider=pixel_divider,
            set_status=set_status,
            save_width_height_java=save_settings,
            browse_online_row=browse_online_row, legacy_btn=legacy_btn,
            legacy_note=legacy_note, client_mod_cb=client_mod_cb, csl_cb=csl_cb,
            tidy_btn=tidy_btn,
            custom_chrome_cb=custom_chrome_cb,
            ram_slider=ram_slider, ram_range_row=ram_range_row,
            ram_label=ram_label, ram_warning=ram_warning, ram_instance_note=ram_instance_note,
            width_field=width_field, height_field=height_field,
            java_path_field=java_path_field, custom_jvm_field=custom_jvm_field,
            detected_java=None, detected_java_label=detected_java_label,
            java_runtime_pane=java_runtime_pane,
            import_pane=import_pane,
            on_open_screenshots=lambda: switch_tab("screenshots"),
            backup_enabled_switch=backup_enabled_switch,
            frequency_dropdown=frequency_dropdown,
            include_saves_switch=include_saves_switch,
            keep_last_field=keep_last_field,
            backup_status_text=backup_status_text,
            backup_now_btn=backup_now_btn, open_folder_btn=open_folder_btn,
            minecraft_files_pane=minecraft_files_pane,
            restore_btn=restore_btn, minekube_badge=minekube_badge,
            cubeon_web_link=cubeon_web_link,
            restart_btn=restart_btn,
            on_tray_change=(lambda enabled: _tray is not None and _tray.set_enabled(enabled))
            if tray_supported() else None,
            **THEME,
        )
        with thread_safe_ui.TREE_LOCK:
            settings_tab.content = content
            _tab_cbs["settings"] = {
                "select_section": content.select_section,
                "get_section": content.get_selected_section,
            }

    _TAB_BUILDERS = {
        "mods": _build_mods_tab,
        "modpacks": _build_modpacks_tab,
        "profile": _build_profile_tab,
        "server": _build_server_tab,       # one build fills all three screens
        "stats": _build_stats_tab,
        "chat": _build_chat_tab,
        "settings": _build_settings_tab,
        "screenshots": _build_screenshots_tab,
    }

    # -----------------------------------------------------------------
    # TAB SWITCHING LOGIC
    # -----------------------------------------------------------------

    # Keep each transition viewport mounted so its native clip can animate
    # as soon as its content is attached.
    tabs = {
        "play": play_tab,
        "mods": mods_tab,
        "profile": profile_tab,
        "server_overview": server_overview_tab,
        "server_console": server_console_tab,
        "server_plugins": server_plugins_tab,
        "server_settings": server_settings_tab,
        "settings": settings_tab,
        "screenshots": screenshots_tab,
        "stats": stats_tab_host,
        "chat": chat_tab_host,
    }
    _tab_views = {}
    tab_layers = {key: TabLayer(fill=BG, reveal=True) for key in tabs if key not in SERVER_GROUP_KEYS}
    server_layer = tab_layers[SERVER_TOP_KEY] = TabLayer(fill=BG, reveal=True)
    server_panes = ft.Stack(fit=ft.StackFit.EXPAND)
    server_header = TabLayer(subnav_bar, fill=ft.Colors.with_opacity(0.45, BG),
                             slide=False, left=0, top=0, right=0,
                             height=SERVER_SUBNAV_HEIGHT)
    tab_reveal = TabReveal(page, lambda: _on_tab_reveal_finished())
    tab_switcher = ft.Stack([*(layer.control for layer in tab_layers.values()), tab_reveal.input_cover],
                            expand=True, fit=ft.StackFit.EXPAND)
    tab_switcher._shell_only = True

    def _tab_layer(key):
        return server_layer if key in SERVER_GROUP_KEYS else tab_layers[key]

    def _select_server_pane(key):
        for server_key in SERVER_GROUP_KEYS:
            if server_key in _tab_views:
                _tab_views[server_key].visible = server_key == key
        server_header.select(key in SERVER_GROUP_KEYS, animate=False)

    def _set_running_sessions(sessions):
        state["running_sessions"] = sessions
        state["running_version"] = next(reversed(sessions), None)
        if not sessions and (stop := _running_liveness["stop"]) is not None:
            stop.set()
            _running_liveness["stop"] = None

    def _follow_running_selection(previous):
        selected = version_dropdown.value
        fallback = state["running_version"]
        if (fallback and selected in previous and selected not in state["running_sessions"]
                and fallback in state["installed"]
                and not (state.get("installing_version") or state.get("launching_version"))):
            try:
                _pick_version(fallback)
            except Exception:
                logging.getLogger(__name__).warning("Couldn't select the running instance", exc_info=True)

    def _reconcile_running_button():
        from cubeon import watchdog
        with thread_safe_ui.TREE_LOCK:
            with _launch_state_lock:
                try:
                    sessions = {rec["version"]: rec for rec in watchdog.live_sessions()
                                if rec.get("version")}
                except Exception:
                    return False
                previous = state["running_sessions"]
                if {vid: rec["session_id"] for vid, rec in previous.items()} == {
                        vid: rec["session_id"] for vid, rec in sessions.items()}:
                    return False
                _set_running_sessions(sessions)
            _follow_running_selection(previous)
            if not (state.get("installing_version") or state.get("launching_version")):
                _show_running_indicator()
                thread_safe_ui.refresh(progress_card)
            _sync_play_button()
            picker.refresh_rows()
            _watch_game_liveness()
            return True

    def _watch_game_liveness():
        """Also monitor games restored after a launcher restart."""
        if not state["running_sessions"] or _running_liveness["stop"] is not None:
            return
        stop = _running_liveness["stop"] = threading.Event()

        def watch():
            while not stop.wait(5):
                if _reconcile_running_button():
                    _sync_game_presence()
        try:
            threading.Thread(target=watch, name="running-liveness", daemon=True).start()
        except Exception:
            _running_liveness["stop"] = None
            logging.getLogger(__name__).warning("game liveness watcher unavailable", exc_info=True)

    def _tab_ready(key):
        if key in SERVER_GROUP_KEYS:
            return server_views_ready
        return key not in _TAB_BUILDERS or key in _tab_cbs

    def _server_views_ready():
        nonlocal server_views_ready
        server_views_ready = True
        if pending_tab in SERVER_GROUP_KEYS:
            page.run_task(_finish_preparing_tab, pending_tab)

    async def _finish_preparing_tab(key, generation=None):
        nonlocal pending_tab
        with thread_safe_ui.TREE_LOCK:
            if pending_tab != key or (generation is not None and not entry_queue.is_current(generation)):
                return
            if _tab_ready(key):
                switch_tab(key, animate=pending_tab_animate)
                if pending_tab == key:
                    pending_tab = None
            else:
                pending_tab = None
                _show_snack(i18n.t("Couldn't open this tab. Try again."))

    def _warm_hovered_tab(key, generation):
        def still_hovered():
            return (entry_queue.is_current(generation) and hovered_tab == key
                    and pending_tab is None and tab_reveal.incoming is None
                    and key not in _tab_views)

        with thread_safe_ui.TREE_LOCK:
            if not still_hovered():
                return
        _ensure_tab(key)
        with thread_safe_ui.TREE_LOCK:
            # If clicked mid-build the real request takes over the same pane.
            if still_hovered() and _tab_ready(key):
                _mount_tab(key)
                layer = _tab_layer(key)
                layer.select(False, animate=False)
                thread_safe_ui.refresh(layer.body)

    def _prepare_tab_entry(key, generation):
        canonical = 'server' if key in SERVER_GROUP_KEYS else key
        with thread_safe_ui.TREE_LOCK:
            if not entry_queue.is_current(generation):
                return
            opening = pending_tab == key
            if not opening and (active_tab['value'] != key or tab_reveal.incoming is not None):
                return

        if opening:
            _ensure_tab(canonical)
            with thread_safe_ui.TREE_LOCK:
                if not entry_queue.is_current(generation) or pending_tab != key:
                    return
                if canonical == 'server' and canonical in _tab_cbs and not server_views_ready:
                    refresh_server_tab(background=True)
                else:
                    page.run_task(_finish_preparing_tab, key, generation)
            return

        try:
            # If switching to Mods, refresh the list and load recommendations
            # if not yet loaded
            if key == "mods":
                state["mods_recommendations_loaded"] = True
                load_recommended_mods()
            elif key == "modpacks":
                refresh_installed_packs(background=True)
                if not state.get("modpacks_loaded"):
                    state["modpacks_loaded"] = True
                    load_popular_modpacks()
            elif key == "profile":
                refresh_profile_tab()
            elif key in SERVER_GROUP_KEYS:
                refresh_server_tab(background=True)
            elif key == "stats":
                _cb("stats", "refresh")(background=True)
            elif key == "chat":
                _cb("chat", "refresh")()
            elif key == "screenshots":
                _cb("screenshots", "refresh")()
            elif key == "play":
                refresh_server_status_panel()
                _reconcile_running_button()
                # Also re-derive the big button on every entry: a pack install
                # elsewhere (Modpacks tab) can have claimed or released this
                # instance while the Play tab was hidden, and the button must
                # never be the stale one.
                with thread_safe_ui.TREE_LOCK:
                    _sync_play_button()
        except Exception:
            # A refresh failure must never take navigation down (the old code
            # could leave the pane swap half-applied). The empty/previous
            # content is still better than a dead sidebar.
            traceback.print_exc()

    requested_modpacks = False
    requested_settings_section = None
    TAB_SIDE_PADDING = SPACE_XXL

    entry_queue = TabEntryQueue(page, _prepare_tab_entry)

    def _sync_wardrobe_motion():
        wardrobe = getattr(skin_section_container.content, "wardrobe", None)
        if wardrobe is not None:
            wardrobe.layout.set_preview_active(
                active_tab['value'] == 'profile' and tab_reveal.incoming is None
                and state.get('window_focused', True))

    def _on_tab_reveal_finished():
        _select_server_pane(active_tab['value'])
        thread_safe_ui.refresh(tab_switcher)
        _sync_wardrobe_motion()
        if pending_tab is None:
            entry_queue.request(active_tab['value'])

    def _mount_tab(key):
        top = SPACE_XL + SERVER_SUBNAV_HEIGHT if key in SERVER_GROUP_KEYS else SPACE_XL
        pad = ft.Padding(TAB_SIDE_PADDING, top, TAB_SIDE_PADDING, SPACE_XL)
        # Keep feature artwork full-bleed, behind the content padding.
        if key == "mods":
            pane_child = tabs[key]
            pane_pad = 0
        elif key in ({"chat", "profile", "stats", "screenshots"} | SERVER_GROUP_KEYS):
            pane_child = _content_backdrop(ft.Container(tabs[key], padding=pad, expand=True))
            pane_pad = 0
        else:
            pane_child = tabs[key]
            pane_pad = pad
        view = TabPane(pane_child, expand=True, padding=pane_pad)
        _tab_views[key] = view
        if key not in SERVER_GROUP_KEYS:
            tab_layers[key].mount(view)
            if key == "profile":
                skin_section_container._pending_mount = False
        return view

    def switch_tab(key, *, settings_section=None, animate=True):
        """Select a tab, preparing lazy content before an optional rail reveal."""
        nonlocal pending_tab, pending_tab_animate, requested_settings_section, requested_modpacks
        ft.context.disable_auto_update()
        if instance_storage.blocked():
            return
        # Older links and the controller still open the Modpacks selector
        # inside the one content destination; never mount its host twice.
        open_modpacks = key == 'modpacks'
        if open_modpacks:
            key = 'mods'
        if ((key == SERVER_TOP_KEY or key in SERVER_GROUP_KEYS)
                and not rust_engine.hosting_available(version_dropdown.value)):
            _show_snack(i18n.t("Servers unavailable for Rust beta"))
            return
        if key in {"settings", "profile"} and picker.is_open():
            picker.close()
        # The Servers icon opens the overview within the shared chip row.
        if key == SERVER_TOP_KEY:
            key = "server_overview"
        if key not in tabs:
            return
        with thread_safe_ui.TREE_LOCK:
            if pending_tab != key:
                requested_settings_section = None
                requested_modpacks = False
            if key == "settings" and settings_section is not None:
                requested_settings_section = settings_section
            requested_modpacks = requested_modpacks or open_modpacks
            if entry_queue.deferred and not _tab_ready(key):
                pending_tab_animate = animate
                if pending_tab != key:
                    pending_tab = key
                    entry_queue.request(key)
                return
            pending_tab = None
            canonical = "server" if key in SERVER_GROUP_KEYS else key
            if canonical in _TAB_BUILDERS and canonical not in _tab_cbs:
                if not _ensure_tab(canonical):
                    _show_snack(i18n.t("Couldn't open this tab. Try again."))
                    return
            size = launcher_layout.content_size()
            if key == "settings":
                settings_tab.content.fit_width(size[0] - 2 * TAB_SIDE_PADDING)
                if requested_settings_section is not None:
                    _tab_cbs["settings"]["select_section"](requested_settings_section)
                elif (active_tab["value"] != key
                      and _tab_cbs["settings"]["get_section"]() == "account"):
                    _request_account_badges()
            if key == 'mods' and requested_modpacks:
                mods_tab.content.select_content_type('modpack')
            requested_settings_section = None
            requested_modpacks = False
            previous_tab = active_tab["value"]
            if key == previous_tab:
                return
            interrupted = tab_reveal.finish()
            if key == "screenshots":
                screenshots_return_tab["value"] = previous_tab
            active_tab["value"] = key
            state["active_tab"] = key   # see the note where active_tab is made
            for k, btn in nav_buttons.items():
                is_active = k == key or (k == SERVER_TOP_KEY and key in SERVER_GROUP_KEYS)
                if btn.data != is_active:
                    _style_nav_button(btn, is_active)
            nav_slider.select(SERVER_TOP_KEY if key in SERVER_GROUP_KEYS else key, animate=animate)
            if key not in _tab_views:
                view = _mount_tab(key)
                if key in SERVER_GROUP_KEYS:
                    if server_layer.pane is None:
                        server_layer.mount(ft.Stack([server_panes, server_header.control], fit=ft.StackFit.EXPAND))
                    server_panes.controls.append(view)
            origin = nav_slider.reveal_origin(size) or (size[0] / 2, size[1] / 2)
            outgoing, incoming = _tab_layer(previous_tab), _tab_layer(key)
            reveal = (animate and thread_safe_ui.has_ui_loop(page) and motion.transforms()
                      and key != "server_plugins"
                      and not interrupted and incoming is not outgoing)
            for layer in tab_layers.values():
                layer.select(layer is incoming or (reveal and layer is outgoing), animate=False)
            _select_server_pane(previous_tab if reveal and previous_tab in SERVER_GROUP_KEYS else key)
            if reveal:
                incoming_above = (tab_switcher.controls.index(incoming.control)
                                  > tab_switcher.controls.index(outgoing.control))
                tab_reveal.start(outgoing, incoming, origin, size, incoming_above=incoming_above)
            elif incoming is not outgoing:
                outgoing.viewport.park()
                incoming.viewport.open(size)
            # One scoped shell patch starts the reveal with the prepared pane.
            # Entry refreshes wait for the landing frame.
            page.update(launcher_layout.control)
            _sync_wardrobe_motion()
            if entry_queue.deferred and not reveal:
                entry_queue.request(key)
        if not entry_queue.deferred:
            entry_queue.request(key)

    # Initialize content area with the Play tab
    _tab_views["play"] = TabPane(play_tab, padding=0, expand=True)
    tab_layers["play"].mount(_tab_views["play"])
    tab_layers["play"].select(True, animate=False)

    # -----------------------------------------------------------------
    # FINAL LAYOUT - assemble the whole page
    # -----------------------------------------------------------------

    # Keep the tab viewport anchored to the shell's edges on every screen.
    content_surface = ft.Container(
        content=tab_switcher,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        expand=True,
    )

    # Swap the loading splash for the real UI. The window is already mapped
    # (showing the splash), so this swap IS the transition the user sees -
    # no hidden build, no flash of an empty frame.
    #
    # With the custom frame (Windows and Linux) two things change here:
    #   1. the slim top strip IS the title bar - WindowDragArea gives it the
    #      native behaviours (drag to move, double-click to maximize/restore,
    #      and, because a drag is a WM_NCLBUTTONDOWN/HTCAPTION under the hood,
    #      Snap Layouts, drag-to-restore and Win+arrow). Its pan recognizer does
    #      not consume taps, so the chrome buttons still take their clicks;
    #   2. the same row is wrapped in a Stack with the eight resize hot-zones,
    #      which are positioned against the WINDOW's own edges and so must sit at
    #      the outermost layer.
    _top_region = top_bar
    if _custom_chrome:
        try:
            _top_region = ft.WindowDragArea(content=top_bar, maximizable=True)
        except Exception:
            _top_region = top_bar  # a frame that can't be dragged beats none
    launcher_layout = LauncherLayout(
        _top_region, sidebar, content_surface, bar_art=top_bar_art, rail_art=sidebar_art,
        orient_bar=orient_top_bar, orient_rail=orient_sidebar, slider=nav_slider,
        positions=get_launcher_layout(cfg), viewport=(_gw, _gh),
    )
    _initial_content_size = launcher_layout.content_size()
    tab_layers["play"].viewport.open(_initial_content_size)
    _fit_play(launcher_layout, repaint=False)
    cubeon_toast.place_history(page, launcher_layout.bar_edge, rtl=bool(getattr(page, "rtl", False)))
    _root_content = launcher_layout.control
    if _custom_chrome:
        try:
            _resize_edges = build_resize_edges(_on_resize_edge)
            # A window that came up maximized has no resizable border to grab.
            set_resize_edges_visible(_resize_edges,
                                     not _is_chrome_maximized())
            _root_content = ft.Stack([_root_content, *_resize_edges],
                                     fit=ft.StackFit.EXPAND, expand=True)
        except Exception:
            # Resizing is a nicety; the frame itself must survive without it.
            _resize_edges = []
    _app_root = ft.Container(
        content=_root_content,
        expand=True,
        bgcolor=BG,
    )
    _startup_fade_ms = 220
    _startup_cover = ft.Container(
        _startup_logo(), left=0, right=0, top=0, bottom=0,
        bgcolor=BG, alignment=ft.Alignment.CENTER, ignore_interactions=True,
        opacity=1, animate_opacity=ft.Animation(_startup_fade_ms, ft.AnimationCurve.EASE_OUT),
        data="startup-cover",
    )
    # Preserve the same title over the first ready frame so it fades directly
    # to the launcher without a blank window in between.
    page.overlay.insert(0, _startup_cover)
    page.controls.clear()
    page.controls.append(_app_root)
    page.update()

    # Finally, populate the version dropdown for the first time (offline mode)
    refresh_version_list(_installed_versions=_initial_versions)
    _startup_mark("UI built and control tree mounted")


    # Marks the initial synchronous mount as done. Must come after
    # refresh_version_list() (which is itself synchronous and may start
    # background threads like the loader-support check), not before -
    # otherwise a background update could still land while this very
    # function is mid-mount. See cubeon/thread_safe_ui.py for the startup
    # IndexError this fixes (a background page.update() racing Flet's diff
    # of the still-mounting control tree).
    thread_safe_ui.mark_mounted(page)

    def _remove_startup_cover():
        with thread_safe_ui.TREE_LOCK:
            if _startup_cover in page.overlay:
                page.overlay.remove(_startup_cover)
                thread_safe_ui.refresh(getattr(page, "_overlay", page))

    async def _finish_startup_cover():
        await asyncio.sleep(_startup_fade_ms / 1000)
        _remove_startup_cover()

    # --- Swap the splash for the finished window --------------------------
    # The window PROCESS was started hidden (view=FLET_APP_HIDDEN at ft.run)
    # and the splash revealed right after the first window settings. By now
    # the full control tree is mounted and the theme is applied, so applying
    # the saved geometry and making the finished UI visible is one clean
    # shot: no default-size flash, no hide-then-reshow.
    async def _reveal_window():
        if not _geometry_ready:
            _apply_real_geometry()
        # The Windows splash already initialized this native window. Retry
        # readiness here only if that handshake failed or timed out.
        if sys.platform != "win32" or not _splash_window_ready:
            try:
                from cubeon.desktop_runtime import wait_window_ready
                await wait_window_ready(page.window)
            except Exception:
                pass  # fall through to the existing reveal paths
        _show_window()
        if sys.platform == "darwin":
            await _reveal_to_front()
        else:
            _nudge_window_to_front()
        _backstop_window_visible()
        # One scoped opacity patch reveals the ready launcher.
        try:
            _startup_cover.opacity = 0
            thread_safe_ui.refresh(_startup_cover)
            if thread_safe_ui.has_ui_loop(page):
                page.run_task(_finish_startup_cover)
            else:
                _remove_startup_cover()
        except Exception:
            _remove_startup_cover()
        # Position settled before revealing the splash; do not
        # resize or recenter the now-visible finished launcher.
        # First successful paint: clear any GPU-crash flag so the NEXT run
        # trusts hardware GL again (see the exit watcher under __main__).
        # _CUBEON_HOME lives in the __main__ block, not in main()'s scope -
        # importing it here is what keeps the ui_painted_ok marker actually
        # being written (a NameError here used to silently kill the marker,
        # making every session look like a pre-paint crash to the watcher).
        try:
            from cubeon.paths import CUBEON_HOME as _CUBEON_HOME
            _ui = os.path.join(_CUBEON_HOME, "ui_painted_ok")
            open(_ui, "w").close()
            # The software-GL fallback has DONE its job the moment the UI
            # paints on it: clear it now rather than waiting for a clean
            # close. Otherwise the marker lingers armed the whole session
            # (and across kills/crashes) and - far worse - the game used to
            # inherit the launcher's LIBGL_ALWAYS_SOFTWARE and run at ~4 FPS
            # on llvmpipe. The env vars are also stripped from the game's
            # environment in cubeon/launch.py as belt-and-braces.
            # NOTE the name: this function ALSO reads the saved window
            # position `_gl` (geometry left) from main()'s closure above -
            # naming the marker `_gl` too made Python treat `_gl` as local for
            # the WHOLE coroutine, so the saved-position re-assert raised
            # UnboundLocalError on every launch with saved geometry, aborting
            # the coroutine BEFORE the window was ever shown (the relaunched
            # window never appeared). Keep these names distinct.
            _gl_marker = os.path.join(_CUBEON_HOME, "use_software_gl")
            if os.path.exists(_gl_marker):
                try:
                    os.remove(_gl_marker)
                except OSError:
                    pass
        except (OSError, ImportError):
            pass
        try:
            page.window.update()
        except Exception:
            page.update()
        _startup_mark("finished UI revealed")
        from cubeon.auto_update import acknowledge_startup
        acknowledge_startup()

    # The overlay handle lives outside the `if` so the post-reveal fade below
    # can stay a plain `if _onboard_overlay is not None`.
    _onboard_overlay = None

    # -----------------------------------------------------------------
    # FIRST-RUN ONBOARDING
    # A brand-new config (no "onboarded" flag) gets a full-screen, four-step
    # welcome: what Cubeon is, the in-game name, the features worth knowing
    # about. The old
    # one-field dialog explained none of that - a first run ended up feeling
    # like "a pop-up with a username box" (user ask, 2026-10-23).
    #
    # The screen is an overlay, not a Dialog: it has to own the whole window,
    # fade in smoothly, and let its own steps animate. It is appended LAST to
    # page.overlay, so it sits above every other overlay until the user
    # finishes. Nothing is written until _finish_onboarding; the
    # switch is the one exception (it is a real preference and saves as it is
    # flipped, exactly like its Settings twin).
    #
    # -----------------------------------------------------------------
    def _show_onboarding(*, replay=False):
        nonlocal _onboard_overlay
        if replay:
            _close_account_panel()
            if _onboard_overlay is not None and _onboard_overlay in page.overlay:
                page.overlay.remove(_onboard_overlay)

        def _finish_onboarding(name):
            ok, err = core.validate_username(name)
            if not ok:
                return False, err
            profile_username_field.value = name
            # Publish the new name NOW, synchronously. The old call here
            # (on_profile_username_change) was removed by the account-panel
            # debounce rework and this call site was missed - every first
            # run crashed both "Start playing" and Enter in the welcome
            # dialog with NameError. Point the shared publisher at this
            # field and publish directly: the debounced path would fire
            # 1.2s later, after this handler has already saved cfg and
            # retired the overlay.
            _name_state["field"] = profile_username_field
            _cancel_pending_name()
            _publish_username()
            cfg["onboarded"] = True
            try:
                core.save_config(cfg)
            except Exception as ex:
                return False, f"Couldn't save your settings: {ex}"
            return True, ""

        try:
            from ui.onboarding import build_onboarding

            _onboard_overlay = build_onboarding(
                page,
                initial_name=cfg.get("username") or "",
                friends_on=friends_enabled(),
                backdrop=_backdrop_layer.src,
                validate_name=core.validate_username,
                on_finish=_finish_onboarding,
            )
            page.overlay.append(_onboard_overlay)
            if replay:
                _onboard_overlay.opacity = 1
                _onboard_overlay.scale = ft.Scale(scale_x=1, scale_y=1)
            # Mount it transparent; the fade-in is fired right after the
            # window's own reveal (see below), so the two fades don't overlap
            # into one flash.
            page.update()
        except Exception:
            traceback.print_exc()  # a missed welcome must not break startup

    if "onboarded" not in cfg:
        _show_onboarding()

    from ui.storage_migration import StorageMigration
    _storage_prompt = None

    def _show_storage_migration():
        nonlocal _storage_prompt
        if _storage_prompt is not None and _storage_prompt.phase in ("migrating", "restart"):
            return
        from ui.install_feedback import any_busy as content_busy
        def lock_ui(locked):
            _app_root.disabled = locked
            thread_safe_ui.refresh(_app_root)
        _storage_prompt = StorageMigration(
            page, busy=lambda: instance_storage.application_busy(state) or content_busy(),
            restart=_on_restart_click,
            exit_launcher=lambda e: _window_closer.request(),
            set_locked=lock_ui,
            instance_labels=cfg.get("version_labels"),
        ).show()



    from cubeon import storage_layout as instance_layout
    _startup_needs_storage_migration = _onboard_overlay is None and (
        instance_storage.needs_migration() or instance_layout.needed(cfg.get("version_labels")))

    # AWAIT the finish reveal (same rationale as the splash above). Awaiting
    # yields to the loop, which flushes the swap patch queued at page.update()
    # just above, applies the real geometry and fades the finished UI in.
    try:
        await _reveal_window()
    except Exception:
        # Belt-and-braces: never leave the app mounted but invisible.
        _apply_real_geometry()
        _show_window()
        _remove_startup_cover()

    # Now that the window is up, bring the first-run tour in. The overlay was
    # mounted transparent a moment ago, so this is one opacity animation over
    # an already-visible launcher - no second window reveal, no flash.
    if _onboard_overlay is not None:
        try:
            _onboard_overlay.opacity = 1
            _onboard_overlay.scale = ft.Scale(scale_x=1, scale_y=1)
            thread_safe_ui.refresh(_onboard_overlay)
        except Exception:
            pass

    if _startup_needs_storage_migration:
        _show_storage_migration()

    # Friends is demand loaded by Chat, Servers, or the game launch worker.
    # This keeps the idle Play surface free of its websocket/crypto/P2P stack.

    # Warm Java resolution after first paint. Play also probes on its worker;
    # successful executable probes are cached by stat fingerprint for 60s.
    def _warm_java_check():
        try:
            detected = core.find_java()
            with thread_safe_ui.TREE_LOCK:
                detected_java_label.value = (f"{i18n.t('Found')}: {detected}"
                                             if detected else i18n.t("Detected automatically"))
                detected_java_label.tooltip = theme.hover_hint(detected)
                thread_safe_ui.refresh(detected_java_label)
        except Exception:
            logging.getLogger(__name__).debug("Java label discovery failed", exc_info=True)
        try:
            selected = version_dropdown.value or state.get("selected_version")
            if not selected:
                return
            core.jre.java_status(selected, cfg.get("java_path"))
        except Exception:
            pass

    try:
        threading.Thread(target=_warm_java_check, daemon=True,
                         name="cubeon-java-warm").start()
    except Exception:
        pass

    # -----------------------------------------------------------------
    # GAMEPAD SUPPORT
    # A plugged-in controller shows a status pill in the sidebar and can
    # drive the launcher's menus. Mapping (Linux gamepad standard layout,
    # works for Xbox/PlayStation/most third-party pads):
    #   A / Start = Play (or Download & Play)   B = back to the Play tab
    #   D-pad left/right = cycle tabs           X = Mods   Y = Modpacks
    #   Select = show this mapping as a toast
    _CONTROLLER_HINT = ("Gamepad:  A/Start = Play · D-pad = switch tabs · "
                        "B = Play tab · X = Mods · Y = Modpacks · Select = help")

    def _controller_show_help():
        _show_snack(_CONTROLLER_HINT, duration=6000)

    def _controller_cycle_tab(direction: int):
        keys = [k for k in nav_buttons.keys() if k in tabs]
        if not keys:
            return
        try:
            i = keys.index(active_tab["value"])
        except ValueError:
            i = 0
        switch_tab(keys[(i + direction) % len(keys)])

    def _on_controller_event(button: str):
        if _tray is not None and _tray.hidden:
            return
        try:
            if button in ("a", "start"):
                if active_tab["value"] != "play":
                    switch_tab("play")
                elif not play_button.disabled:
                    on_play_click()
            elif button == "b":
                switch_tab("play")
            elif button == "x":
                switch_tab("mods")
            elif button == "y":
                switch_tab("modpacks")
            elif button == "left":
                _controller_cycle_tab(-1)
            elif button == "right":
                _controller_cycle_tab(1)
            elif button == "select":
                _controller_show_help()
        except Exception:
            pass  # a stray pad press must never break the launcher

    def _on_controller_connect(name: str):
        _show_snack(f"🎮 {name} connected · {_CONTROLLER_HINT}", duration=7000)

    def _on_controller_disconnect(name: str):
        _show_snack(f"🎮 {name} disconnected", duration=4000)

    try:
        # Process-scoped watcher (see module-level _dispatch_controller):
        # one watcher serves every session; per-session handlers are
        # registered in the runtime slot and refreshed per session.
        _session_runtime["controller_handlers"] = {
            "event": _on_controller_event,
            "connect": _on_controller_connect,
            "disconnect": _on_controller_disconnect,
        }
        _session_runtime.setdefault("controller_watcher", None)
        if _session_runtime["controller_watcher"] is None:
            _session_runtime["controller_watcher"] = ControllerWatcher(
                on_event=lambda btn: _dispatch_controller("event", btn),
                on_connect=lambda name: _dispatch_controller("connect", name),
                on_disconnect=lambda name: _dispatch_controller("disconnect", name),
            )
        _session_runtime["controller_page"] = page
        _session_runtime["controller_watcher"].start()
    except Exception:
        pass  # no /dev/input (or no perms) - pad stays off

    # -----------------------------------------------------------------
    # SCHEDULED BACKUPS
    # The Settings tab already persists a frequency (daily/weekly) and a
    # last-run timestamp, but nothing was actually triggering them. Check
    # once at startup and then on a slow timer, so even a session left open
    # for days still fires on schedule. is_due() returns False unless
    # backups are enabled AND the interval since the last one has elapsed,
    # so this is a cheap no-op in the common manual/disabled case. Runs on a
    # daemon thread; page.update() from here is safe via thread_safe_ui.
    # -----------------------------------------------------------------
    def _backup_scheduler():
        while True:
            try:
                if not instance_storage.blocked() and not instance_storage.pending_versions() and core.backup_module.is_due():
                    set_status("Running scheduled backup", busy=True)
                    result = core.backup_module.create_backup()
                    set_status(result.message if result.ok else f"Backup failed: {result.message}")
                    _refresh_backup_status()
                    page.update()
            except Exception:
                # A scheduler that dies silently is bad, but one that takes the
                # app down over a backup hiccup is worse - swallow and retry.
                pass
            time.sleep(1800)  # re-check every 30 minutes

    threading.Thread(target=_backup_scheduler, daemon=True).start()

    # -----------------------------------------------------------------
    # PLAYTIME RECONCILE
    # The game outlives the launcher (see launch.py start_new_session), and a
    # GPU-crash re-exec replaces this process wholesale - killing the in-process
    # on_exit watcher that would otherwise credit playtime. Every start (INCLUDING
    # a deliberate relaunch, which sets CUBEON_RELAUNCH) reconciles the persisted
    # session record so the game's time is still counted.
    # -----------------------------------------------------------------
    try:
        core.milestones_reconcile_play_session()
    except Exception:
        pass  # cosmetic; never block startup on it

    # -----------------------------------------------------------------
    # ORPHANED GAME WATCHDOG
    # A detached Minecraft process can outlive the launcher. Restore the
    # running button and watch it again, including after a deliberate restart.
    # -----------------------------------------------------------------
    try:
        _relaunching = bool(os.environ.pop("CUBEON_RELAUNCH", None))
        if _reconcile_running_button() and state["running_version"]:
            threading.Thread(target=_sync_game_presence, daemon=True, name="game-presence").start()
            if not _relaunching:
                recovered = state["running_sessions"][state["running_version"]]
                _show_snack("Minecraft is still running. Use Quit Game to close an instance.",
                            duration=8000, action=lambda _event: _quit_running_game(recovered),
                            action_label="Close latest")
    except Exception:
        logging.getLogger(__name__).debug("game session recovery failed", exc_info=True)

    # Startup updates run after the UI is usable, never on Flet's event loop.
    # OS ownership probes and hashes precede the short, atomic UI idle claim.
    from cubeon.auto_update import AutoUpdater

    def _confirm_update(release, cancel):
        """Offer the verified release without blocking Flet's event loop."""
        decided = threading.Event()
        accepted = {"value": False}
        handoff_text = (
            "Cubeon will close and open the Cubeon Updater to finish installing."
            if sys.platform == "win32" else
            "Cubeon will restart automatically after installing the update."
        )

        def choose(value):
            accepted["value"] = value
            decided.set()

        prompt = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            bgcolor=ft.Colors.with_opacity(0.72, "#000000"),
            content=ft.Container(
                width=440,
                bgcolor=SURFACE_HI,
                border=ft.border.Border.all(1, BORDER),
                border_radius=RADIUS_LG,
                padding=24,
                shadow=ft.BoxShadow(
                    blur_radius=34,
                    color=ft.Colors.with_opacity(0.55, "#000000"),
                    offset=ft.Offset(0, 12),
                ),
                content=ft.Column([
                    ft.Row([
                        ft.Container(
                            content=ft.Icon(ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                                            size=28, color=ACCENT),
                            width=48, height=48, alignment=ft.Alignment.CENTER,
                            bgcolor=ACCENT_TINT, border_radius=RADIUS,
                        ),
                        ft.Column([
                            ft.Text("Cubeon update ready", size=20, color=TEXT,
                                    weight=ft.FontWeight.W_700),
                            ft.Text(f"Version {release.version} · Verified", size=12.5,
                                    color=ACCENT),
                        ], spacing=3, tight=True, expand=True),
                    ], spacing=14),
                    ft.Text(handoff_text, size=13, color=TEXT_DIM),
                    ft.Row([
                        ft.TextButton("Later", height=40, on_click=lambda _e: choose(False),
                                      data="launcher-update-later"),
                        ft.FilledButton(
                            "Update now", height=40, icon=ft.Icons.UPDATE_ROUNDED,
                            on_click=lambda _e: choose(True),
                            data="launcher-update-now",
                            style=ft.ButtonStyle(
                                color=BG, bgcolor=ACCENT,
                                shape=ft.RoundedRectangleBorder(radius=RADIUS)),
                        ),
                    ], alignment=ft.MainAxisAlignment.END, spacing=10),
                ], tight=True, spacing=18, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ),
            on_click=lambda _e: None,
            data="launcher-update-prompt",
        )
        mounted = False
        try:
            with thread_safe_ui.TREE_LOCK:
                if cancel.is_set() or _client_closing.is_set():
                    return False
                page.overlay.append(prompt)
                mounted = True
                thread_safe_ui.refresh(page._overlay)
            while not decided.wait(0.1):
                if cancel.is_set() or _client_closing.is_set():
                    return False
            return accepted["value"]
        finally:
            if mounted:
                with thread_safe_ui.TREE_LOCK:
                    if prompt in page.overlay:
                        page.overlay.remove(prompt)
                        thread_safe_ui.refresh(page._overlay)

    def _resume_after_update():
        instance_storage.release_launcher_update()
        with thread_safe_ui.TREE_LOCK:
            state["launcher_update_closing"] = False
            _app_root.disabled = False
            restart_overlay.visible = False
            restart_overlay.opacity = 0
            _restart_heading.value = "Restarting Cubeon…"
            _restart_detail.value = i18n.t("Applying your settings.")
            thread_safe_ui.refresh(_app_root)
            thread_safe_ui.refresh(restart_overlay)

    def _prepare_update():
        # This includes persisted game ownership and hosted server locks and
        # intentionally runs outside TREE_LOCK (it can query the OS).
        if _client_closing.is_set() or instance_storage.application_busy(state):
            return False
        from ui.install_feedback import any_busy
        from cubeon import versions, modpacks
        with thread_safe_ui.TREE_LOCK, _launch_state_lock:
            relaunch = _relaunch.get("request")
            if (_client_closing.is_set() or _auto_updates.cancel_event.is_set()
                    or (relaunch is not None and relaunch.is_set()) or _app_root.disabled
                    or _deleting_versions or any_busy() or versions.active_installs()
                    or modpacks.active_pack_installs()
                    or any(state.get(key) for key in ("running_version", "installing_version",
                                                      "launching_version", "ending_session", "fixing_mods"))
                    or (_storage_prompt is not None and _storage_prompt.phase in ("migrating", "restart"))):
                return False
            if not instance_storage.claim_launcher_update():
                return False
            state["launcher_update_closing"] = True
            _app_root.disabled = True
            _restart_heading.value = "Preparing Cubeon update…"
            _restart_detail.value = "The download is verified. Preparing a safe installation."
            restart_overlay.visible = True
            restart_overlay.opacity = 1
            thread_safe_ui.refresh(_app_root)
            thread_safe_ui.refresh(page._overlay)
        return True

    def _close_for_update(handoff, release):
        if _auto_updates.cancel_event.is_set():
            return False

        async def close_update():
            if not await _window_closer.close():
                try:
                    handoff.cancel()
                finally:
                    _update_exit.clear()
                    timer = _window_gone.get("timer")
                    if timer is not None:
                        timer.cancel()
                    _window_gone["timer"] = None
                    _window_gone["dismissed_at"] = None
                    _resume_after_update()
                _show_snack("Cubeon could not close for the update. It will try on the next startup.", duration=6000)

        # The helper is ready and holds the target lock. Commit outside the
        # UI lock; a rejected close cancels this token before restoring input.
        _update_exit.set()
        try:
            handoff.commit()
            with thread_safe_ui.TREE_LOCK:
                _restart_heading.value = f"Updating Cubeon to {release.version}…"
                _restart_detail.value = ("Cubeon will reopen after the update." if sys.platform.startswith("linux")
                                         else "The Cubeon Updater will offer Restart when installation finishes.")
                thread_safe_ui.refresh(restart_overlay)
            _arm_window_gone_exit("verified launcher update", delay=8.0)
            page.run_task(close_update)
            return True
        except Exception:
            handoff.cancel()
            _update_exit.clear()
            timer = _window_gone.get("timer")
            if timer is not None:
                timer.cancel()
            _window_gone["timer"] = None
            _window_gone["dismissed_at"] = None
            raise

    def _update_notice(phase, release):
        if _auto_updates.cancel_event.is_set():
            return
        messages = {
            "downloading": f"Downloading Cubeon {release.version} update…" if release else "",
            "deferred": "Cubeon update verified. It will install on a startup when no game or downloads are active.",
            "postponed": "Cubeon update postponed. It will be offered again on the next startup.",
            "previous-failure": "The last Cubeon update failed. Your recovery files are kept; automatic retry is paused for 24 hours.",
            "failed": "Cubeon could not complete the update. Your current installation is kept; see cubeon.log.",
        }
        if phase in messages:
            _show_snack(messages[phase], duration=6000)

    _auto_updates = AutoUpdater(prepare=_prepare_update, request_exit=_close_for_update,
                               resume=_resume_after_update, notice=_update_notice,
                               confirm=_confirm_update)
    _auto_updates.start()

    # -----------------------------------------------------------------
    # CUBEON UPDATE CHECK (Phase 7)
    # The check itself ran once, early on (see UPDATE CHECK above): the toast
    # and the snackbar are two channels of ONE announcement, so there is
    # deliberately nothing here. A second check here was the "spam" half of
    # the 2026-10-18 report - it re-fetched the feed (without the update
    # token) purely to fire the OS toast, on top of the snackbar, on every
    # single start. The per-version marker now gates both.
    # -----------------------------------------------------------------

    # --- Clear the Discord activity when the launcher window closes ---
    # Without this, the "Playing / in the launcher" presence can linger on the
    # player's profile after they quit Cubeon. Best-effort and version-tolerant:
    # --- Window geometry persistence + close cleanup -----------------------
    # on_window_event was renamed on some Flet builds, so absent/odd behavior
    # just means the presence clears on the next launch instead.
    _geometry_timer = None  # debounce: resize/move fire a stream of events

    def _save_geometry_now():
        # Ignore move/close events emitted while the hidden splash/native
        # window still reports its placeholder geometry.
        if not _geometry_ready:
            return
        try:
            w = page.window
            # Fullscreen counts as maximized here: its rect is the whole
            # screen, and saving that would make the next fresh launch open
            # screen-sized-but-not-fullscreen.
            maximized = _is_chrome_maximized() or bool(_fullscreen["active"])
            if maximized:
                # Keep the last RESTORED geometry: the window manager's
                # un-maximize returns to its own remembered size, and saving
                # the maximized dimensions here would make the next fresh
                # launch open maximized-sized-but-not-maximized.
                prev = core.load_window_geometry()
                core.save_window_geometry(
                    prev.get("width") or w.width,
                    prev.get("height") or w.height,
                    prev.get("left"), prev.get("top"),
                    True)
            else:
                core.save_window_geometry(
                    w.width, w.height, w.left, w.top, False)
        except Exception:
            pass

    def _save_launcher_state():
        nonlocal _geometry_timer
        if _geometry_timer is not None:
            _geometry_timer.cancel()
            _geometry_timer = None
        _remember_instance_selection(version_dropdown.value)
        _save_geometry_now()

    def _park_window():
        state["window_focused"] = False
        _sync_wardrobe_motion()
        _save_launcher_state()

    def _on_window_event(e):
        try:
            raw = getattr(e, "type", "") or getattr(e, "data", "")
            ev = str(getattr(raw, "value", raw)).split(".")[-1].lower()
            if _tray is not None:
                if ev == "close" and not _client_closing.is_set() and _tray.request_hide():
                    return
                if ev == "hide" and _tray.hidden:
                    return
            if sys.platform == "darwin" and ev in ("close", "hide", "disconnect"):
                logging.getLogger("cubeon.desktop_runtime").info(
                    "macOS window event: %s", ev)
            if ev in ("blur", "minimize", "hide", "close", "disconnect"):
                state["window_focused"] = False
                _sync_wardrobe_motion()
            elif ev in ("focus", "restore", "show"):
                state["window_focused"] = True
                _sync_wardrobe_motion()
                if ev == "focus" and not instance_storage.blocked() and active_tab.get("value") == "mods":
                    threading.Thread(target=refresh_mods_list, name="mods-focus-refresh", daemon=True).start()
            if ev in ("close", "hide", "disconnect"):
                # The native client can report only "hide" during a real close.
                _save_launcher_state()
                if ev in ("close", "disconnect"):
                    _window_closer.mark_closed()
                    # The window is gone for real. End the desktop client so
                    # ft.run() - which waits on that process - returns and
                    # _session_loop can classify the end and honour a pending
                    # "Restart to apply" (it must NOT be skipped, which is
                    # why there is no os._exit() here).
                    try:
                        _kill_flet_client()
                    except Exception:
                        pass  # module-global under __main__; absent in tests
                # "hide" also fires on minimize, so the watchdog re-checks
                # that no flet client is left before it touches anything.
                _arm_window_gone_exit(f"window {ev}",
                                      delay=2.0 if ev == "hide" else 1.0)
            elif ev.replace("_", "-") in ("enter-full-screen",
                                           "leave-full-screen"):
                # A fullscreen change we did NOT make (the WM, a client-side
                # Escape, a macOS zoom) must not leave our flag - and with it
                # the resize handles and the geometry save - stale until the
                # next F11. Adopt the native state; never write it back (that
                # would ping-pong with the event that just arrived).
                _adopt_fullscreen_state(
                    ev.replace("_", "-") == "enter-full-screen")
            elif ev in ("resized", "resize", "move", "moved",
                        "maximize", "unmaximize", "rescale"):
                if ev in ("maximize", "unmaximize"):
                    # With the custom frame the glyph follows the NATIVE state,
                    # not our click: the drag area's double-click and Win+arrow
                    # maximize the window without the button ever being pressed.
                    _set_chrome_maximized(
                        winchrome.maximize_state(ev, _chrome_state["maximized"]))
                elif ev in ("resized", "resize", "rescale"):
                    # Belt-and-braces for a WM that ignored our maximize on a
                    # hidden window (the "maximized but it isn't / can't
                    # resize" report): the first real resize event is our
                    # chance to adopt what the OS actually did.
                    native = _native_maximized()
                    if native is not None and native != _chrome_state["maximized"]:
                        _set_chrome_maximized(native)
                # Debounced: dragging the window fires dozens of events, and
                # each save is a tiny file write. Saving 400ms after the last
                # event is plenty; a crash mid-drag only loses the last tweak.
                # "moved" is flet's post-drag spelling - without it in this
                # tuple positions were never captured, and the session-end
                # save persisted a placeholder ("always top-left" report).
                nonlocal _geometry_timer
                if _geometry_timer is not None:
                    _geometry_timer.cancel()
                _geometry_timer = threading.Timer(0.4, _save_geometry_now)
                _geometry_timer.daemon = True
                _geometry_timer.start()
        except Exception:
            pass

    # Flet 0.86: window events live on page.window.on_event (Page.on_window_event
    # was removed; assigning it silently did nothing, so close-time cleanup
    # never actually ran on this build). e.type is a WindowEventType enum.
    try:
        page.window.on_event = _on_window_event
    except Exception:
        pass

    # The RELIABLE "the client is gone" signal, on every flet build we ship.
    #
    # Verified on BOTH flet 0.86.5 (the Windows build) and 1.0.3, 2026-10-06:
    # when the desktop client dies, flet's socket server calls session.close(),
    # which dispatches the PAGE-level "close" event. page.on_disconnect is
    # NEVER dispatched - Session.disconnect() has no callers at all in either
    # build - so wiring on_disconnect alone left the process running forever
    # with no window (the background bug). on_disconnect is still wired below
    # because some builds/web do deliver it; the handler is idempotent.
    #
    # It only saves geometry and arms the watchdog: the real exit happens in
    # _window_gone_finish if ft.run() never comes back, and otherwise the
    # session loop does it (which is what keeps "Restart to apply" working).
    def _on_page_gone(_e):
        if sys.platform == "darwin":
            logging.getLogger("cubeon.desktop_runtime").info("macOS page closed/disconnected")
        if _auto_updates is not None:
            _auto_updates.stop()
        if _tray is not None:
            _tray.stop()
        _save_launcher_state()
        if friends_service is not None:
            friends_service.set_notice_handler(None)
        cubeon_toast.uninstall(page)
        _window_closer.mark_closed()
        _arm_window_gone_exit("page closed", delay=2.0)

    for _hook in ("on_close", "on_disconnect"):
        try:
            setattr(page, _hook, _on_page_gone)
        except Exception:
            pass

    # End-of-session cleanup callable, executed by the __main__ block right
    # after ft.run returns (the only reliable "window session ended" moment
    # on this build - see the long note there). A session end means the
    # process is on its way out, so everything process-scoped is stopped here.
    def _do_session_end_cleanup():
        # Save before stopping services that can block; the session loop also
        # performs this save synchronously as soon as ft.run() returns.
        _save_launcher_state()
        if _auto_updates is not None:
            _auto_updates.stop()
        if _tray is not None:
            _tray.stop()
        if friends_service is not None:
            friends_service.set_notice_handler(None)
        cubeon_toast.uninstall(page)
        _rpc.clear()
        _rpc.close()
        # The session's page is gone; the process-scoped controller watcher
        # must stop routing events at it.
        _session_runtime["controller_page"] = None
        _session_runtime["controller_handlers"] = None
        if friends_service is not None:
            try:
                friends_service.stop()
            except Exception:
                pass

    # Module-level _session_end is defined near the top of the file (it
    # must exist when main() runs under any entry point, including the
    # test harness which imports main as a module).
    _session_end["handler"] = _do_session_end_cleanup
    with _session_end_save_lock:
        _session_end["save"] = _save_launcher_state
    if isinstance(page, ft.Page) and tray_supported():
        _tray = TrayController(
            page, os.path.join(resolve_assets_dir(), "icon_32.png"),
            on_hide=_park_window, on_quit=_window_closer.request,
        )
        _tray.set_enabled(cfg.get("close_to_tray", False))

    # "Restart to apply" (Settings > Seasonal) arms a request event; the
    # session loop checks it the moment ft.run returns and re-execs into a
    # fresh launcher (see _session_loop).
    if _relaunch["request"] is None:
        _relaunch["request"] = threading.Event()

    # --- Keyboard shortcuts ------------------------------------------------
    # One dispatcher for the whole app (table + policy: cubeon/shortcuts.py).
    # It runs on flet's event loop and every action also has a mouse path (the
    # preview ✕, the nav icons, the Settings button, the big button), so the
    # whole handler is best-effort: a bad payload or a missing control must
    # never be able to take the UI down. F12 (inspector) stays here rather
    # than in the table - it is a dev tool behind the CUBEON_INSPECT gate.
    _shortcuts_dlg = {"dlg": None}

    def _dialog_mounted(dlg):
        """Is `dlg` currently in the page's dialog stack?

        Membership, not `.open`: flet removes a barrier-dismissed dialog from
        its stack WITHOUT clearing the flag, and show_dialog() RAISES for one
        that is still mounted (see cubeon/dialogs.py).
        """
        if dlg is None:
            return False
        stack = getattr(getattr(page, "_dialogs", None), "controls", None)
        if stack is None:
            return bool(getattr(dlg, "open", False))
        return dlg in list(stack)

    def _shortcut_row(combo, what):
        return ft.Row(
            [
                ft.Container(
                    content=ft.Text(combo, size=11.5, color=ACCENT,
                                    font_family=FONT_MONO,
                                    weight=ft.FontWeight.W_600),
                    bgcolor=ACCENT_TINT, border_radius=RADIUS,
                    padding=ft.padding.Padding.symmetric(horizontal=8,
                                                         vertical=4),
                    width=132,
                ),
                ft.Text(what, size=12.5, color=TEXT_DIM, expand=True),
            ],
            spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _show_shortcuts(e=None):
        """F1: the shortcut list. Toggles, so the same key dismisses it.

        Built once and reused - the list is static, and rebuilding per press
        would just stack dialog objects. Opened through cubeon_dialogs so it
        mounts exactly like every other dialog in the app.
        """
        try:
            dlg = _shortcuts_dlg["dlg"]
            if dlg is None:
                dlg = ft.AlertDialog(
                    modal=False, bgcolor=SURFACE,
                    title=ft.Text("Keyboard shortcuts", color=TEXT,
                                  weight=ft.FontWeight.W_800),
                    content=ft.Container(
                        width=440,
                        content=ft.Column(
                            [_shortcut_row(combo, what)
                             for combo, what in cubeon_shortcuts.CATALOGUE],
                            spacing=12, tight=True),
                    ),
                    actions=[ft.TextButton(
                        i18n.t("Close"),
                        on_click=lambda _e: cubeon_dialogs.close_dialog(page, _shortcuts_dlg["dlg"]))],
                )
                _shortcuts_dlg["dlg"] = dlg
            if _dialog_mounted(dlg):
                cubeon_dialogs.close_dialog(page, dlg)
            else:
                cubeon_dialogs.open_dialog(page, dlg)
        except Exception:
            pass

    def _jump_to_tab(index):
        """Shift+N: switch to the Nth top-bar tab (1-based).

        Indexed off `top_nav_items` instead of a hardcoded table, so the
        numbering always matches what the user actually sees - the Chat tab
        only exists in Friend-enabled builds.
        """
        try:
            n = int(index)
        except (TypeError, ValueError):
            return
        if 1 <= n <= len(top_nav_items):
            switch_tab(top_nav_items[n - 1][0])

    def _shortcut_overlay_open():
        # Keep launcher commands behind dialogs, the tour and retained panes.
        dialogs = getattr(getattr(page, "_dialogs", None), "controls", []) or getattr(page, "opened", [])
        tour = _onboard_overlay is not None and _onboard_overlay.visible
        return (bool(dialogs) or tour or _account_panel_is_open() or picker.is_open()
                or cubeon_toast.history_open(page)
                or active_tab["value"] == "settings"
                or (active_tab["value"] == "chat" and state.get("chat_composing", False)))

    def _on_key(e):
        try:
            # flet 0.86+ spells the payload `key`; keeps `data` as a fallback
            # for older builds. The modifier attributes have been spelled both
            # `ctrl` and `control` across releases, so read both.
            key = getattr(e, "key", "") or getattr(e, "data", "")
            action = cubeon_shortcuts.resolve(
                key,
                ctrl=(getattr(e, "ctrl", False) is True
                      or getattr(e, "control", False) is True),
                alt=getattr(e, "alt", False) is True,
                shift=getattr(e, "shift", False) is True,
                meta=getattr(e, "meta", False) is True,
            )
            if action is None:
                if str(key) == "F12" and _inspector_enabled:
                    _open_inspector()
                return
            if action == cubeon_shortcuts.ESCAPE:
                # Close the topmost thing, the way Escape is expected to
                # behave: a managed dialog, a panel, then fullscreen.
                _top_dialogs = list(getattr(getattr(page, "_dialogs", None), "controls", []) or
                                    getattr(page, "opened", []) or [])
                if _top_dialogs:
                    cubeon_dialogs.close_dialog(page, _top_dialogs[-1])
                elif _dialog_mounted(_shortcuts_dlg["dlg"]):
                    cubeon_dialogs.close_dialog(page, _shortcuts_dlg["dlg"])
                elif cubeon_toast.close_history(page):
                    return
                elif picker.is_open():
                    picker.close()
                elif _account_panel_is_open():
                    _close_account_panel()
                elif active_tab["value"] == "screenshots":
                    switch_tab(screenshots_return_tab["value"])
                elif (active_tab["value"] == "server_plugins"
                      and getattr(server_plugins_tab.content, "close_detail", None)
                      and server_plugins_tab.content.close_detail()):
                    pass
                elif (getattr(mods_tab.content, "close_detail", None)
                      and mods_tab.content.close_detail()):
                    pass
                elif _fullscreen["active"]:
                    _set_fullscreen(False)
            elif action == cubeon_shortcuts.FULLSCREEN:
                _toggle_fullscreen()
            elif action == cubeon_shortcuts.HELP:
                if not _shortcut_overlay_open() or _dialog_mounted(_shortcuts_dlg["dlg"]):
                    _show_shortcuts()
            elif action == cubeon_shortcuts.SETTINGS:
                if not _shortcut_overlay_open():
                    switch_tab("settings")
            elif action == cubeon_shortcuts.MAIN_ACTION:
                # Only when the big button is actually actionable: the mouse
                # path is blocked by `disabled`, and the keyboard must not be
                # a way around a disabled Play (incomplete install, launching,
                # a running game...). Whatever is live is handled by
                # _main_action_click's own state routing.
                if not play_button.disabled and not _shortcut_overlay_open():
                    _main_action_click()
            elif action == cubeon_shortcuts.QUIT:
                _chrome_close()
            else:
                tab = cubeon_shortcuts.tab_index(action)
                if tab and not _shortcut_overlay_open():
                    _jump_to_tab(tab)
        except Exception:
            pass
    try:
        page.on_keyboard_event = _on_key
    except Exception:
        pass



# Flet's desktop client cannot remove its implicit Flutter view. On EVERY
# window close it asks the engine and the engine refuses:
#   embedder.cc (2603): 'FlutterEngineRemoveView' returned
#   'kInvalidArguments'. Remove view info was invalid. The implicit view
#   cannot be removed.
# On flet 0.86 the same teardown then emits, twice,
#   ** (flet:N): WARNING **: Attempted to set message handler on an
#   FlBinaryMessenger without an engine
# Nothing has failed: the window is already gone, the engine refuses a
# removal that was never possible, and Cubeon then ends the leftover client
# (see _kill_flet_client, which documents the ghost window this leaves). The
# line is client-side, so it cannot be prevented from Python - it is dropped
# from the console like the atk-bridge noise, but still recorded in
# _client_tail so a crash record keeps the evidence that a close happened.
_CLIENT_TEARDOWN_NOISE = re.compile(
    r"FlutterEngineRemoveView"
    r"|[Tt]he implicit view cannot be removed"
    r"|FlBinaryMessenger without an engine")

# Reported by the Linux client when a queued compositor frame outlives its
# destroyed view. Only quiet these exact diagnostics AFTER close was requested
# or the session closed; identical warnings in a live window remain visible.
_CLIENT_DISPOSED_VIEW_NOISE = re.compile(
    r"invalid unclassed pointer in cast to '(?:FlView|GtkWidget)'"
    r"|gtk_widget_(?:get_allocation|get_scale_factor|queue_draw): assertion 'GTK_IS_WIDGET \(widget\)' failed"
    r"|fl_compositor_get_frame_size\(FlCompositor \*, size_t \*, size_t \*\): assertion 'FL_IS_COMPOSITOR\(self\)' failed")


def run_sync(page) -> None:
    """Build the launcher against `page` on a private event loop.

    A convenience for the test/tool harnesses: Flet awaits main() on its own
    loop, but they build the UI from a plain synchronous script, so they need
    the coroutine driven to completion here. Never used by a real launch - do
    not call it from inside a running loop.
    """
    asyncio.run(main(page))


# This is the standard Python entry point - when the script is run directly, start the Flet app.
if __name__ == "__main__":

    # Crash forensics start HERE, not in main(). setup_logging() used to be
    # reached only from main() - the flet SESSION callback - so a client that
    # died BEFORE the window ever painted left NOTHING in cubeon.log. That is
    # exactly the crash reported on 2026-10-18 (KDE's crash reporter showed
    # "flet ... encountered a fatal error and was closed"): the whole event
    # was invisible to us, and the only evidence in existence was a
    # screenshot. Idempotent, so main()'s later call becomes a no-op.
    from cubeon.logging_setup import setup_logging as _setup_logging
    _setup_logging()
    from cubeon import incident as _incident
    _incident.capture_rendering_overrides()

    # Silence GTK's accessibility bridge on the flet client. It fails to
    # plug into AT-SPI on KDE/X11 and prints
    #   (flet:N): Atk-CRITICAL **: atk_socket_embed: assertion 'plug_id != NULL' failed
    # on nearly every launch - including perfectly working ones. Pure noise;
    # NO_AT_BRIDGE stops GTK from loading the broken bridge at all. Set
    # BEFORE ft.run() so the client inherits it (flet passes os.environ
    # to the client process).
    if sys.platform.startswith("linux"):
        os.environ.setdefault("NO_AT_BRIDGE", "1")

    # The atk-bridge env alone doesn't stop the flet client's GTK a11y
    # socket from printing
    #   Atk-CRITICAL **: atk_socket_embed: assertion 'plug_id != NULL'
    # to inherited stderr on every launch (a KDE/X11 cosmetic - the socket
    # has no atk-bridge to plug into; the window works fine). The client's
    # stderr is inherited, so we wrap flet_desktop's spawn just enough to
    # stream it through a drop-filter: everything that isn't that one
    # known-harmless line still reaches the log. Restored to the real
    # stream so genuine client errors (GL timeouts, engine failures)
    # keep arriving.
    import flet_desktop as _flet_desktop
    _real_open_view_async = _flet_desktop.open_flet_view_async
    _ATK_NOISE = re.compile(
        r"Atk-CRITICAL|atk_socket_embed|plug_id != NULL")
    # The flet client logs this line for every OpenGL frame it fails to
    # produce within the timeout. One of them at startup is a slow driver
    # warm-up; a steady stream is the wedged-driver state (see
    # _wedge_watchdog below).
    _GL_FRAME_TIMEOUT = re.compile(
        r"Timed out waiting for OpenGL frame")

    # --- Wedge watchdog ---------------------------------------------------
    # The flet client's failure mode is normally a CRASH (signal death ->
    # ft.run returns -> _classify_session_end -> software-GL retry ladder).
    # But it can also WEDGE instead: window mapped, not a single frame
    # rendered, ~180% CPU spinning, and ft.run never returning. In that
    # state every recovery mechanism in _session_loop is unreachable (it
    # all lives after ft.run returns), and the
    # user is left with a zombie window - observed live on 2026-09-19
    # (Mesa 26.1 / AMD Polaris) right after a restart re-exec. The wedge
    # reproduces even AFTER _reveal_window has run: the marker proves the
    # reveal task executed, not that frames flow (measured: marker written
    # at T, "no OpenGL frame" timeouts at T+0.6s, T+0.7s, client frozen
    # indefinitely).
    #
    # The fix is NOT to tear down the session from a side thread (ft.run
    # is not re-entrant); it is to kill the wedged client. Its death makes
    # ft.run return normally, and the EXISTING classified recovery ladder
    # takes over: pre-paint -> software-GL retry; painted-but-dead ->
    # mid-session re-exec.
    #
    # The judgment is pure evidence from the client itself - it logs
    # "Timed out waiting for OpenGL frame" for every frame it fails to
    # produce. Kill requires ALL of:
    #   >= _WEDGE_TIMEOUTS timeouts since THIS client spawned,
    #   the newest one within _WEDGE_RECENT seconds of now (it is failing
    #     right now, not historically),
    #   the client is between _WEDGE_GRACE and _WEDGE_WINDOW old.
    # A healthy client emits none of these lines; a merely slow one emits
    # one or two (each costs 10s of no-frame time). Three fresh ones in
    # the first minute means the rasterizer is producing nothing and the
    # window is already frozen - the kill only changes what the user
    # watches: a restart attempt instead of a dead picture. After
    # _WEDGE_WINDOW the client is considered stable; a later wedge is the
    # (much rarer) mid-session case left to its own path.
    _wedge_lock = threading.Lock()
    # Signalled by _wedge_arm: while no client is armed the watchdog blocks
    # here instead of polling 4x/second for the whole app life.
    _wedge_wake = threading.Event()
    # pid/armed_at None = no live client being judged; set on each spawn.
    # "stamps" are the recent GL-frame timeout times (monotonic), pruned to
    # _WEDGE_RECENT - the BURST test below reads them.
    _wedge_state = {"stamps": [], "pid": None, "armed_at": None}
    _WEDGE_GRACE = 12.0    # min client age before judging
    _WEDGE_WINDOW = 60.0   # only judge a client this early in its life
    # The numbers below are NOT guesses - they come from the measured
    # signature of a real wedge on this machine (2026-09-19, Mesa 26.1 /
    # AMD Polaris). A wedged client emits its GL-frame timeouts as a short
    # BURST and then goes silent forever while burning CPU:
    #   rt2.log ghost 29728: 2 lines 0.155s apart, then silent 34+ min
    #   rt.log  slave 22385: 2 lines 0.216s apart, then silent
    #   rt.log  slaves 22020/22263: 1 line each, then killed by the next
    #                                restart
    # So the burst length is TWO (a threshold of 3 could never fire - the
    # original value was dead code). The burst GAP matters just as much:
    # each timeout line means 10s of no frame, so a merely SLOW client also
    # emits several - but spaced ~10s apart, one per failed frame. Only a
    # client that is producing NOTHING emits them seconds apart, and THAT
    # is the wedge. Without the gap test, two slow frames in the first
    # minute killed a healthy session and the recovery ladder immediately
    # reopened Cubeon - the "it reopens after I close it" bug.
    # Tradeoff, stated plainly: a false positive costs one automatic
    # session restart (the client is killed and ft.run returns, so the
    # EXISTING recovery ladder runs); a false negative is a frozen window
    # the user can never dismiss and a launcher that can never be reopened.
    # Erring toward the restart is correct - but only for the real burst.
    _WEDGE_TIMEOUTS = 2    # GL-frame timeout lines required (measured: 2)
    _WEDGE_RECENT = 25.0   # newest timeout must be this fresh
    _WEDGE_BURST_GAP = 4.0  # two stamps must be closer than this (measured: ~0.2s)
    _WEDGE_ESCALATE = 3.0  # SIGTERM -> SIGKILL wait

    def _wedge_note_gl_timeout():
        with _wedge_lock:
            now = time.monotonic()
            stamps = [t for t in _wedge_state["stamps"]
                      if now - t <= _WEDGE_RECENT]
            stamps.append(now)
            _wedge_state["stamps"] = stamps[-8:]

    def _wedge_arm(pid):
        with _wedge_lock:
            _wedge_state["pid"] = pid
            _wedge_state["armed_at"] = time.monotonic()
            _wedge_state["stamps"] = []
        _wedge_wake.set()   # wake the idle watchdog for this client

    def _wedge_disarm():
        with _wedge_lock:
            _wedge_state["pid"] = None
            _wedge_state["armed_at"] = None
            _wedge_state["stamps"] = []

    def _wedge_watchdog():
        # One daemon for the whole process life: wait for a client, judge
        # it once, then loop for the next session/retry/re-exec client.
        while True:
            # Cleared BEFORE reading the state, so an _wedge_arm() landing in
            # between cannot be swallowed (this iteration then sees the armed
            # client, or the wait below is woken by it).
            _wedge_wake.clear()
            with _wedge_lock:
                pid, armed_at = (_wedge_state["pid"],
                                 _wedge_state["armed_at"])
            if pid is None or armed_at is None:
                # Idle: block until a client is spawned. This used to poll
                # every 0.25s (4 wakeups/second) whenever no game was running.
                _wedge_wake.wait()
                continue
            now = time.monotonic()
            age = now - armed_at
            with _wedge_lock:
                pid, stamps = (_wedge_state["pid"],
                               list(_wedge_state["stamps"]))
            if pid is None:
                continue  # disarmed between reads; take the next client
            if age > _WEDGE_WINDOW:
                _wedge_disarm()  # stable client; done judging this one
                continue
            stamps = [t for t in stamps if now - t <= _WEDGE_RECENT]
            burst = (len(stamps) >= _WEDGE_TIMEOUTS
                     and (stamps[-1] - stamps[-2]) <= _WEDGE_BURST_GAP)
            if (age >= _WEDGE_GRACE and burst
                    and now - stamps[-1] <= _WEDGE_RECENT):
                # Wedged: kill so ft.run returns and the classified
                # recovery ladder restarts the session.
                print("cubeon: client is producing no OpenGL frames - "
                      "treating the wedged driver as a crash and "
                      "restarting the session", flush=True)
                killed = False
                try:
                    os.kill(pid, 0)
                    try:
                        os.kill(pid, signal.SIGTERM)
                        killed = True
                    except OSError:
                        pass
                except OSError:
                    pass  # client gone on its own already
                _wedge_disarm()
                if killed:
                    escalate_at = time.monotonic() + _WEDGE_ESCALATE
                    while time.monotonic() < escalate_at:
                        try:
                            os.kill(pid, 0)
                        except OSError:
                            break  # took the polite exit
                        time.sleep(0.1)
                    else:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError:
                            pass
                continue
            time.sleep(0.5)

    _wedge_thread = threading.Thread(
        target=_wedge_watchdog, daemon=True, name="cubeon-wedge-watchdog")
    _wedge_thread.start()

    # The tail of the CURRENT client's own output, kept for the crash record
    # (cubeon/incident.py). main.py's filter below is the only place that text
    # passes through, and stdout is not somewhere a user can send us from.
    _client_tail = _incident.ClientOutputTail()

    async def _filtered_open_flet_view_async(page_url, assets_dir, hidden):
        _client_closing.clear()
        _startup_mark("preparing desktop client")
        args, flet_env, pid_file = \
            _flet_desktop.__locate_and_unpack_flet_view(
                page_url, assets_dir, hidden)
        flet_env = _incident.flet_client_environment(flet_env)
        if sys.platform == "linux":
            from cubeon import desktop_scroll

            flet_env = await asyncio.to_thread(desktop_scroll.client_environment, flet_env)
        native_output = None
        if sys.platform == "darwin":
            # open's own pipe does not carry the LaunchServices app's output.
            # Its supported redirection options expose native diagnostics too.
            native_output = pid_file + ".output"
            args[1:1] = ["--stdout", native_output, "--stderr", native_output]
            logging.getLogger("cubeon.desktop_runtime").info(
                "macOS desktop launch: parent_bundle=%s parent_service=%s hidden=%s",
                os.environ.get("__CFBundleIdentifier", "unset"),
                os.environ.get("XPC_SERVICE_NAME", "unset"),
                flet_env.get("FLET_HIDE_WINDOW_ON_START", "unset"))
        # The flet.exe client must not flash its own console either
        # (asyncio passes kwargs to the underlying subprocess on Windows).
        from cubeon.winproc import hidden as _hidden_kw
        launched_at = time.time()
        proc = await asyncio.create_subprocess_exec(
            args[0], *args[1:], env=flet_env,
            # Capture BOTH streams and merge them (stderr -> stdout) so the
            # wedge detector below can never be defeated by which fd a
            # message happens to land on. The GL-frame warnings are GLib
            # `** (flet:N): WARNING **` lines (they arrive on stderr in the
            # wild - measured 2026-09-19), but a fake/replacement client,
            # or any upstream logging change, can print to stdout. A
            # detector that only watched stderr looked correct while
            # silently never firing once already; one pipe, no assumption.
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **_hidden_kw(),
        )
        _startup_mark("desktop client process started")
        proc._cubeon_macos_helper = sys.platform == "darwin" and args[0] == "open"
        proc._cubeon_launched_at = launched_at
        if native_output is not None:
            def capture_native_output():
                try:
                    with open(native_output, "rb") as stream:
                        stream.seek(0, os.SEEK_END)
                        stream.seek(max(0, stream.tell() - 65536))
                        lines = stream.read().decode("utf-8", "replace").splitlines()
                    for line in lines:
                        _client_tail.add(line)
                    for line in lines[-12:]:
                        logging.getLogger("cubeon.desktop_runtime").info(
                            "macOS native output: %s", line[:2048])
                except OSError:
                    pass
                finally:
                    try:
                        os.unlink(native_output)
                    except OSError:
                        pass
            proc._cubeon_capture_native_output = capture_native_output
        logging.getLogger("cubeon.desktop_runtime").info(
            "Desktop client started: pid=%s executable=%s pid_file=%s kind=%s",
            proc.pid, args[0], pid_file, "helper" if args[0] == "open" else "native")
        # Fresh client: (re)start the wedge judgment window for it. Any
        # previous client is already gone by the time flet spawns the next.
        _wedge_arm(proc.pid)

        async def _filter_client_output():
            # Async pipe: must be read with await readline() (a sync read
            # here leaves the coroutine un-awaited and eats ALL client
            # output instead of filtering it).
            # Destination is the real stderr (unchanged from when only
            # stderr was filtered) with an explicit flush: the merged pipe
            # is block-buffered whenever the launcher's own stdout is not a
            # tty, which would otherwise hold diagnostic lines back.
            try:
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", "replace")
                    if _ATK_NOISE.search(line):
                        continue
                    # Keep the tail for the crash record before anything else
                    # looks at the line: the client's own last words are the
                    # only place a Mesa/GTK/wayland library name shows up.
                    _client_tail.add(line)
                    if _CLIENT_TEARDOWN_NOISE.search(line):
                        # Known-benign client shutdown chatter (see the
                        # constant): the window is already closing, so it
                        # must not read like a launcher failure in the
                        # terminal. Recorded above, not echoed.
                        continue
                    if _client_closing.is_set() and _CLIENT_DISPOSED_VIEW_NOISE.search(line):
                        # Keep disposed-view evidence in the incident tail,
                        # while retaining all live rendering diagnostics.
                        continue
                    if _GL_FRAME_TIMEOUT.search(line):
                        # The client announces every OpenGL frame it failed
                        # to produce. A burst of these with no painted
                        # window is the wedged-driver state (measured live
                        # 2026-09-19: window mapped, zero frames, ~180% CPU,
                        # ft.run never returning - so NOTHING downstream
                        # could recover). The wedge watchdog turns the
                        # burst into a session restart.
                        try:
                            _wedge_note_gl_timeout()
                        except Exception:
                            pass
                    try:
                        sys.__stderr__.write(line)
                        sys.__stderr__.flush()
                    except Exception:
                        pass
            except Exception:
                pass

        asyncio.get_running_loop().create_task(_filter_client_output())
        return proc, pid_file

    _flet_desktop.open_flet_view_async = _filtered_open_flet_view_async

    # assets_dir tells Flet where "..." src paths (window icon, sidebar
    # logo) resolve to on disk. Paths in src= are relative to this folder
    # itself - e.g. src="icon.svg" resolves to assets/icon.svg on disk.
    # (Using src="assets/icon.svg" here would double the path and fail.)
    #
    # Built as an ABSOLUTE path from this script's own location rather than
    # the relative string "assets" - a relative path only resolves correctly
    # if the app happens to be launched with the project folder as the
    # current working directory. Launched any other way (a shortcut, an
    # IDE run config, `python /some/other/path/main.py`), Flet can't find
    # the assets folder, silently fails to load icon.svg, and the sidebar
    # logo falls back to a generic placeholder glyph instead of the real
    # Cubeon mark. An absolute path always resolves correctly regardless of
    # cwd at launch time.
    _assets_dir = resolve_assets_dir()

    # --- GPU-crash auto-recovery -------------------------------------------
    # The flet client may die to a driver bug (observed: AMD Polaris +
    # Mesa 26.1 gallium, SIGSEGV inside libgallium on first frame - both
    # hardware AND llvmpipe paths, flaky). Nothing in this repo can fix a
    # system driver, but the launcher can refuse to stay dead:
    #
    #   attempt 1: normal launch (hardware GL)
    #   client dies pre-paint -> relaunch with software GL
    #   client dies again -> one final fresh-process attempt with softpipe
    #   dies a third time / user closes normally -> give up, exit
    #
    # A clean session (window painted, then closed) resets the counter, so
    # every launch gets fresh chances.
    from cubeon.paths import CUBEON_HOME as _CUBEON_HOME
    _gl_fallback_marker = os.path.join(_CUBEON_HOME, "use_software_gl")

    # Set once the UI is actually up (see _reveal_window); checked after
    # ft.run returns to tell a clean close from a pre-paint GPU crash.
    _ui_up_marker = os.path.join(_CUBEON_HOME, "ui_painted_ok")

    # --- Clean shutdown state (shared with main()) --------------------------
    # A real Flet close can miss delivery of window events. End-of-session
    # cleanup (Discord presence clear, friends disconnect, launcher state
    # save) runs HERE, right
    # after ft.run returns in the main thread, which is the one moment that
    # reliably means "the window session just ended".
    # (the cleanup slot itself is module-level; see its definition near the
    # imports. This local copy was a duplicate - removed.)
    _MAX_CLIENT_RETRIES = 2
    # All GPU-crash re-execs share CUBEON_GPU_RESTARTS, which survives execve.
    # A mix of pre-paint and mid-session crashes must not reset the budget.
    _MAX_MIDSESSION_RESTARTS = 2

    # The flet client's exit status for the session that just ended, filled by
    # the capture installed below. 0 = normal close, negative = signal death.
    _last_client_exit = {"code": None}
    _capture_flet_client_exit(_last_client_exit)


    def _run_flet_once():
        ft.run(main, assets_dir=_assets_dir, view=ft.AppView.FLET_APP_HIDDEN)

    # session_loop: run flet sessions until the process should end.
    #
    #   run session -> crashed pre-paint? retry (up to 2) with software GL
    #   session painted + user closed: exit (a clean close ends the process)
    #
    # Tray hiding keeps this session alive. Explicit quit releases
    # prevent_close and ends the native session before the process exits.
    def _kill_flet_client():
        """Ends the flet desktop client left over from a finished session.

        Flet 0.86 cannot remove its implicit view (the client logs
        "FlutterEngineRemoveView returned kInvalidArguments - the implicit
        view cannot be removed" on the X button). The Python session ends,
        but the CLIENT PROCESS stays alive with its window still mapped,
        now showing the engine's disconnected placeholder - a bare spinner
        and "Working...". So after closing the launcher the user was left
        staring at a ghost window that belongs to no session, which looks
        exactly as broken as it is.

        ft.run() doesn't clean that up (it owns a pid file under a random
        temp name we're not given), so the client is found the direct way:
        our own child processes named "flet". Matching on the name matters
        - Minecraft is a child of this process too (comm "java") and must
        never be touched by this.
        """
        if not os.path.isdir("/proc"):
            # Windows/macOS have no /proc, but the same ghost can survive a
            # close there - and on Windows the flet client is the thing users
            # see as "Cubeon still running in the background". Find our flet
            # client with psutil (a dependency) and end it. Two-factor match
            # (our child, or our assets dir in its command line) so another
            # live Cubeon instance is never touched; the "flet" name filter
            # excludes Minecraft (java).
            try:
                import psutil
            except Exception:
                return False
            me = os.getpid()
            victims = []
            for proc in psutil.process_iter(
                    ["pid", "name", "ppid", "cmdline"]):
                try:
                    info = proc.info
                    if "flet" not in (info.get("name") or "").lower():
                        continue
                    cmdline = " ".join(info.get("cmdline") or [])
                    if info.get("ppid") == me or (
                            _assets_dir and _assets_dir in cmdline):
                        victims.append(info["pid"])
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if not victims:
                return False
            for pid in victims:
                try:
                    psutil.Process(pid).terminate()
                except Exception:
                    pass
            time.sleep(0.5)
            for pid in victims:
                try:
                    proc = psutil.Process(pid)
                    if proc.is_running():
                        proc.kill()
                except Exception:
                    pass
            return True
        me = os.getpid()
        victims = []
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", "rb") as fh:
                    head, _, tail = fh.read().rpartition(b")")
                comm = head.partition(b"(")[2].decode("utf-8", "replace")
                fields = tail.split()
                ppid = int(fields[1])
                state = fields[0].decode("ascii", "replace")
            except (OSError, IndexError, ValueError):
                continue  # process vanished mid-read, or an odd stat line
            if ppid == me and comm == "flet":
                # A zombie already exited - nothing to kill. (On flet 0.86 the
                # client is normally reaped by ft.run before we get here, so
                # this scan is a safety net; the session is classified by exit
                # status, not by what this finds.)
                if state == "Z":
                    continue
                victims.append(int(entry))
        # Orphan sweep: a "flet" client whose parent is gone or is not a
        # launcher is a ghost from a DEAD Cubeon run - the launcher that
        # spawned it died before _kill_flet_client could run, and the
        # client was reparented (to systemd --user here), window still
        # mapped, CPU still burning. Measured live 2026-09-19: four ghost
        # windows on screen from three dead launchers. Identification is
        # two-factor so a healthy second instance is never touched:
        #   1. our assets dir must appear in the client's args;
        #   2. the parent must NOT be a live launcher (python/main.py or
        #      a process named like Cubeon). A reparented-to-systemd
        #      client or one whose parent vanished is a ghost; a client
        #      whose parent is a live launcher is another instance's
        #      working window.
        if _assets_dir:
            orphans = []
            for entry in list(os.listdir("/proc")):
                if not entry.isdigit() or int(entry) in victims:
                    continue
                try:
                    with open(f"/proc/{entry}/stat", "rb") as fh:
                        head, _, tail = fh.read().rpartition(b")")
                    comm = head.partition(b"(")[2].decode(
                        "utf-8", "replace")
                    fields = tail.split()
                    ppid = int(fields[1])
                    state = fields[0].decode("ascii", "replace")
                    if comm != "flet" or state == "Z" or ppid == me:
                        continue
                    with open(f"/proc/{entry}/cmdline", "rb") as fh:
                        args = fh.read().decode("utf-8", "replace")
                    if _assets_dir not in args:
                        continue  # not this app's client
                    with open(f"/proc/{ppid}/cmdline", "rb") as fh:
                        parent = (fh.read().decode("utf-8", "replace")
                                  .replace("\x00", " "))
                except OSError:
                    continue  # gone mid-read; catch it next sweep
                if "main.py" in parent or "cubeon" in parent.lower():
                    continue  # a live launcher owns it
                print(f"cubeon: sweeping an orphaned flet client left "
                      f"behind by a dead launcher (pid {entry})",
                      flush=True)
                orphans.append(int(entry))
            victims.extend(orphans)

        if not victims:
            return False
        for pid in victims:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        # Give the client its polite exit, then insist. A GPU-wedged client
        # ignoring SIGTERM must not keep the ghost window on screen.
        deadline = time.monotonic() + 2.0
        for pid in victims:
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                time.sleep(0.05)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        return True

    def _session_loop():
        while True:
            try:
                _retries = max(0, int(os.environ.get("CUBEON_GPU_RESTARTS", "0")))
            except ValueError:
                _retries = 0
            while True:
                if _retries or os.path.exists(_gl_fallback_marker):
                    # How many client attempts have already died. The
                    # fresh process inherits CUBEON_GPU_RESTARTS for both
                    # pre-paint and mid-session recovery. The driver is llvmpipe
                    # first, then softpipe - because the 2026-10-18 crash is
                    # in the LLVM rasterizer llvmpipe shares with radeonsi:
                    # see incident.driver_for_attempt.
                    _failed_attempts = _retries
                    # retry_environment also carries a dice roll on the OTHER
                    # way the flet client dies on Linux (the GTK/Wayland path)
                    # - only here, after a crash, and only when it can help:
                    # incident.wayland_x11_fallback keeps a working Wayland
                    # session native.
                    for _fk, _fv in _incident.retry_environment(
                            _failed_attempts).items():
                        if os.environ.get(_fk) != _fv:
                            os.environ[_fk] = _fv
                            print(f"cubeon: retrying with {_fk}={_fv}")

                # Each attempt needs a clean per-run marker state, a fresh slot
                # for the client's exit status, and an empty output tail (the
                # client about to start writes its own).
                try:
                    if os.path.exists(_ui_up_marker):
                        os.remove(_ui_up_marker)
                except OSError:
                    pass
                _last_client_exit["code"] = None
                _client_tail.clear()

                # A fresh session is also the natural place to reap the
                # ghosts of dead launchers (frozen client windows whose
                # parent died) - see the orphan sweep in _kill_flet_client.
                # Doing it HERE means the ghosts vanish the moment the new
                # session comes up, not when it closes again.
                _kill_flet_client()

                # FLET_APP_HIDDEN: the desktop client starts with its window
                # hidden, so the only transition the user sees is the single
                # reveal of the finished UI in _reveal_window.
                #
                # session_ended_at is stamped the moment ft.run returns; the
                # park logic below uses it to tell a reopen click that came
                # AFTER the user closed the window (honor it) from a stray
                # one made earlier in the session (ignore it). It can't use
                # "is a session running?" for that: ft.run keeps running for
                # a second or two of teardown after the window is gone, and
                # a click in that gap is the most common one there is.
                try:
                    # Fresh session: re-arm the window-gone watchdog (it was
                    # disarmed when the previous ft.run() returned) and drop
                    # any timer left over from that session.
                    _window_gone["ft_returned"] = False
                    _window_gone["dismissed_at"] = None
                    if _window_gone.get("timer") is not None:
                        try:
                            _window_gone["timer"].cancel()
                        except Exception:
                            pass
                        _window_gone["timer"] = None
                    _run_flet_once()
                except RuntimeError as _ex:
                    # Narrow, known teardown race: ^C delivered in the sliver
                    # between flet closing its asyncio loop and ft.run
                    # returning makes exit_gracefully raise "Event loop is
                    # closed" from inside the signal handler, unwinding ft.run
                    # itself. The session is over either way - classify it
                    # normally instead of dying with a cubeon.fatal CRITICAL.
                    if "Event loop is closed" not in str(_ex):
                        raise

                # From here on THIS process owns the exit: the window-gone
                # watchdog must not fire (it only exists for the case where
                # ft.run() never returns).
                _window_gone["ft_returned"] = True

                # flet's exit_gracefully handler is still installed but now
                # points at a closed loop - reclaim both signals before ANY
                # teardown code runs (see _reclaim_session_signals; a ^C in
                # _ct.join below used to raise out of the signal handler and
                # escape as a cubeon.fatal CRITICAL).
                _reclaim_session_signals()
                # Persist state synchronously before process cleanup can
                # block or reach its watchdog timeout.
                _flush_session_state()

                # First thing, before any cleanup: get rid of any leftover
                # ghost window (see _kill_flet_client). The flet 0.86 client is
                # normally already reaped by the time ft.run returns, so this is
                # just a safety net and its result no longer classifies the end.
                _kill_flet_client()

                # CUBEON_PERF=1: dump the repaint table for the session that
                # just ended. Printed HERE, not from atexit, because this
                # process leaves via os._exit/execv - atexit never runs.
                if os.environ.get("CUBEON_PERF"):
                    print(thread_safe_ui.perf_report()
                          or "cubeon repaint profile: no repaints recorded")

                # A pending "Restart to apply" (Settings > Appearance) outranks
                # every session-end classification: the ghost client is already
                # reaped above, so this execv cannot strand one. It goes
                # straight to the fresh launcher - no GL-fallback retry, no
                # parking; if re-exec itself fails there is no good in-process
                # recovery left (ft.run is once-per-process), so exit.
                _rl = _relaunch.get("request")
                if _rl is not None and _rl.is_set() and not _update_exit.is_set():
                    print("cubeon: restart requested - relaunching to apply "
                          "settings")
                    try:
                        _relaunch_fresh_process()
                    except Exception as ex:
                        print(f"cubeon: relaunch via re-exec failed ({ex})")
                    return  # nothing sane left in this process

                _cleanup = _session_end["handler"]
                _session_end["handler"] = None

                def _run_cleanup():
                    try:
                        if _cleanup is not None:
                            _cleanup()
                    except Exception:
                        pass

                # Watchdogged: native teardown (discord IPC,
                # friends WS) can deadlock - observed the whole process
                # hanging in futex_wait during exit on KDE.
                _ct = threading.Thread(target=_run_cleanup, daemon=True,
                                       name="cubeon-exit-cleanup")
                _ct.start()
                _ct.join(timeout=3.0)

                # ft.run returned. Classify WHY from the client's exit status
                # (captured while flet reaped it): a normal close exits 0, a
                # driver crash dies to a signal (-11 SIGSEGV, ...). See
                # _classify_session_end for the full contract.
                try:
                    ui_painted = os.path.exists(_ui_up_marker)
                    if ui_painted:
                        os.remove(_ui_up_marker)
                except OSError:
                    ui_painted = False

                _session_end_kind = _classify_session_end(
                    ui_painted, _last_client_exit["code"])
                # If the user already dismissed the window (close/hide/
                # disconnect), a signal death during teardown is NOT a crash to
                # recover from - it would re-exec the launcher and pop the
                # window back up right after the user closed it.
                _session_end_kind = _apply_dismissed_close(
                    _session_end_kind, _window_gone.get("dismissed_at"),
                    time.monotonic())

                # Record WHY this session ended, in cubeon.log, for every
                # kind - including the clean close, so support can tell "the
                # user closed it" from "cubeon.log just stops here". This is
                # the line the 2026-10-18 crash report could not contain:
                # before it, a client signal death was a print() to stdout
                # that nobody launching from a menu could see or send us.
                _incident.record_session_end(
                    _session_end_kind, _last_client_exit["code"], ui_painted,
                    _client_tail.lines())

                if _update_exit.is_set():
                    return  # the detached helper owns the next process

                if _session_end_kind == "clean_close":
                    # Real user close: clear any crash-fallback flag so the
                    # next session retries hardware GL (driver may be fixed),
                    # and reset the mid-session restart budget.
                    try:
                        if os.path.exists(_gl_fallback_marker):
                            os.remove(_gl_fallback_marker)
                            print("cubeon: clean session - hardware OpenGL re-enabled")
                    except OSError:
                        pass
                    os.environ.pop("CUBEON_GPU_RESTARTS", None)
                    return  # a clean close ends this process

                if _session_end_kind == "mid_session_crash":
                    # The window HAD painted, but the client died to a signal:
                    # a mid-session crash (observed live 2026-09-08: Mesa
                    # 26.1 SIGSEGV inside libgallium during a GTK paint).
                    # ft.run is ONCE-per-process - a second one can hang.
                    # Recovery is a wholesale process replacement instead: arm
                    # the software-GL fallback so the fresh image doesn't hit
                    # the same driver bug, and re-exec.
                    # Bounded by CUBEON_GPU_RESTARTS so a wedged driver can
                    # never turn this into an infinite relaunch loop; on
                    # exhaustion we exit, exactly as if the user had closed
                    # the window.
                    _gpu_restarts = _retries + 1
                    if _gpu_restarts <= _MAX_MIDSESSION_RESTARTS:
                        try:
                            os.makedirs(_CUBEON_HOME, exist_ok=True)
                            open(_gl_fallback_marker, "w").close()
                        except OSError:
                            pass
                        os.environ["CUBEON_GPU_RESTARTS"] = str(_gpu_restarts)
                        print(f"cubeon: client crashed mid-session (GPU "
                              f"driver?) - restarting with the selected rendering environment "
                              f"(attempt {_gpu_restarts})")
                        time.sleep(1.5)  # let the WM/core dump settle
                        try:
                            _relaunch_fresh_process()
                        except Exception as ex:
                            print(f"cubeon: mid-session restart via re-exec "
                                  f"failed ({ex})")
                        return  # execv, detached handoff, or nothing left
                    _incident.record_giving_up(
                        _MAX_MIDSESSION_RESTARTS, "mid_session_crash")
                    return  # restart budget exhausted: exit

                if _session_end_kind == "pre_paint_crash":
                    # A failed first frame still leaves native/Flet state in
                    # this interpreter. Recover in a fresh process, just as
                    # for a mid-session crash; never call ft.run twice here.
                    try:
                        os.makedirs(_CUBEON_HOME, exist_ok=True)
                        open(_gl_fallback_marker, "w").close()
                    except OSError:
                        pass
                    _retries += 1
                    if _retries <= _MAX_CLIENT_RETRIES:
                        os.environ["CUBEON_GPU_RESTARTS"] = str(_retries)
                        print(f"cubeon: client died before showing the window "
                              f"(attempt {_retries}) - restarting with the selected rendering environment",
                              flush=True)
                        time.sleep(1.5)  # let the WM/core dump settle
                        try:
                            if not _relaunch_fresh_process():
                                print("cubeon: couldn't restart the launcher")
                        except Exception as ex:
                            print(f"cubeon: startup restart via re-exec failed ({ex})")
                        return
                    else:
                        print("cubeon: client keeps dying before the window "
                              "shows - giving up")
                        _incident.record_giving_up(_retries, "pre_paint_crash")
                        return

    _session_loop()

    # Hard exit. Native threads (pango fontconfig, GLib leftovers) are
    # occasionally still alive and ignore daemon status during interpreter
    # shutdown, leaving a zombie launcher process. os._exit skips all
    # teardown beyond what we already did explicitly above. Cleanup handlers
    # have ALREADY run at this point (see loop body) - nothing is skipped.
    os._exit(0)
