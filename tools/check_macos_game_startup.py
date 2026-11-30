"""Native Minecraft 1.21.11 launch check for macOS CI.

Installs into a temporary game directory and uses Cubeon's real Java launch
path. Captures only the game window and saves logs for startup failures.
"""

import argparse
from contextlib import suppress
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time


VERSION = "1.21.11"
ROOT = Path(__file__).resolve().parent.parent
WINDOW_PROBE = r"""
import CoreGraphics
import Foundation
import Vision

let args = CommandLine.arguments
if args[1] == "window", let pid = Int(args[2]),
   let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                            kCGNullWindowID) as? [[String: Any]] {
    for window in windows where window[kCGWindowOwnerPID as String] as? Int == pid {
        guard window[kCGWindowLayer as String] as? Int == 0,
              let bounds = window[kCGWindowBounds as String] as? [String: Double],
              (bounds["Width"] ?? 0) >= 300, (bounds["Height"] ?? 0) >= 200,
              let id = window[kCGWindowNumber as String] as? Int else { continue }
        print(id)
        break
    }
} else if args[1] == "text" {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: args[2]))
    try handler.perform([request])
    for line in request.results ?? [] {
        if let text = line.topCandidates(1).first { print(text.string) }
    }
}
"""


def has_menu(text):
    normalized = re.sub(r"[^a-z]", "", text.lower())
    main = {"singleplayer", "multiplayer"}
    buttons = main | {"options", "quitgame"}
    found = {button for button in buttons if button in normalized}
    return bool(main & found) and len(found) >= 2


def error_dialog(process, output):
    snapshot = subprocess.check_output(
        ["/bin/ps", "-axww", "-o", "pid=,ppid=,command="], text=True, timeout=8,
    )
    children = {}
    for row in snapshot.splitlines():
        fields = row.split(maxsplit=2)
        if len(fields) == 3:
            pid, parent, command = fields
            children.setdefault(parent, []).append((pid, command))
    pending = [str(process.pid)]
    commands = []
    while pending:
        for pid, command in children.get(pending.pop(), ()):
            commands.append(command)
            pending.append(pid)
    errors = [cmd for cmd in commands if "GLFW error" in cmd]
    if errors:
        (output / "graphics-error.txt").write_text("\n".join(errors), encoding="utf-8")
        match = re.search(r"GLFW error \d+: [^\\\r\n\"]+", errors[0])
        return match.group(0) if match else "Minecraft opened a GLFW error dialog"
    if commands:
        (output / "startup-child-processes.txt").write_text("\n".join(commands), encoding="utf-8")
    return ""


def wait_for_menu(process, probe, output, seconds):
    deadline = time.monotonic() + seconds
    saw_window = False
    saw_capture = False
    capture_error = ""
    screenshot = output / "minecraft-window.png"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Minecraft exited with code {process.returncode} before showing the menu")
        message = error_dialog(process, output)
        if message:
            raise RuntimeError(message)
        window = subprocess.check_output([probe, "window", str(process.pid)], text=True, timeout=8).strip()
        if window:
            saw_window = True
            attempt = screenshot.with_name("capture.png")
            result = subprocess.run(
                ["/usr/sbin/screencapture", "-x", "-l", window, str(attempt)],
                capture_output=True, text=True, timeout=8,
            )
            if result.returncode == 0 and attempt.is_file():
                attempt.replace(screenshot)
                saw_capture = True
                text = subprocess.check_output([probe, "text", str(screenshot)], text=True, timeout=12)
                (output / "recognized-text.txt").write_text(text, encoding="utf-8")
                if has_menu(text):
                    print(f"Minecraft menu rendered in window {window}")
                    return
            elif result.stderr or result.stdout:
                capture_error = (result.stderr or result.stdout).strip()
        time.sleep(4)
    if not saw_window:
        raise RuntimeError("A Minecraft window was never visible on the runner")
    if not saw_capture:
        raise RuntimeError(f"The runner could not capture the Minecraft window: {capture_error}")
    raise RuntimeError("Minecraft showed a window but the menu was never recognized")


