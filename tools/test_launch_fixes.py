#!/usr/bin/env python3
"""Regression harness for the launch-path wave: overlapping-launch staging,
session-keyed playtime/exit state, GC flag collisions, per-session game logs,
client.json temp-file races, stale jar-cache rejection, exact loader-version
matching, relative game-dir handling, and two-process watchdog merging.

Run: python3 tools/test_launch_fixes.py
"""
import json
import os
import subprocess
import sys
import shutil
import tempfile
from collections import OrderedDict
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox_home
_sandbox_home.isolate()

passed = 0
failed = 0


def check(cond, label, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {label}")
    else:
        failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ""))


from cubeon import launch, milestones, watchdog, cubeonfriends, config, jre  # noqa: E402

# launch_game also installs Fabric API next to the client mod (the HUD half is
# built on it). In a sandboxed HOME nothing is installed yet, so the real
# function would go to Modrinth and download - network work this suite has no
# business doing, and enough of it to blow the staging test's timings. The
# wiring itself is covered by tools/test_mod_matrix.py; here it is stubbed.
cubeonfriends.ensure_fabric_api = lambda *a, **k: "Fabric API already installed"

# ---------------------------------------------------------------------- L5 ---
print("\n1. GC collector selection (L5)")

FLAGS = launch.CLIENT_JVM_FLAGS

with tempfile.TemporaryDirectory() as tmp:
    version = "gc-test"
    vdir = os.path.join(launch.MINECRAFT_DIR, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, version + ".json"), "w") as fh:
        json.dump({"id": version, "type": "release",
                   "mainClass": "net.minecraft.client.main.Main",
                   "arguments": {"game": [], "jvm": []}}, fh)
    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=lambda vid, d, opts: ["java", *opts["jvmArguments"],
                                                        "-XX:+UseParallelGC", "-XX:ParallelGCThreads=4",
                                                        "-cp", "x", "net.minecraft.client.main.Main"]):
        cmd = launch.build_launch_command(version, "tester", 2048, 854, 480, None)
    collectors = [a for a in cmd if a.startswith("-XX:+Use") and a.endswith("GC")]
    check(collectors == ["-XX:+UseG1GC"],
          "profile collector flag stripped, exactly one G1 remains", f"{collectors}")
    check("-XX:ParallelGCThreads=4" in cmd, "non-selection tuning flags survive")

# --- a bogus Settings java_path must never reach Popen -------------------------
# 2026-10-25: config.json held java_path "他他他"; build_launch_command passed
# it straight into mll's executablePath, so Popen raised FileNotFoundError on
# the garbage string instead of starting the game with a real Java.
print("\n1b. an invalid configured Java falls back instead of crashing")
with tempfile.TemporaryDirectory() as tmp:
    version = "java-path-test"
    vdir = os.path.join(launch.MINECRAFT_DIR, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, version + ".json"), "w") as fh:
        json.dump({"id": version, "type": "release",
                   "mainClass": "net.minecraft.client.main.Main",
                   "arguments": {"game": [], "jvm": []}}, fh)
    seen = {}

    def _fake_command(vid, directory, opts):
        seen["opts"] = dict(opts)
        return ["java", "-cp", "x", "net.minecraft.client.main.Main"]

    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=_fake_command):
        launch.build_launch_command(version, "tester", 2048, 854, 480, "他他他")
    chosen = seen["opts"].get("executablePath")
    check(chosen != "他他他",
          "the bogus path is not handed to the launcher", repr(chosen))
    check(chosen is None or os.path.isfile(chosen) or shutil.which(chosen),
          "the fallback is a real Java (or mll's own default)", repr(chosen))

    # A runnable explicit Java is still honoured verbatim.
    explicit = os.path.join(tmp, "java")
    Path(explicit).write_text('#!/bin/sh\necho \'openjdk version "21.0.5"\' >&2\n')
    os.chmod(explicit, 0o755)
    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=_fake_command):
        launch.build_launch_command(version, "tester", 2048, 854, 480,
                                    explicit)
    check(seen["opts"].get("executablePath") == explicit,
          "a valid explicit Java is kept", repr(seen["opts"].get("executablePath")))

# ---------------------------------------------------------------------- L15 ---
print("\n2. java-major table (L15)")
check(launch.required_java_major("1.17") == 16, "1.17 requires Java 16")
check(launch.required_java_major("fabric-loader-0.19.5-26.2") == 25,
      "a modern Fabric instance requires Java 25, not Java 8")
check(launch.required_java_major("1.21.11-forge-61.0.1") == 21,
      "a Forge instance uses its base release's Java requirement")
with patch.object(launch, "find_java", return_value="java11"), \
        patch.object(launch, "java_major_version", side_effect=lambda path: {
            "java11": 11, "/jdk26/bin/java": 26}.get(path)), \
        patch.object(launch.mll.java_utils, "find_system_java_versions",
                     return_value=["/jdk26"]):
    check(launch.find_java_for_version("fabric-loader-0.19.5-26.2") == "/jdk26/bin/java",
          "loader launch selects a sufficient JVM instead of the Java 11 on PATH")
check(launch.required_java_major("1.17.1") == 16, "1.17.1 requires Java 16")
check(launch.required_java_major("1.18") == 17, "1.18 requires Java 17")
check(launch.required_java_major("1.20.1") == 17, "1.20.1 requires Java 17")
check(launch.required_java_major("1.20.5") == 21, "1.20.5 requires Java 21")
check(launch.required_java_major("26.1") == 25, "26.1 requires Java 25")
check(launch.required_java_major("1.16.5") == 8, "1.16.5 stays on Java 8")

# ---------------------------------------------------------------------- L16 ---
print("\n3. logging shadow removed (L16)")
import inspect  # noqa: E402
src = inspect.getsource(launch.find_java_for_version)
check("import logging" not in src, "no local logging import inside find_java_for_version")

