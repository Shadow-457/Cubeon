"""Exercise the shipped Linux setup artifact and compile Windows setup fixtures."""
import importlib.util
import os
from pathlib import Path
import random
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if "--native-windows" in sys.argv:
    os.environ["CUBEON_TEST_WINDOWS"] = "1"
    sys.argv.remove("--native-windows")

if "--wine" in sys.argv:
    os.environ["CUBEON_TEST_WINE"] = "1"
    sys.argv.remove("--wine")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("linux_installers", ROOT / "packaging/build_linux_installers.py")
builders = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builders)


class LauncherInstallers(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Linux installer test")
    def test_release_builder_emits_only_the_versioned_shell_setup(self):
        with tempfile.TemporaryDirectory(prefix="cubeon-release-setup-") as tmp:
            root = Path(tmp)
            (root / builders.release_asset_name("linux")).write_bytes(b"appimage fixture")
            with patch.object(builders, "DIST", root):
                builders.main()
            self.assertEqual({p.name for p in root.iterdir()}, {
                builders.release_asset_name("linux"), builders.release_asset_name("linux-setup")})

    @unittest.skipIf(os.name == "nt", "Linux installer test")
    def test_self_contained_setup_install_repair_and_damaged_download(self):
        with tempfile.TemporaryDirectory(prefix="cubeon-installers-") as tmp:
            root = Path(tmp)
            image = root / "source.AppImage"
            image.write_text('#!/bin/sh\nprintf "%s\\n%s\\n" "$CUBEON_APPIMAGE_PATH" "$1" > "$CUBEON_TEST_MARKER"\n')
            setup = root / "Cubeon-Setup.sh"
            builders.build_setup(image, ROOT / "assets/icon_256.png", setup)
            image.unlink()  # Only the downloaded setup file is needed.
            prefix = root / 'My Games "quoted" $cash %percent'
            data = root / "data"
            marker = root / "started"
            env = dict(os.environ, CUBEON_INSTALL_DIR=str(prefix), XDG_DATA_HOME=str(data),
                       CUBEON_TEST_MARKER=str(marker))
            installed = subprocess.run(["bash", str(setup)], env=env, capture_output=True, text=True)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            target = prefix / "Cubeon.AppImage"
            self.assertTrue(os.access(target, os.X_OK))
            desktop = data / "applications/cubeon.desktop"
            if shutil.which("desktop-file-validate"):
                checked = subprocess.run(["desktop-file-validate", str(desktop)], capture_output=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)
            subprocess.run([str(prefix / "cubeon"), "argument with spaces"], env=env, check=True)
            self.assertEqual(marker.read_text().splitlines(), [str(target), "argument with spaces"])
            if shutil.which("gio"):
                marker.unlink()
                launched = subprocess.run(["gio", "launch", str(desktop)], env=env,
                                          capture_output=True, text=True)
                self.assertEqual(launched.returncode, 0, launched.stderr)
                import time
                deadline = time.monotonic() + 2
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(marker.read_text().splitlines()[0], str(target))
            original = target.read_bytes()
            (prefix / "worlds.keep").write_text("worlds")
            target.write_bytes(b"older version")
            target.chmod(0o555)
            subprocess.run(["bash", str(setup)], env=env, check=True, capture_output=True)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(Path(str(target) + ".cubeon-previous").read_bytes(), b"older version")
            self.assertEqual((prefix / "worlds.keep").read_text(), "worlds")
            setup.write_bytes(setup.read_bytes()[:-15])
            damaged = subprocess.run(["bash", str(setup)], env=env, capture_output=True, text=True)
            self.assertNotEqual(damaged.returncode, 0)
            self.assertIn("incomplete or damaged", damaged.stderr)
            self.assertEqual(target.read_bytes(), original)

    def test_windows_installer_compiles(self):
        compiler = shutil.which("makensis")
        cached = Path.home() / ".cache/electron-builder/nsis/nsis-3.0.4.1"
        if not compiler and (cached / "linux/makensis").is_file():
            compiler = str(cached / "linux/makensis")
        if not compiler:
            self.skipTest("NSIS compiler unavailable")
        with tempfile.TemporaryDirectory(prefix="cubeon-nsis-") as tmp:
            root = Path(tmp)
            source = root / "payload"
            source.mkdir()
            (source / "Cubeon.exe").write_bytes(random.Random(7).randbytes(128 * 1024))
            (source / "_internal").mkdir()
            (source / "_internal/runtime.dll").write_bytes(random.Random(8).randbytes(4 * 1024 * 1024))
            env = dict(os.environ)
            if str(cached) in compiler:
                env["NSISDIR"] = str(cached)
            command = [compiler, "-V2", f"-DSOURCE_DIR={source}", f"-DOUTPUT_DIR={root}",
                       f"-DICON_FILE={ROOT / 'assets/icon.ico'}", "-DDISPLAY_VERSION=2.0.0",
                       "-DAPP_VERSION=2.0.0.0", str(ROOT / "packaging/Cubeon.nsi")]
            compiled = subprocess.run(command, capture_output=True, text=True, env=env)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            setup = root / "Cubeon-2.0.0-Windows-x64-Setup.exe"
            self.assertTrue(setup.is_file())
            block_tools = runpy.run_path(str(ROOT / "cubeon/update_blocks.py"))
            with setup.open("rb") as stream:
                local = block_tools["index"](stream)
            # Rebuild the real installer with changed launcher bytes and an
            # unchanged large runtime. Independent NSIS compression must keep
            # those runtime bytes reusable despite new headers and offsets.
            (source / "Cubeon.exe").write_bytes(random.Random(9).randbytes(140 * 1024))
            command[5:7] = ["-DDISPLAY_VERSION=2.0.1", "-DAPP_VERSION=2.0.1.0"]
            compiled = subprocess.run(command, capture_output=True, text=True, env=env)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            new_setup = root / "Cubeon-2.0.1-Windows-x64-Setup.exe"
            with new_setup.open("rb") as stream:
                new_blocks = [block for block, _data in block_tools["scan"](stream)]
            missing = sum(end - start + 1 for start, end in block_tools["ranges"](new_blocks, local))
            self.assertLess(missing, new_setup.stat().st_size // 4,
                            "Changing launcher code should reuse at least 75% of this setup")

    @unittest.skipUnless(os.environ.get("CUBEON_TEST_WINE") or os.environ.get("CUBEON_TEST_WINDOWS"),
                         "opt-in Windows/Wine installation smoke")
    def test_windows_install_upgrade_custom_directory_and_uninstall(self):
        cached = Path.home() / ".cache/electron-builder/nsis/nsis-3.0.4.1"
        compiler = shutil.which("makensis") or str(cached / "linux/makensis")
        with tempfile.TemporaryDirectory(prefix="cubeon-wine-install-") as tmp:
            root = Path(tmp)
            env = dict(os.environ, WINEPREFIX=str(root / "wine"), WINEDEBUG="-all", NSISDIR=str(cached),
                       WINEDLLOVERRIDES="mscoree,mshtml=")
            if os.name == "nt":
                env = dict(os.environ)
            def winpath(path):
                return str(path) if os.name == "nt" else "Z:" + str(path).replace("/", "\\")
            def command(*args):
                return list(args) if os.name == "nt" else ["wine", *args]
            source = root / "source"
            (source / "_internal").mkdir(parents=True)
            exe = source / "Cubeon.exe"
            exe.write_bytes(b"old executable")
            (source / "_internal/old.dll").write_bytes(b"old runtime")
            runtime = source / "_internal/runtime.dll"
            runtime.write_bytes(b"runtime v1")
            target = root / "Games with spaces" / "Cubeon"
            def wine(*args):
                result = subprocess.run(command(*args), env=env, capture_output=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout.decode(errors="replace")
            def build(version, script=ROOT / "packaging/Cubeon.nsi"):
                subprocess.run([compiler, "-V2", f"-DSOURCE_DIR={source}", f"-DOUTPUT_DIR={root}",
                                f"-DICON_FILE={ROOT / 'assets/icon.ico'}", f"-DDISPLAY_VERSION={version}",
                                f"-DAPP_VERSION={version}.0", str(script)],
                               env=env, check=True, capture_output=True)
                # Keep one fixture handoff path while checking versioned NSIS output.
                shutil.copy2(root / f"Cubeon-{version}-Windows-x64-Setup.exe", root / "Cubeon-Test-Setup.exe")
            build("2.0.0")
            setup = root / "Cubeon-Test-Setup.exe"
            win_target = winpath(target)
            win_setup = winpath(setup)
            def setup_command(arguments):
                # On Windows, passing a whole `cmd /c` program as a list
                # argument applies Python's C-runtime quote escaping, which
                # cmd does not understand. Invoke NSIS directly with its raw
                # /D tail, just like the production Start-Process helper.
                if os.name == 'nt':
                    return f'"{win_setup}" {arguments}'
                return command('cmd', '/c', f'start "" /wait "{win_setup}" {arguments}')
            def install(arguments):
                # Match Start-Process's raw argument string: NSIS /D is LAST
                # and unquoted, even when the directory contains spaces.
                result = subprocess.run(setup_command(arguments), env=env,
                                        capture_output=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            install("/S /D=" + win_target)
            self.assertTrue((target / "Cubeon.exe").is_file(),
                            f"Installer output: {list(root.rglob('Cubeon.exe'))}")
            self.assertEqual((target / "Cubeon.exe").read_bytes(), b"old executable")
            self.assertEqual((target / ".cubeon-update-base.exe").read_bytes(), setup.read_bytes())
            (target / "user-file.keep").write_text("keep me")
            # Build an intermediate release with a changed, added and removed
            # file. Skip it and install the latest release over 2.0.0 directly.
            runtime.write_bytes(b"runtime v2")
            (source / "_internal/old.dll").unlink()
            (source / "_internal/new.dll").write_bytes(b"new runtime")
            build("2.0.1")
            timestamp = exe.stat().st_mtime
            exe.write_bytes(b"new executable")
            os.utime(exe, (timestamp, timestamp))
            build("2.0.2")
            # No /D: the existing custom installation must be rediscovered.
            install("/S")
            self.assertEqual((target / "Cubeon.exe").read_bytes(), b"new executable")
            self.assertEqual((target / ".cubeon-update-base.exe").read_bytes(), setup.read_bytes())
            self.assertFalse((target / "_internal/old.dll").exists())
            self.assertEqual((target / "_internal/new.dll").read_bytes(), b"new runtime")
            self.assertEqual((target / "_internal/runtime.dll").read_bytes(), b"runtime v2")
            version = wine("reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\Cubeon",
                           "/v", "DisplayVersion")
            self.assertIn("2.0.2", version)
            # An incomplete installer must fail before replacing any program
            # files, leave the old launcher intact, and remove its stage.
            runtime = target / "_internal/new.dll"
            complete_runtime = source / "_internal"
            saved_runtime = root / "complete-runtime"
            complete_runtime.rename(saved_runtime)
            build("2.0.3")
            blocked = subprocess.run(setup_command('/S'),
                                     env=env, capture_output=True, timeout=30)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertEqual((target / "Cubeon.exe").read_bytes(), b"new executable")
            self.assertEqual(runtime.read_bytes(), b"new runtime")
            self.assertEqual({p.name for p in target.iterdir()},
                             {"Cubeon.exe", "_internal", "Uninstall Cubeon.exe", "user-file.keep",
                              "Cubeon-Setup.log", ".cubeon-update-base.exe"})
            saved_runtime.rename(complete_runtime)
            # Compile a small program with the actual MoveProgramEntry body.
            # Wine does not emulate Windows directory-handle locking faithfully;
            # a file handle does enforce the same native sharing-violation code.
            move_source = root / 'move-source.bin'
            move_target = root / 'move-target.bin'
            ready = root / 'lock-ready'
            locker_script, locker = root / 'locker.nsi', root / 'locker.exe'
            def start_lock(duration):
                ready.unlink(missing_ok=True)
                locker_script.write_text(r'''
Unicode True
Name "Cubeon installer lock fixture"
OutFile "LOCK_EXE"
RequestExecutionLevel user
SilentInstall silent
Section
  System::Call 'kernel32::CreateFileW(w "LOCK_TARGET", i 0x80000000, i 1, p 0, i 3, i 0, p 0) p.r0'
  IntCmp $0 -1 failed
  FileOpen $1 "LOCK_READY" "w"
  FileWrite $1 "ready"
  FileClose $1
  Sleep LOCK_MS
  System::Call 'kernel32::CloseHandle(p r0)'
  Goto done
failed:
  SetErrorLevel 7
done:
SectionEnd
'''.replace('LOCK_EXE', str(locker)).replace('LOCK_TARGET', winpath(move_source))
                    .replace('LOCK_READY', winpath(ready)).replace('LOCK_MS', str(duration)))
                subprocess.run([compiler, '-V2', str(locker_script)], env=env,
                               capture_output=True, check=True)
                process = subprocess.Popen(command(str(locker), '/S'), env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                # Always reap the helper, including on assertion failure.
                self.addCleanup(lambda: process.wait(timeout=15))
                deadline = time.monotonic() + 10
                while not ready.exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        break
                    time.sleep(.02)
                self.assertTrue(ready.exists(), f'Lock helper exit: {process.poll()}')
                return process
            original_script = (ROOT / 'packaging/Cubeon.nsi').read_text()
            move_body = original_script.split('Function MoveProgramEntry', 1)[1].split('FunctionEnd', 1)[0]
            mover_script, mover = root / 'mover.nsi', root / 'mover.exe'
            result_file = root / 'move-result.txt'
            mover_script.write_text(r'''
Unicode True
Name "Cubeon move fixture"
OutFile "MOVE_EXE"
RequestExecutionLevel user
SilentInstall silent
!include "LogicLib.nsh"
Var MoveSource
Var MoveTarget
Var MoveError
Var MoveAttempts
Function MoveProgramEntry
MOVE_BODY
FunctionEnd
Section
  StrCpy $MoveSource "MOVE_SOURCE"
  StrCpy $MoveTarget "MOVE_TARGET"
  Call MoveProgramEntry
  FileOpen $1 "RESULT_FILE" "w"
  FileWrite $1 "$MoveError"
  FileClose $1
  SetErrorLevel $MoveError
SectionEnd
'''.replace('MOVE_EXE', str(mover)).replace('MOVE_BODY', move_body)
                .replace('MOVE_SOURCE', winpath(move_source)).replace('MOVE_TARGET', winpath(move_target))
                .replace('RESULT_FILE', winpath(result_file)))
            subprocess.run([compiler, '-V2', str(mover_script)], env=env,
                           capture_output=True, check=True)
            for duration, expected in ((1200, 0), (8000, 32)):
                move_source.write_bytes(b'keep these bytes')
                move_target.unlink(missing_ok=True)
                lock = start_lock(duration)
                try:
                    result = subprocess.run(command(str(mover), '/S'), env=env,
                                            capture_output=True, timeout=30)
                finally:
                    lock.wait(timeout=15)
                self.assertEqual(result_file.read_text(), str(expected))
                self.assertEqual(result.returncode, expected)
                self.assertEqual((move_target if expected == 0 else move_source).read_bytes(),
                                 b'keep these bytes')
            # Force a late placement collision after old entries were backed up.
            # The real rollback must restore the old exe AND runtime and retain
            # unrelated user files, with phase/path/native-code diagnostics.
            collision_script = root / 'collision.nsi'
            collision_script.write_text(original_script.replace('place_internal:\n',
                'place_internal:\n  CreateDirectory "${APP_EXE}"\n', 1))
            build('2.0.3', collision_script)
            blocked = subprocess.run(setup_command('/S'),
                                     env=env, capture_output=True, timeout=30)
            self.assertNotEqual(blocked.returncode, 0)
            # This external collision also blocks exe restoration: all previous
            # bytes must remain in the recovery folder instead of being deleted.
            stages = list(target.glob('ns*.tmp'))
            self.assertEqual(len(stages), 1)
            self.assertEqual((stages[0] / 'previous.exe').read_bytes(), b'new executable')
            self.assertEqual((stages[0] / 'previous-internal/new.dll').read_bytes(), b'new runtime')
            log = (target / 'Cubeon-Setup.log').read_text()
            self.assertIn('place the new launcher', log)
            self.assertIn('Rollback error:', log)
            self.assertIn(win_target, log)
            (target / 'Cubeon.exe').rmdir()
            (stages[0] / 'previous.exe').replace(target / 'Cubeon.exe')
            (stages[0] / 'previous-internal').replace(target / '_internal')
            shutil.rmtree(stages[0])
            missing_script = root / 'missing.nsi'
            missing_script.write_text(original_script.replace('place_internal:\n',
                'place_internal:\n  Delete "$StageDir\\Cubeon.exe"\n', 1))
            build('2.0.3', missing_script)
            blocked = subprocess.run(setup_command('/S'),
                                     env=env, capture_output=True, timeout=30)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertEqual((target / 'Cubeon.exe').read_bytes(), b'new executable')
            self.assertEqual((target / '_internal/new.dll').read_bytes(), b'new runtime')
            self.assertEqual((target / 'user-file.keep').read_text(), 'keep me')
            self.assertFalse(list(target.glob('ns*.tmp')))
            self.assertIn('Windows error: 2', (target / 'Cubeon-Setup.log').read_text())
            build('2.0.2')
            # An interrupted setup can leave an empty runtime directory.
            empty_target = root / 'empty Cubeon'
            (empty_target / '_internal').mkdir(parents=True)
            install('/S /D=' + winpath(empty_target))
            self.assertEqual((empty_target / '_internal/new.dll').read_bytes(), b'new runtime')
            # An explicit /D must override a different registry installation.
            second = root / "second Cubeon"
            install("/S /D=" + winpath(second))
            self.assertTrue((second / "Cubeon.exe").is_file())
            # Synchronous NSIS uninstall test avoids its detached self-copy.
            if os.name == 'nt':
                result = subprocess.run(f'"{target / "Uninstall Cubeon.exe"}" /S _?={win_target}',
                                        env=env, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            else:
                wine(str(target / "Uninstall Cubeon.exe"), "/S", "_?=" + win_target)
            self.assertEqual((target / "user-file.keep").read_text(), "keep me")
            self.assertFalse((target / "Cubeon.exe").exists())
            self.assertFalse((target / "_internal").exists())
            self.assertFalse((target / ".cubeon-update-base.exe").exists())
            self.assertIn("second Cubeon", wine("reg", "query", r"HKCU\Software\Cubeon", "/v", "InstallDir"))
            # Release CI subsequently executes the native updater fixtures.
            # Leave no registered throwaway installation to make them skip.
            if os.name == 'nt':
                result = subprocess.run(f'"{second / "Uninstall Cubeon.exe"}" /S _?={winpath(second)}',
                                        env=env, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            else:
                wine(str(second / "Uninstall Cubeon.exe"), "/S", "_?=" + winpath(second))


if __name__ == "__main__":
    unittest.main()