def capture_hang(process, output, java):
    if process.poll() is not None:
        return
    tool = str(Path(java).parent / "jcmd")
    with (output / "java-threads.txt").open("w", encoding="utf-8") as log:
        try:
            capture = subprocess.run(
                [tool, str(process.pid), "Thread.print", "-l"], stdout=log,
                stderr=subprocess.STDOUT, timeout=10, check=False,
            )
            if capture.returncode:
                with suppress(ProcessLookupError):
                    process.send_signal(signal.SIGQUIT)
        except (OSError, subprocess.TimeoutExpired) as error:
            log.write(f"jcmd unavailable: {error}\n")
            if process.poll() is None:
                with suppress(ProcessLookupError):
                    process.send_signal(signal.SIGQUIT)
    with (output / "sampling.log").open("w", encoding="utf-8") as log:
        try:
            subprocess.run(
                ["/usr/bin/sample", str(process.pid), "2", "5", "-file", str(output / "native-threads.txt")],
                stdout=log, stderr=subprocess.STDOUT, timeout=15, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            log.write(f"Sampling unavailable: {error}\n")


def run(output, seconds, scratch, loader, glfw_library):
    home = scratch / "home"
    home.mkdir()
    os.environ["HOME"] = str(home)
    os.environ["CUBEON_GAME_DIR"] = str(scratch / "game")
    sys.path.insert(0, str(ROOT))

    from cubeon import config, launch, mod_loaders, paths, versions

    source = scratch / "window.swift"
    source.write_text(WINDOW_PROBE, encoding="utf-8")
    probe = scratch / "window-probe"
    subprocess.run(["swiftc", str(source), "-o", str(probe)], check=True, timeout=90)
    paths.ensure_dirs()
    java = shutil.which("java")
    if not java or launch.java_major_version(java) != 21:
        raise RuntimeError("The Minecraft startup check requires Java 21")
    last_status = None

    def status(message):
        nonlocal last_status
        if message.startswith("Downloading game assets ("):
            message = "Downloading game assets"
        if message != last_status:
            print(message, flush=True)
            last_status = message

    versions.install_version(VERSION, lambda _: None, status, lambda _: None, explicit_java=True)
    profile = VERSION
    if loader != "vanilla":
        profile = mod_loaders.install_mod_loader(loader, VERSION, lambda _: None, status, lambda _: None)
    game = Path(paths.game_dir_for(profile))
    (game / "options.txt").write_text("onboardAccessibility:false\n", encoding="utf-8")
    settings = config.load_config() if loader != "vanilla" or glfw_library else None
    if glfw_library:
        settings["custom_jvm_flags"] = shlex.quote(f"-Dorg.lwjgl.glfw.libname={glfw_library}")
    exited = threading.Event()
    process = launch.launch_game(
        profile, "CubeonProbe", 2048, 854, 480, java, mc_version=VERSION, loader=loader,
        cfg=settings, status_cb=status, on_exit=lambda _: exited.set(),
    )
    try:
        print(f"Java PID {process.pid}, -XstartOnFirstThread: {'-XstartOnFirstThread' in process.args}")
        mod_names = sorted(jar.name for jar in (Path(process.game_dir) / "mods").glob("*.jar"))
        (output / "mods.txt").write_text("\n".join(mod_names), encoding="utf-8")
        if loader != "vanilla" and not any(name.startswith("cubeon-client-") for name in mod_names):
            raise RuntimeError(f"{loader} was launched without the Cubeon Client JAR")
        wait_for_menu(process, probe, output, seconds)
    except Exception:
        capture_hang(process, output, java)
        raise
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=8)
        if not exited.wait(8):
            print("Cubeon's game-exit worker did not finish before probe cleanup", file=sys.stderr)
        session_log = Path(paths.CUBEON_HOME) / f"game-{process.session_id}.log"
        if session_log.is_file():
            shutil.copyfile(session_log, output / "game.log")
        for crash in sorted(Path(process.game_dir).glob("crash-reports/*.txt"))[-2:]:
            shutil.copyfile(crash, output / crash.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Directory for captures and game logs")
    parser.add_argument("--loader", choices=("vanilla", "fabric", "quilt"), default="vanilla")
    parser.add_argument("--glfw-library", type=Path, help="Optional test-only GLFW library")
    parser.add_argument("--menu-timeout", type=float, default=150)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This probe requires a graphical macOS session")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    library = args.glfw_library.resolve(strict=True) if args.glfw_library else None
    with tempfile.TemporaryDirectory(prefix="cubeon-macos-game-") as temp:
        run(output, args.menu_timeout, Path(temp), args.loader, library)


if __name__ == "__main__":
    main()