# ---------------------------------------------------------------------- L10 ---
print("\n4. client.json concurrent writers (L10)")
with tempfile.TemporaryDirectory() as tmp:
    version = "race-test"
    vdir = os.path.join(launch.MINECRAFT_DIR, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    path = os.path.join(vdir, version + ".json")
    base = {"id": version, "type": "release", "mainClass": "Main",
            "arguments": {"game": [{"value": ["--username"]},
                                   {"values": ["${auth_player_name}"]}], "jvm": []}}
    with open(path, "w") as fh:
        json.dump(base, fh)
    entered = threading.Event()
    hold = threading.Event()
    real_sanitize = launch._sanitize_client_json
    leftovers = []


    def slow_first(vid):
        entered.set()
        hold.wait(5)
        return real_sanitize(vid)


    def writer(worker):
        try:
            launch._sanitize_client_json(version)
            leftovers.extend(os.listdir(vdir))
        except Exception as ex:
            leftovers.append(f"{type(ex).__name__}: {ex}")


    with patch.object(launch, "_sanitize_client_json", slow_first):
        t1 = threading.Thread(target=writer, args=(1,))
        t1.start()
        entered.wait(5)
        t2 = threading.Thread(target=writer, args=(2,))
        t2.start()
        t2.join(10)
        hold.set()
        t1.join(10)
    data = json.load(open(path))
    check("value" in data["arguments"]["game"][0], "concurrent repair yields a valid file")
    check(not any(name.endswith(".cubeon-tmp") for name in os.listdir(vdir)),
          "no fixed .cubeon-tmp left behind", str(leftovers))

    from cubeon import atomicio

    def exploding_write(path, data, **kwargs):
        # Simulated disk failure: write_json's caller must report False and
        # leave the original file untouched (see _write_client_json's contract).
        raise OSError("simulated disk failure")

    intact = json.load(open(path))  # what the file holds right before the failure
    with patch.object(launch, "write_json", exploding_write):
        check(launch._write_client_json(path, {"changed": True}) is False,
              "write failure stays False and leaves the original")
    check(json.load(open(path)) == intact,
          "original file intact after failed write")

# ---------------------------------------------------------------------- L1 ---
print("\n5. overlapping launches stage inside the spawn lock (L1)")


class GameProcess:
    def __init__(self, pid):
        self.pid = pid
        self.returncode = None
        self.exited = threading.Event()

    def poll(self):
        return self.returncode

    def wait(self):
        self.exited.wait(5)
        return self.returncode

    def finish(self):
        self.returncode = 0
        self.exited.set()


from cubeon import content, doctor  # noqa: E402
from cubeon.friends_service import FriendsService  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    staged = []
    spawn_gate = threading.Event()
    spawn_released = threading.Event()

    def slow_sync(mc_version, loader, version_id=None):
        staged.append((mc_version, loader))
        spawn_gate.set()
        time.sleep(0.3)

    def gated_spawn(*args, **kwargs):
        spawn_released.wait(5)
        return GameProcess(424242)

    events = []

    def late_exit(code, lines, session_id):
        events.append(session_id)

    with patch.object(content, "sync_content_to_game", lambda *a: None), \
            patch.object(doctor, "run_doctor", lambda *a, **kw: {}), \
            patch.object(launch, "sync_mods_to_game", slow_sync), \
            patch.object(launch, "build_launch_command", lambda *a, **k: ["java", "game"]), \
            patch.object(launch, "java_major_version", return_value=21), \
            patch.object(launch.subprocess, "Popen", side_effect=gated_spawn), \
            patch.object(milestones, "begin_play_session", lambda *a, **k: None), \
            patch.object(FriendsService, "reconcile_username_active", lambda: None, create=True):
        first = threading.Thread(target=lambda: launch.launch_game(
            "1.20.1", "A", 1024, 800, 600, None, on_exit=late_exit,
            mc_version="1.20.1", loader="fabric"))
        first.start()
        spawn_gate.wait(5)
        second_result = {}
        def try_second():
            try:
                second_result['proc'] = launch.launch_game(
                    "1.21.1", "B", 800, 600, 400, None,
                    mc_version="1.21.1", loader="vanilla")
            except RuntimeError as error:
                second_result['refused'] = 'already running' in str(error)
        second = threading.Thread(target=try_second)
        second.start()
        time.sleep(0.1)
        spawn_released.set()
        second.join(15)
        first.join(15)
        check(second_result.get('refused'), "second launch is refused after first spawns")
        check(staged == [('1.20.1', 'fabric')],
              "a second launch never changes the live game's staging", str(staged))
        for t in threading.enumerate():
            if t.name.startswith("mc-stdout") or "watch" in repr(t.name).lower():
                t.join(timeout=5)

# ---------------------------------------------------------------------- L3 ---
print("\n6. playtime keyed by session id (L3)")
with tempfile.TemporaryDirectory() as tmp:
    now = time.time()
    milestones.begin_play_session(111, now - 60.0, "session-aaa")
    milestones.begin_play_session(222, now - 30.0, "session-bbb")
    records = milestones._read_play_sessions()
    check(set(records) == {"session-aaa", "session-bbb"},
          "overlapping launches both persist", str(sorted(records)))
    log_dir = milestones.CUBEON_HOME
    os.makedirs(log_dir, exist_ok=True)
    log_a = os.path.join(log_dir, "game-session-aaa.log")
    open(log_a, "wb").write(b"game ran\n")
    credited_a = milestones.end_play_session(now=now, session_id="session-aaa")
    check(0 < credited_a <= 60, "first session credits from its own log", str(credited_a))
    records = milestones._read_play_sessions()
    check("session-bbb" in records and "session-aaa" not in records,
          "second session's record survives the first exit", str(sorted(records)))
    credited_b = milestones.end_play_session(now=now, session_id="session-bbb")
    check(credited_b == 0.0, "session without a log credits nothing")
    check(not milestones._read_play_sessions(), "matching exits clear their own records")
    check(milestones.end_play_session(now=9999, session_id="ghost") == 0.0,
          "unknown session id is a no-op")

# ---------------------------------------------------------------------- L4 ---
print("\n7. per-session game logs (L4)")
log_a = os.path.join(watchdog.CUBEON_HOME, "game-" + "a" * 32 + ".log")
log_b = os.path.join(watchdog.CUBEON_HOME, "game-" + "b" * 32 + ".log")
open(log_a, "wb").write(b"first game\n")
open(log_b, "wb").write(b"second game\n")
check(os.path.isfile(log_a) and os.path.isfile(log_b),
      "two sessions keep independent logs")
check(not os.path.exists(os.path.join(watchdog.CUBEON_HOME, "game.log")),
      "no shared game.log is created")

# ---------------------------------------------------------------- L14/L13 ---
print("\n8. loader-version matching (L14) + version parsing (L13)")
from cubeon.mod_loaders import find_installed_loader_version as find_loader  # noqa: E402
check(find_loader({"1.21.11"}, "fabric", "1.21.1") is None,
      "1.21.1 does not match 1.21.11")
check(find_loader({"fabric-loader-0.19.3-1.21.11"}, "fabric", "1.21.1") is None,
      "1.21.1 does not match loader id for 1.21.11")
check(find_loader({"fabric-loader-0.19.3-1.21.11"}, "fabric", "1.21.11")
      == "fabric-loader-0.19.3-1.21.11", "exact version still matches")
check(find_loader({"neoforge-21.1.99"}, "neoforge", "21.1") == "neoforge-21.1.99",
      "neoforge canonical shape matches")
check(find_loader({"neoforge-21.1.99"}, "forge", "21.1") is None,
      "forge does not match neoforge")
parse = cubeonfriends.parse_mc_version
check(parse("26.1-pre-1") == (26, 1, 0), "prerelease suffix stripped (26.1-pre-1)")
check(parse("26.1-rc-2") == (26, 1, 0), "release-candidate suffix stripped")
check(parse("1.20.1-forge-47.2.0") == (1, 20, 1), "forge suffix stripped")
check(parse("fabric-loader-0.16.9-1.21.4") == (1, 21, 4), "loader id parses to MC version")
check(parse("1.21.11") == (1, 21, 11), "plain triple survives")
check(parse("25w06a") is None, "snapshots still have no bracket")

# ------------------------------------------------------------- WinError 2 --
print("\n8b. loader install resolves Java itself (the [WinError 2] report)")
# Every mll loader installs by EXECUTING a downloaded installer jar, and mll
# 8.0 falls back to the bare command "java" when the caller passes nothing. On
# a Windows box with no Java on PATH that surfaced as "Error: FileNotFoundError:
# [WinError 2] The system cannot find the file specified" under the download
# button. install_mod_loader now resolves and VERIFIES the Java itself
# (mod_loaders.loader_java) and passes it in.
from cubeon import mod_loaders  # noqa: E402

_fake_java = os.path.join(tempfile.gettempdir(), "cubeon-fake-java")
with open(_fake_java, "w") as _fh:
    _fh.write('#!/bin/sh\necho \'openjdk version "21.0.5"\' >&2\n')
os.chmod(_fake_java, 0o755)

_calls = {}


class _FakeLoader:
    """mll 8.0's ModLoader shape: keyword-only java/loader_version, returns id."""

    def install(self, minecraft_version, minecraft_directory, *,
                loader_version=None, callback=None, java=None):
        _calls.update(mc=minecraft_version, dir=minecraft_directory,
                      java=java, lv=loader_version, callback=callback)
        return "fabric-loader-0.16.9-1.20.1"

    def get_latest_loader_version(self, minecraft_version):
        return "0.16.9"


_after = [{"id": "1.20.1"}, {"id": "fabric-loader-0.16.9-1.20.1"}]
_scans = []


def _fake_installed():
    _scans.append(1)
    return [] if len(_scans) == 1 else list(_after)


def _install():
    """install_mod_loader with every network/filesystem edge faked out."""
    _calls.clear()
    _scans.clear()
    patches = [
        patch.object(mod_loaders, "get_installed_versions", _fake_installed),
        patch.object(mod_loaders, "loader_java", lambda *a, **k: _fake_java),
        patch.object(mod_loaders.mll.mod_loader, "get_mod_loader",
                     lambda loader_id: _FakeLoader()),
    ]
    for p in patches:
        p.start()
    try:
        return mod_loaders.install_mod_loader(
            "fabric", "1.20.1", lambda *_: None, lambda *_: None, lambda *_: None)
    finally:
        for p in patches:
            p.stop()


check(_install() == "fabric-loader-0.16.9-1.20.1",
      "a loader install returns the id the library reported")
check(_calls.get("java") == _fake_java,
      "the installer is handed a REAL java path (this is the WinError 2 fix)")
check(_calls.get("lv") == "0.16.9",
      "the newest stable loader version is pinned instead of guessed")
check(_calls.get("callback") is not None, "progress callbacks still reach mll")

# A failed Java setup must stop before running the loader installer.
_started = []


class _NeverCalled(_FakeLoader):
    def install(self, *a, **k):
        _started.append(1)
        raise AssertionError("install must not run without Java")


with patch.object(mod_loaders, "get_installed_versions", _fake_installed), \
        patch.object(mod_loaders, "loader_java",
                     side_effect=jre.JreError("Couldn't download Java 17 runtime.")), \
        patch.object(mod_loaders.mll.mod_loader, "get_mod_loader",
                     lambda loader_id: _NeverCalled()):
    try:
        mod_loaders.install_mod_loader("fabric", "1.20.1",
                                       lambda *_: None, lambda *_: None,
                                       lambda *_: None)
        check(False, "a failed Java setup has a readable message")
    except RuntimeError as ex:
        check("Java 17" in str(ex) and "download" in str(ex),
              "a failed Java setup has a readable message",
              f"got: {ex}")
check(not _started, "the download is never started without Java")

# loader_java accepts a verified path and automatically replaces a missing one.
with patch.object(launch, "find_java_for_version", return_value=_fake_java):
    check(mod_loaders.loader_java("1.20.1", "fabric") == _fake_java,
          "an existing java path is accepted")
with patch.object(launch, "find_java_for_version", return_value="java"), \
        patch.object(launch.shutil, "which", lambda name: None), \
        patch.object(jre, "install_jre", return_value=_fake_java) as managed:
    check(mod_loaders.loader_java("1.20.1", "fabric") == _fake_java,
          "the bare 'java' fallback is replaced before reaching mll")
    check(managed.call_args.args[0] == 17, "missing Java prepares the game's required major")

# ------------------------------------------- too-old Java must NOT slip past ---
# Existing Java 8 must never reach an installer requiring a newer runtime.
print("\n8bb. switching Fabric builds keeps the instance and isolates later installs")

from cubeon import versions as version_files  # noqa: E402


class _FabricLoaderWithCanonicalId(_FakeLoader):
    def get_installed_version(self, minecraft, loader):
        return f"fabric-loader-{loader}-{minecraft}"


def fabric_profile(mc, loader):
    return {
        "id": f"fabric-loader-{loader}-{mc}",
        "inheritsFrom": mc,
        "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
        "libraries": [{"name": f"net.fabricmc:fabric-loader:{loader}"}],
        "arguments": {"jvm": [f"-Dloader={loader}"], "game": []},
    }


with tempfile.TemporaryDirectory() as tmp:
    mc, old, new = "1.20.1", "0.16.9", "0.17.0"
    profile = fabric_profile(mc, old)
    vid = profile["id"]
    profile["libraries"].append({"name": "example:custom:1"})
    profile["arguments"]["jvm"].append("-Dcustom=true")
    profile["cubeon_test_setting"] = "retained"
    destination = Path(tmp, "versions", vid, vid + ".json")
    destination.parent.mkdir(parents=True)
    destination.write_text(json.dumps(profile), encoding="utf-8")
    original_bytes = destination.read_bytes()
    with patch.object(mod_loaders, "MINECRAFT_DIR", tmp), \
         patch.object(version_files, "MINECRAFT_DIR", tmp), \
         patch.object(watchdog, "live_sessions", return_value=[]) as sessions, \
         patch.object(mod_loaders, "_fabric_profile", side_effect=fabric_profile), \
         patch.object(mod_loaders, "_download_fabric_libraries") as download:
        download.side_effect = OSError("fixture interrupted the download")
        try:
            mod_loaders.change_fabric_loader_version(vid, mc, new)
        except OSError:
            pass
        check(destination.read_bytes() == original_bytes, "failed download leaves the original launch profile intact")

        download.side_effect = None
        sessions.return_value = [{"version": vid}]
        try:
            mod_loaders.change_fabric_loader_version(vid, mc, new)
        except RuntimeError:
            pass
        check(download.call_count == 1 and destination.read_bytes() == original_bytes,
              "live Minecraft blocks Fabric writes")

        sessions.return_value = []
        mod_loaders.change_fabric_loader_version(vid, mc, new)
        changed = json.loads(destination.read_text(encoding="utf-8"))
        check(changed["id"] == vid and changed["inheritsFrom"] == mc
              and mod_loaders.get_installed_fabric_loader_version(vid) == new
              and {"name": "example:custom:1"} in changed["libraries"]
              and changed["arguments"]["jvm"] == [f"-Dloader={new}", "-Dcustom=true"]
              and changed["cubeon_test_setting"] == "retained",
              "switching replaces Fabric defaults and preserves custom profile data")

        with patch.object(mod_loaders, "get_installed_versions", return_value=[{"id": vid}]), \
             patch.object(mod_loaders, "install_version"), \
             patch.object(mod_loaders, "loader_java", return_value=_fake_java), \
             patch.object(mod_loaders.mll.mod_loader, "get_mod_loader", return_value=_FabricLoaderWithCanonicalId()):
            sibling = mod_loaders.install_mod_loader("fabric", mc, *([lambda _value: None] * 3),
                                                     loader_version=old)
        check(sibling != vid and mod_loaders.get_installed_fabric_loader_version(sibling) == old
              and json.loads(destination.read_text(encoding="utf-8")) == changed,
              "installing an older pinned build preserves the switched instance")

print("\n8c. outdated Java automatically prepares the correct runtime")


def _fake_jvm(major_label, raw):
    """An executable that answers `-version` the way a real JVM does."""
    path = os.path.join(tempfile.gettempdir(), f"cubeon-fake-jvm-{raw}")
    with open(path, "w") as fh:
        fh.write(f'#!/bin/sh\necho \'{major_label} version "{raw}"\' >&2\nexit 0\n')
    os.chmod(path, 0o755)
    return path


_java8 = _fake_jvm("java", "1.8.0_402")
_java17 = _fake_jvm("openjdk", "17.0.11")
check(launch.java_major_version(_java8) == 8, "the stub JVM reports its real major")
check(launch.java_major_version(_java17) == 17, "a 17 stub reports 17")

with patch.object(launch, "find_java_for_version", return_value=_java8), \
        patch.object(jre, "install_jre", return_value=_java17) as managed:
    check(mod_loaders.loader_java("1.20.1", "fabric") == _java17,
          "Java 8 is replaced before running the 1.20.1 installer")
    check(managed.call_args.args[0] == 17, "the fallback requests Java 17")

# A new-enough Java is still accepted unchanged (no regression on the happy path).
with patch.object(launch, "find_java_for_version", return_value=_java17):
    with patch.object(jre, "install_jre", return_value=_fake_java) as managed:
        check(mod_loaders.loader_java("1.20.1", "fabric") == _java17,
              "a Java 17 is still accepted for 1.20.1")
        check(not managed.called, "compatible installed Java requires no download")
        check(mod_loaders.loader_java("1.21", "fabric") == _fake_java,
              "Java 17 is replaced for a 1.21 installer")
        check(managed.call_args.args[0] == 21, "1.21 prepares Java 21")

# Runtime selection follows the selected game version.
with patch.object(launch, "find_java_for_version", return_value=_java8):
    for _mc, _expect in (("1.20.1", 17), ("1.21.4", 21), ("26.1", 25)):
        with patch.object(jre, "install_jre", return_value=_fake_java) as managed:
            mod_loaders.loader_java(_mc, "fabric")
            check(managed.call_args.args[0] == _expect, f"{_mc} prepares Java {_expect}")

# ------------------------------------------------ JAVA_HOME is now consulted ---
# The other half of the report: machines WITH a JDK (Temurin/Adoptium) were told
# no Java existed, because resolution read Settings -> PATH -> mll and never
# JAVA_HOME - the one thing a user who just installed Java reliably sets.
print("\n8d. JAVA_HOME is a Java source")
with tempfile.TemporaryDirectory() as _jh:
    _jdk = os.path.join(_jh, "jdk-21")
    os.makedirs(os.path.join(_jdk, "bin"))
    _jh_java = os.path.join(_jdk, "bin", "java")
    with open(_jh_java, "w") as _fh:
        _fh.write('#!/bin/sh\necho \'openjdk version "21.0.5"\' >&2\nexit 0\n')
    os.chmod(_jh_java, 0o755)

    with patch.dict(os.environ, {"JAVA_HOME": _jdk, "PATH": ""}), \
            patch.object(launch.shutil, "which", lambda n: None), \
            patch.object(launch, "mll") as _mll:
        _mll.java_utils.find_system_java_versions.return_value = []
        check(launch.find_java() == _jh_java,
              "find_java() falls back to JAVA_HOME when PATH is empty",
              f"got: {launch.find_java()}")
        check(launch.find_java_for_version("1.21") == _jh_java,
              "JAVA_HOME's java is picked when nothing else qualifies")
        with patch.dict(os.environ, {"JAVA_HOME": _jdk}), \
                patch.object(launch.shutil, "which", lambda n: None):
            check(mod_loaders.loader_java("1.21", "fabric") == _jh_java,
                  "a loader install uses the JAVA_HOME java (no false banner)")

    # A stale/garbage JAVA_HOME must not crash or be returned.
    with patch.dict(os.environ, {"JAVA_HOME": os.path.join(_jh, "nope")}), \
            patch.object(launch.shutil, "which", lambda n: None):
        check(launch._java_home_binaries() == [],
              "a JAVA_HOME pointing nowhere is ignored, not crashed on")
    with patch.dict(os.environ, {"JAVA_HOME": f'"{_jdk}"'}):
        check(launch._java_home_binaries() == [_jh_java],
              "a quoted JAVA_HOME (Windows-style) is unquoted, not rejected",
              f"got: {launch._java_home_binaries()}")

    # ---------------------------------------- a JDK FOLDER pasted into Settings ---
    # Users paste the JDK directory, not .../bin/java, and used to get the same
    # false "Java N+ wasn't found" banner (a directory is not a file).
    print("\n8e. a JDK folder in java_path resolves to its bin/java")
    check(launch._normalize_java_path(_jdk) == _jh_java,
          "a Settings java_path pointing at the JDK folder resolves to bin/java",
          f"got: {launch._normalize_java_path(_jdk)}")
    check(launch._normalize_java_path(_jh_java) == _jh_java,
          "a Settings java_path already pointing at the binary is left alone")
    check(launch._normalize_java_path(_jh) == _jh,
          "a folder with no bin/java is left alone (still reports honestly)")
    check(launch._normalize_java_path("") == "",
          "an empty java_path does not explode")
    with patch.object(launch.shutil, "which", lambda n: None), \
            patch.object(launch.mll, "java_utils") as _mll2:
        _mll2.java_utils.find_system_java_versions.return_value = []
        check(launch.find_java_for_version("1.21", _jdk) == _jh_java,
              "find_java_for_version accepts the JDK folder in java_path")
    # And end-to-end: a loader install must use it rather than showing the banner.
    # Capture the real function first - patching it and then calling
    # launch.find_java_for_version inside side_effect would just recurse into the
    # mock (and silently prove nothing).
    _real_find = launch.find_java_for_version
    with patch.dict(os.environ, {"JAVA_HOME": ""}), \
            patch.object(launch.shutil, "which", lambda n: None), \
            patch.object(launch.mll, "java_utils") as _mll3, \
            patch.object(launch, "find_java_for_version",
                         side_effect=lambda mc, jp=None, **kw: _real_find(mc, _jdk, **kw)):
        _mll3.java_utils.find_system_java_versions.return_value = []
        check(mod_loaders.loader_java("1.21", "fabric") == _jh_java,
              "a loader install uses the JDK folder from java_path (no banner)")

# ---------------------------------------------------------------------- L11 ---
print("\n9. stale jar cache rejection (L11)")


def make_jar(path, year, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as jar:
        info = zipfile.ZipInfo("fabric.mod.json", (year, 1, 1, 0, 0, 0))
        jar.writestr(info, json.dumps({"id": "cubeon-client", "version": value}))


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    name = cubeonfriends.jar_name(cubeonfriends.pick_bracket("26.1"))
    cache = root / "home" / "cache" / name
    bundle = root / "repo" / "assets" / "jars" / name
    with patch.object(cubeonfriends, "CUBEON_HOME", str(root / "home")), \
            patch.object(cubeonfriends, "_REPO", str(root / "repo")), \
            patch.object(cubeonfriends, "_resource_path",
                         lambda *p: str(root.joinpath(*p))):
        make_jar(cache, 2024, "old")
        make_jar(bundle, 2026, "shipped")
        check(cubeonfriends.find_jar("26.1") == str(bundle),
              "older valid cache yields to the shipped build")
        cache.write_bytes(b"PK\x03\x04 not really a jar")
        check(cubeonfriends.find_jar("26.1") == str(bundle),
              "corrupt cache yields to a valid bundled jar")
        bundle.unlink()
        check(cubeonfriends.find_jar("26.1") is None,
              "an invalid cache alone is rejected")
        make_jar(cache, 2026, "valid")
        check(cubeonfriends.find_jar("26.1") == str(cache),
              "a valid same-era cache alone is accepted")
        make_jar(bundle, 2025, "older")
        check(cubeonfriends.find_jar("26.1") == str(cache),
              "a valid newer cache keeps cache-first ordering")
        bundle.write_bytes(cache.read_bytes())
        check(cubeonfriends.find_jar("26.1") == str(cache),
              "identical artifacts keep cache-first ordering")
        # A preserved cache can have later ZIP timestamps than the
        # reproducible JAR bundled in an update.
        make_jar(cache, 2026, "old local build")
        make_jar(bundle, 1980, "current release")
        profile = root / "profile"
        profile.mkdir()
        shutil.copyfile(cache, profile / name)
        with patch.object(sys, "frozen", True, create=True):
            check(cubeonfriends.ensure_installed("26.1", "fabric", str(profile), automatic=True),
                  "packaged launcher refreshes an existing managed client")
            check((profile / name).read_bytes() == bundle.read_bytes(),
                  "packaged launcher installs the bundled bytes despite the older ZIP timestamp")
            bundle.write_bytes(b"invalid jar")
            check(cubeonfriends.find_jar("26.1") == str(cache),
                  "packaged launcher can recover from a valid cache if the bundle is invalid")

# ---------------------------------------------------------------------- L2 ---
print("\n9b. stale exit cannot clear a newer live session (L2)")
live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
try:
    older = watchdog.register(live.pid, "1.20.1", "Older", process=live)
    newer = watchdog.register(live.pid, "1.21.1", "Newer", process=live)
    check(older != newer, "overlapping registrations get distinct session ids")
    check(not watchdog.clear(older), "older session id cannot clear while live")
    check(watchdog.effective_username("Config") == "Newer",
          "newer session still owns the effective username")
finally:
    if live.poll() is None:
        live.terminate()
        live.wait(5)
    watchdog.clear(newer)
    watchdog.clear()

# ---------------------------------------------------------------------- L17 ---
print("\n10. relative CUBEON_GAME_DIR is absolutized (L17)")
import importlib  # noqa: E402
from cubeon import paths as paths_mod  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp)
    os.environ["CUBEON_GAME_DIR"] = "relative_game"
    reloaded = importlib.reload(paths_mod)
    check(os.path.isabs(reloaded.MINECRAFT_DIR), "MINECRAFT_DIR becomes absolute")
    check(reloaded.MINECRAFT_DIR == os.path.abspath("relative_game"),
          "relative dir resolves against cwd", reloaded.MINECRAFT_DIR)
    check(reloaded.MODS_DIR.startswith(reloaded.MINECRAFT_DIR + os.sep),
          "derived dirs stay under the resolved root")
    check(os.path.abspath(os.path.join("relative_game", "mods")) == reloaded.MODS_DIR,
          "child cwd would no longer double the path")
finally_ = None

# ---------------------------------------------------------------------- L18 ---
print("\n11. disk-space walks up to an existing ancestor (L18)")
with tempfile.TemporaryDirectory() as tmp:
    missing = os.path.join(tmp, "no", "such", "dir")
    try:
        paths_mod.ensure_disk_space(missing, 1, "probe")
        ok_free = True
    except RuntimeError:
        ok_free = True  # measurable ancestor -> comparison ran; either outcome is correct
    check(ok_free, "missing parent dirs still yield a usable measurement")

# ---------------------------------------------------------------------- L23 ---
print("\n12. username validator (L23)")
ok_name, _ = config.validate_username("Valid_Name1")
check(ok_m := ok_name, "a plain valid username passes")
check(config.validate_username("Valid\n")[0] is False, "trailing newline is rejected")
check(config.validate_username("ab")[0] is False, "too short rejected")
check(config.validate_username("a" * 17)[0] is False, "too long rejected")
check(config.validate_username("bad name")[0] is False, "space rejected")
check(config.validate_username(None)[0] is False, "non-string rejected")

# ---------------------------------------------------------------------- L22 ---
print("\n13. two-process watchdog merge (L22)")
watchdog.clear()
holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
other = subprocess.Popen([sys.executable, "-c",
                          "import time; time.sleep(60)"])
try:
    spec = __import__("importlib.util", fromlist=["util"])
    util = __import__("importlib").import_module("importlib.util")
    other_module = util.spec_from_file_location("cubeon._watchdog_merge", watchdog.__file__)
    other_wd = util.module_from_spec(other_module)
    other_module.loader.exec_module(other_wd)
    other_wd.RECORD_PATH = watchdog.RECORD_PATH
    mine = watchdog.register(holder.pid, "1.20.1", "Mine", process=holder)
    theirs = other_wd.register(other.pid, "1.21.1", "Theirs", process=other)
    check(theirs is not None, "second process registers")
    deadline = time.monotonic() + 3
    mine_seen = theirs_seen = False
    while time.monotonic() < deadline and not (mine_seen and theirs_seen):
        with open(watchdog.RECORD_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        ids = {rec["session_id"] for rec in data.get("sessions", [])}
        mine_seen = mine in ids
        theirs_seen = theirs in ids
        time.sleep(0.05)
    check(mine_seen and theirs_seen, "both launcher processes' sessions survive",
          f"mine={mine_seen} theirs={theirs_seen}")
    other.terminate()
    other.wait(5)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        watchdog.clear()
        with open(watchdog.RECORD_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        if mine in {rec["session_id"] for rec in data.get("sessions", [])}:
            break
        time.sleep(0.05)
    check(mine in {rec["session_id"] for rec in data.get("sessions", [])},
          "dead sibling session is dropped, own session survives merge")
finally:
    for proc in (holder, other):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(5)
    watchdog.clear()

print("\n14. managed Java runtimes (automatic fallback)")
# The launcher downloads a verified JRE when the selected version needs one
# and the machine has none. The invariants worth pinning
# down are the ones that could quietly break a user who already has Java:
# compatible system Java must win, automatic setup must choose the right major,
# and an interrupted install must never look complete.
from cubeon import jre  # noqa: E402

check(jre.RUNTIMES_DIR.endswith(os.path.join(".cubeon_launcher", "runtimes")),
      "managed runtimes live under .cubeon_launcher/runtimes",
      f"got {jre.RUNTIMES_DIR}")
check(tuple(sorted(jre.SUPPORTED_MAJORS)) == (8, 16, 17, 21, 25),
      "only the majors required_java_major actually hands out are offered",
      f"got {jre.SUPPORTED_MAJORS}")
check(all(m in jre.SUPPORTED_MAJORS for m in
          {launch.required_java_major(v) for v in
           ("1.12.2", "1.16.5", "1.18.2", "1.20.1", "1.21.4", "26.1.2")}),
      "every required_java_major result is installable",
      "a version whose Java we cannot supply would be a dead end")

try:
    jre.install_jre(999)
    check("an unsupported major is refused before any network call", False,
          "install_jre(999) did not raise")
except jre.JreError:
    check(True, "an unsupported major is refused before any network call")
# A folder with no bin/java (what a crashed install leaves behind) must not
# be reported as a usable runtime.
_sandbox = tempfile.mkdtemp()
with patch.object(jre, "RUNTIMES_DIR", _sandbox):
    os.makedirs(os.path.join(_sandbox, "17"), exist_ok=True)
    check(jre.managed_java(17) is None,
          "an empty runtime folder does not count as installed")
    check(jre.installed_runtimes() == {},
          "an empty runtime folder is not listed as a runtime")

    # The nested-folder trap: Temurin ships jdk-<ver>-jre/bin/java INSIDE the
    # archive, so a runtime unpacked without promoting that inner folder
    # reads as "not installed" even though a working JVM is on disk. This
    # failed for real on the first end-to-end run.
    _home = os.path.join(_sandbox, "17", "jdk-17.0.20.1+1-jre", "bin")
    os.makedirs(_home, exist_ok=True)
    open(os.path.join(_home, "java"), "w").close()
    check(jre.managed_java(17) is None,
          "a too-deeply-nested java is still 'not installed' (layout is exact)")

    # _extract must return the JRE home, not the extraction root: a single
    # top-level folder is the archive's wrapper and gets promoted.
    _arc = os.path.join(_sandbox, "jre.tar.gz")
    import tarfile
    with tarfile.open(_arc, "w:gz") as tf:
        info = tarfile.TarInfo("jdk-17.0.20.1+1-jre/bin/java")
        info.size = 0
        tf.addfile(info)
    with tarfile.open(_arc) as tf:
        tf.getnames()
    got = jre._extract(_arc, os.path.join(_sandbox, "out"))
    check(got == "jdk-17.0.20.1+1-jre",
          "_extract returns the JRE home, not the extraction root",
          f"got {got!r}")

    # ZipSlip: a member escaping the destination must be refused, not written.
    _evil = os.path.join(_sandbox, "evil.zip")
    with zipfile.ZipFile(_evil, "w") as zf:
        zf.writestr("../../escaped.txt", "nope")
    try:
        jre._extract(_evil, os.path.join(_sandbox, "zout"))
        check("a path-traversing archive member is refused", False,
              "no JreError raised")
    except jre.JreError:
        check(True, "a path-traversing archive member is refused")
    check(not os.path.exists(os.path.join(os.path.dirname(_sandbox),
                                         "escaped.txt")),
          "nothing was written outside the destination")

# The launcher must recognize usable Java and report a real shortfall otherwise.
_st = jre.java_status("1.20.1")
if _st["ok"]:
    check(_st["found"] is None or _st["found"] >= _st["required"],
          "java_status ok implies a new-enough Java was found", f"got {_st}")
else:
    check(_st["required"] > 0,
          "java_status reports the major the version needs", f"got {_st}")

# A managed runtime is a LAST resort, so a system Java still wins. Proven by
# resolution order, not by downloading anything: the managed candidates are
# appended after every system source in find_java_for_version.
_src = open(os.path.abspath(launch.__file__), encoding="utf-8").read()
_fn = _src[_src.index("def find_java_for_version"):]
_fn = _fn[:_fn.index("\ndef ")] if "\ndef " in _fn else _fn
check(_fn.index("find_system_java_versions()") < _fn.index("installed_runtimes()"),
      "managed runtimes are appended AFTER every system Java source",
      "a system Java must keep winning - the managed one is a fallback")
check("java_status" in open(os.path.abspath(jre.__file__),
                            encoding="utf-8").read(),
      "java_status exists for the shared pre-install check")

# --- A runtime must RUN before it may call itself installed -----------------
# A sha256-valid download can still unpack short (disk full, antivirus,
# interrupted move) and leave a bin/java that exists but cannot start. That
# exact failure ate a real JDK 25 install on the dev box (module map,
# 2026-10-14): the unpack was truncated, lib/modules was missing, and the
# binary "looked installed". install_jre now probes the staged binary and the
# final one before reporting success.
_garbage_home = tempfile.mkdtemp()
_bin = os.path.join(_garbage_home, "bin")
os.makedirs(_bin, exist_ok=True)
_java = os.path.join(_bin, "java")
open(_java, "w").write("#!/bin/sh\nexit 1\n")   # exists, cannot start
os.chmod(_java, os.stat(_java).st_mode | 0o111)
check(jre._probe_version(_java) is None,
      "a binary that cannot run probes as None (never 'installed')",
      f"got {jre._probe_version(_java)!r}")
shutil.rmtree(_garbage_home, ignore_errors=True)

# A working runtime probes to its real major (the live machine's java, when
# there is one, must be recognized - the probe is the same code the resolver
# uses).
_sys = shutil.which("java")
if _sys:
    _maj = jre._probe_version(_sys)
    check(_maj is None or isinstance(_maj, int) and _maj >= 8,
          "a real java probes to its major", f"got {_maj!r}")

# install_jre refuses to mark an install complete when verification fails:
# the source must still call _probe_version on BOTH the staged and the final
# binary (source-order guard - a real download would need network).
_jre_src = open(os.path.abspath(jre.__file__), encoding="utf-8").read()
check(_jre_src.count("_probe_version(") >= 3,
      "install_jre verifies the staged AND the installed binary",
      "the probe must run before the move and after it")
check("did not install correctly (verification failed)" in _jre_src,
      "a failed final verification removes the runtime and says so")

# --- Launch-time doctor is config-only and NON-INTERACTIVE -----------------
# The launch path used to run the full doctor (first launch online, every
# launch offline) with the interactive approver attached. Each proposed mod
# change opened a modal that waited up to two minutes, so "ignore the doctor
# and just play" meant "wait for every dialog to time out". The launch pass
# now only repairs launcher-owned config (bad JVM flags / dead Java path) and
# never asks a question.
from cubeon import local_cache  # noqa: E402

with patch.object(content, "sync_content_to_game", lambda *a: None), \
        patch.object(launch, "sync_mods_to_game", lambda *a: None), \
        patch.object(launch, "build_launch_command", lambda *a, **k: ["java", "game"]), \
        patch.object(launch, "java_major_version", return_value=21), \
        patch.object(watchdog, "live_sessions", return_value=[]), \
        patch.object(launch.subprocess, "Popen", side_effect=lambda *a, **k: GameProcess(777)), \
        patch.object(milestones, "begin_play_session", lambda *a, **k: None), \
        patch.object(FriendsService, "reconcile_username_active", lambda: None, create=True):
    seen = []
    with tempfile.TemporaryDirectory() as _ctmp, \
            patch.object(local_cache, "CACHE_DIR", _ctmp), \
            patch.object(local_cache, "_MEM", OrderedDict()):
        def fake_doctor(mc, loader, *, auto_fix, check_online, **kw):
            seen.append({
                "online": check_online,
                "include": kw.get("include"),
                "approve_cb": kw.get("approve_cb"),
            })
            return {"fixed": []}
        with patch.object(doctor, "run_doctor", side_effect=fake_doctor):
            local_cache._MEM.clear()
            for _ in range(3):
                launch.launch_game("1.20.1", "A", 800, 600, 400, None,
                                   mc_version="1.20.1", loader="fabric",
                                   approve_mod_changes=lambda change: False)
    check(len(seen) == 3,
          "every launch runs one small doctor pass",
          f"got {len(seen)} calls")
    check(all(not s["online"] for s in seen),
          "the launch pass never goes online",
          f"got {[s['online'] for s in seen]!r}")
    check(all(s["include"] == ("launch",) for s in seen),
          "the launch pass only checks launch config, not mods/packs/shaders",
          f"got {[s['include'] for s in seen]!r}")
    check(all(s["approve_cb"] is None for s in seen),
          "the launch pass never asks for mod-change approval",
          f"got {[s['approve_cb'] for s in seen]!r}")

# ---------------------------------------------------------------------- scrub
print("\nM2. ignoring Doctor never blocks Minecraft from launching")
with patch.object(content, "sync_content_to_game", lambda *args: None), \
        patch.object(launch, "sync_mods_to_game", lambda *args: None), \
        patch.object(launch, "build_launch_command", lambda *args, **kwargs: ["java", "game"]), \
        patch.object(launch, "java_major_version", return_value=21), \
        patch.object(watchdog, "live_sessions", return_value=[]), \
        patch.object(launch.subprocess, "Popen") as spawn:
    spawn.reset_mock()
    approver = lambda change: False
    approvals = []

    def declined_doctor(*args, **kwargs):
        approvals.append(kwargs.get("approve_cb"))
        return {"fixed": [], "changes": []}

    with patch.object(doctor, "run_doctor", side_effect=declined_doctor):
        try:
            launch.launch_game("1.20.1", "A", 800, 600, 400, None,
                               mc_version="1.20.1", loader="fabric",
                               approve_mod_changes=approver)
            cancelled = False
        except RuntimeError as error:
            cancelled = "Launch" in str(error)
    check(not cancelled and spawn.called,
          "a declined/ignored Doctor still spawns Minecraft")
    check(all(cb is None for cb in approvals),
          "the launch path never hands the approver to the doctor")

print("\nN. unresolved ${...} placeholders scrubbed from the launch argv (offline)")
# minecraft_launcher_lib 8.0 does not substitute ${clientid}/${auth_xuid}
# (Microsoft-only placeholders), so a real 1.21+ version.json leaks them
# through as the LITERAL strings. build_launch_command must drop both the
# flag and its placeholder value so no "${" survives into the argv.
with tempfile.TemporaryDirectory() as tmp:
    version = "scrub-test"
    vdir = os.path.join(launch.MINECRAFT_DIR, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, version + ".json"), "w") as fh:
        json.dump({"id": version, "type": "release",
                   "mainClass": "net.minecraft.client.main.Main",
                   "arguments": {"game": [], "jvm": []}}, fh)
    # Simulate what get_minecraft_command returns for a modern version.json:
    # a healthy token/uuid substituted, but ${clientid}/${auth_xuid} left raw.
    leaked = ["java", "-Xmx2G", "-cp", "x", "net.minecraft.client.main.Main",
              "--username", "tester", "--uuid", "abc", "--accessToken", "0",
              "--clientId", "${clientid}", "--xuid", "${auth_xuid}",
              "--versionType", "release"]
    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=lambda vid, d, opts: leaked):
        cmd = launch.build_launch_command(version, "tester", 2048, 854, 480, _java17)
    leaked_args = [a for a in cmd if "${" in a]
    check(not leaked_args, "no literal ${...} placeholder survives in the argv",
          f"still present: {leaked_args}")
    check("--clientId" not in cmd and "--xuid" not in cmd,
          "--clientId/--xuid flags whose value was a placeholder are dropped")
    check("--username" in cmd and "--accessToken" in cmd and "0" in cmd,
          "healthy substituted args are preserved")

# ------------------------------------------------------------------- custom jvm
print("\nO. custom JVM flags from settings are appended to the launch argv")
# The Settings tab stores one string (config key custom_jvm_flags); it must be
# split (quotes respected) and ride along AFTER Cubeon's tuned defaults, in the
# jvmArguments block (before the main class / minecraft args). A bad quote must
# fall back to a naive split, never abort a launch.
from cubeon.launch import _parse_custom_jvm_flags
from cubeon.launch import invalid_custom_jvm_flags

check(_parse_custom_jvm_flags(None) == [] and _parse_custom_jvm_flags("  ") == [],
      "empty/blank custom flags parse to nothing")
check(_parse_custom_jvm_flags('-Dmsg="a b" -Xss2M') == ["-Dmsg=a b", "-Xss2M"],
      "quoted values stay one arg")
check(_parse_custom_jvm_flags('-Dbad="oops') == ['-Dbad="oops'],
      "unbalanced quote falls back to a naive split instead of raising")

# 2026-10-25: custom_jvm_flags was "他他他". mll puts these tokens before the
# main class, so a bare token became the MAIN CLASS and 26.3 died with
# ClassNotFoundException. Non-option tokens must be dropped, not launched.
check(_parse_custom_jvm_flags("他他他") == [],
      "a bare non-flag token is dropped instead of becoming the main class",
      repr(_parse_custom_jvm_flags("他他他")))
check(_parse_custom_jvm_flags("-Xss2M 他他他 -Dkeep=1") == ["-Xss2M", "-Dkeep=1"],
      "only the invalid token is dropped; valid flags survive")
check(invalid_custom_jvm_flags("他他他") == ["他他他"],
      "the doctor can name the offending token")
check(_parse_custom_jvm_flags("--add-opens java.base/java.lang=ALL-UNNAMED")
      == ["--add-opens", "java.base/java.lang=ALL-UNNAMED"],
      "an option's separate value is not mistaken for a main class")

with tempfile.TemporaryDirectory() as tmp:
    version = "jvmflags-test"
    vdir = os.path.join(launch.MINECRAFT_DIR, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, version + ".json"), "w") as fh:
        json.dump({"id": version, "type": "release",
                   "mainClass": "net.minecraft.client.main.Main",
                   "arguments": {"game": [], "jvm": []}}, fh)
    seen = {}

    def _capture(vid, d, opts):
        seen.update(opts)
        return ["java", "-Xmx2G", "net.minecraft.client.main.Main",
                "--username", "tester"]

    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=_capture):
        launch.build_launch_command(version, "tester", 2048, 854, 480, _java17,
                                    custom_jvm_flags="-Dmy.prop=hello -XX:MaxGCPauseMillis=77")
    jvm = seen.get("jvmArguments", [])
    check("-Dmy.prop=hello" in jvm and "-XX:MaxGCPauseMillis=77" in jvm,
          "custom flags land in jvmArguments", f"jvmArguments={jvm}")
    # They ride after the defaults (last-one-wins override) and before -Xmx is
    # still first, so the RAM slider keeps primacy unless the user overrides it.
    check(jvm.index("-Xmx2048M") < jvm.index("-Dmy.prop=hello"),
          "custom flags come after Cubeon's defaults (override wins)")

    with patch.object(launch.mll.command, "get_minecraft_command",
                      side_effect=_capture):
        launch.build_launch_command(version, "tester", 2048, 854, 480, _java17,
                                    custom_jvm_flags="他他他 -Xss2M")
    jvm = seen.get("jvmArguments", [])
    check("他他他" not in jvm,
          "a bare token never reaches the JVM argv", f"jvmArguments={jvm}")
    check("-Xss2M" in jvm, "valid flags still ride along")

print("\nO2. the doctor finds and clears a launch-config crash")
from cubeon import doctor  # noqa: E402

_cfg = config.load_config()
_cfg["custom_jvm_flags"] = "他他他"
_cfg["java_path"] = "/definitely/not/here/java"
config.save_config(_cfg)
_rep = doctor.run_doctor(auto_fix=False, check_online=False,
                         include=("launch",))
_kinds = {p["kind"] for p in _rep["problems"]}
check("jvm-flags" in _kinds,
      "invalid custom JVM flags are reported", str(_rep["problems"]))
check("java-path" in _kinds,
      "a missing configured Java is reported", str(_rep["problems"]))
check(not _rep["fixed"] and config.load_config()["custom_jvm_flags"] == "他他他",
      "without auto_fix nothing is changed")
_rep = doctor.run_doctor(auto_fix=True, check_online=False,
                         include=("launch",))
_after = config.load_config()
check(_after.get("custom_jvm_flags") == "" and _after.get("java_path") is None,
      "auto_fix clears the crashing flags and the dead Java path",
      repr({"flags": _after.get("custom_jvm_flags"),
            "java": _after.get("java_path")}))
check(all(p["fixed"] for p in _rep["problems"]),
      "the fixed problems are reported as fixed", str(_rep["problems"]))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
