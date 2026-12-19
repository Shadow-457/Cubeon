"""Deterministic checks for the Minecraft screenshot gallery backend."""

import io
import os
import inspect
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _sandbox_home
_sandbox_home.isolate()

from PIL import Image

from cubeon import screenshot_gallery as gallery
from cubeon import desktop_runtime, paths, storage


def check(label, condition):
    print(("PASS " if condition else "FAIL ") + label)
    if not condition:
        raise SystemExit(1)


with tempfile.TemporaryDirectory(prefix="cubeon-screenshots-") as root:
    old_dir = gallery.SCREENSHOTS_DIR
    old_cache = gallery._RENDER_CACHE_DIR
    gallery.SCREENSHOTS_DIR = root
    gallery._RENDER_CACHE_DIR = os.path.join(root, "_renders")
    try:
        Image.new("RGB", (1600, 900), (30, 120, 60)).save(
            os.path.join(root, "latest.png"), "PNG")
        Image.new("RGB", (320, 200), (120, 60, 30)).save(
            os.path.join(root, "older.jpg"), "JPEG")
        os.utime(os.path.join(root, "latest.png"), (20, 20))
        os.utime(os.path.join(root, "older.jpg"), (10, 10))
        with open(os.path.join(root, "notes.txt"), "w") as fh:
            fh.write("not an image")

        items = gallery.list_screenshots()
        check("lists supported screenshots only", [x["filename"] for x in items]
              == ["latest.png", "older.jpg"])
        check("metadata includes dimensions", items[0]["width"] == 1600
              and items[0]["height"] == 900)
        thumb = gallery.image_bytes("latest.png", max_size=(320, 220))
        with Image.open(io.BytesIO(thumb)) as rendered:
            check("preview is a bounded PNG", rendered.size == (320, 180)
                  and rendered.format == "PNG")
        with patch.object(Image, "open", side_effect=AssertionError("reread original")):
            check("preview reuses cached PNG bytes",
                  gallery.image_bytes("latest.png", max_size=(320, 220)) == thumb)
        check("clipboard hand-off stays inside the screenshots folder",
              gallery.clipboard_path("latest.png")
              == os.path.join(root, "latest.png"))

        try:
            gallery.image_bytes("../notes.txt")
        except ValueError:
            safe = True
        else:
            safe = False
        check("path traversal is rejected", safe)

        gallery.delete_screenshot("older.jpg")
        check("delete removes the selected screenshot",
              not os.path.exists(os.path.join(root, "older.jpg")))
    finally:
        gallery.SCREENSHOTS_DIR = old_dir
        gallery._RENDER_CACHE_DIR = old_cache

print("7/7 passed")


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cubeon-folder-")
        self.addCleanup(self.temp.cleanup)
        self.folder = os.path.join(self.temp.name, "screenshots with spaces")
        self.process = Mock()
        self.process.wait.return_value = 0
        for replacement in (
            patch.object(gallery, "SCREENSHOTS_DIR", self.folder),
            patch.object(storage, "enabled", return_value=False),
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "frozen", False, create=True),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_windows_uses_shell_folder_association(self):
        with patch.object(sys, "platform", "win32"), \
             patch.object(os, "startfile", create=True) as startfile, \
             patch.object(desktop_runtime.subprocess, "Popen") as popen:
            self.assertEqual(gallery.open_screenshots_folder(), self.folder)
        startfile.assert_called_once_with(self.folder)
        popen.assert_not_called()
        self.assertTrue(os.path.isdir(self.folder))

    def test_unix_helpers_receive_whole_folder_path(self):
        for platform, helper in (("linux", "xdg-open"), ("darwin", "open")):
            with self.subTest(platform=platform), \
                 patch.object(sys, "platform", platform), \
                 patch.object(desktop_runtime.subprocess, "Popen", return_value=self.process) as popen:
                self.assertEqual(gallery.open_screenshots_folder(), self.folder)
                self.assertEqual(popen.call_args.args[0], [helper, self.folder])

    def test_active_instance_is_used_without_selection(self):
        with patch.object(storage, "enabled", return_value=True), \
             patch.object(paths, "active_game_dir", return_value=self.temp.name), \
             patch.object(desktop_runtime.subprocess, "Popen", return_value=self.process):
            self.assertEqual(gallery.open_screenshots_folder(),
                             os.path.join(self.temp.name, "screenshots"))

    def test_selected_capture_opens_its_own_instance(self):
        selected = os.path.join(self.temp.name, "other instance", "screenshots")
        os.makedirs(selected)
        Image.new("RGB", (3, 3)).save(os.path.join(selected, "same.png"))
        with patch.object(gallery, "_folders", return_value={"other": selected}), \
             patch.object(desktop_runtime.subprocess, "Popen", return_value=self.process) as popen:
            self.assertEqual(gallery.open_screenshots_folder("@other@same.png"), selected)
            self.assertEqual(popen.call_args.args[0][-1], selected)
            with self.assertRaises(ValueError):
                gallery.open_screenshots_folder("../outside.png")
            with self.assertRaises(FileNotFoundError):
                gallery.open_screenshots_folder("@other@missing.png")
            self.assertEqual(popen.call_count, 1)

    def test_helper_failure_reports_real_stderr(self):
        real_popen = desktop_runtime.subprocess.Popen

        def failing_helper(command, **kwargs):
            return real_popen([sys.executable, "-c",
                               "import sys; sys.stderr.write('File manager rejected folder'); sys.exit(4)"],
                              **kwargs)

        with patch.object(desktop_runtime.subprocess, "Popen", side_effect=failing_helper):
            with self.assertRaisesRegex(OSError, "File manager rejected folder"):
                gallery.open_screenshots_folder()

    def test_long_lived_manager_is_left_open(self):
        self.process.wait.side_effect = desktop_runtime.subprocess.TimeoutExpired("xdg-open", 10)
        with patch.object(desktop_runtime.subprocess, "Popen", return_value=self.process):
            self.assertEqual(gallery.open_screenshots_folder(), self.folder)
        self.process.kill.assert_not_called()
        self.process.terminate.assert_not_called()

    def test_frozen_linux_restores_system_libraries_without_mutating_launcher(self):
        for original in (None, "", "/system/lib"):
            with self.subTest(original=original), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(sys, "frozen", True, create=True), \
                 patch.object(desktop_runtime.subprocess, "Popen", return_value=self.process) as popen:
                os.environ["LD_LIBRARY_PATH"] = "/cubeon/bundled/lib"
                if original is not None:
                    os.environ["LD_LIBRARY_PATH_ORIG"] = original
                gallery.open_screenshots_folder()
                child_env = popen.call_args.kwargs["env"]
                self.assertEqual(child_env.get("LD_LIBRARY_PATH"), original)
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/cubeon/bundled/lib")

    def test_button_waits_off_ui_thread_and_displays_failures(self):
        from _fuzz_common import FakePage, walk
        from ui import screenshot_gallery as ui

        page = FakePage()
        root, refresh = ui.build_screenshot_gallery_tab(page)
        controls = list(walk(root))
        button = next(c for c in controls if c.data == "screenshot-folder")
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        scanned = threading.Event()
        ui_thread = threading.get_ident()

        def slow_failure(filename):
            self.assertNotEqual(threading.get_ident(), ui_thread)
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test release timed out")
            raise OSError("File manager rejected folder")

        def repaint(control):
            if getattr(control, "value", "") == "1 screenshot":
                scanned.set()

        with patch.object(ui.store, "list_screenshots", return_value=[{
            "filename": "@other@same.png", "name": "same", "date": "today",
            "width": 3, "height": 3, "bytes": 1,
        }]), patch.object(ui.store, "image_bytes", return_value=b"image"), \
             patch.object(ui.thread_safe_ui, "refresh", side_effect=repaint), \
             patch.object(ui.dialogs, "show_snack", side_effect=lambda *_: finished.set()) as snack, \
             patch.object(ui.store, "open_screenshots_folder", side_effect=slow_failure) as opener:
            refresh()
            self.assertTrue(scanned.wait(3))
            button.on_click(None)
            try:
                self.assertTrue(entered.wait(3))
                self.assertTrue(button.disabled)
                button.on_click(None)
                opener.assert_called_once_with("@other@same.png")
            finally:
                release.set()
            self.assertTrue(finished.wait(3))
            self.assertFalse(button.disabled)
            snack.assert_called_once_with(page, "Couldn't open folder: File manager rejected folder")
        self.assertEqual(page.update_calls, 0)


class RefreshTests(unittest.TestCase):
    def test_slow_scan_is_off_the_ui_thread_and_only_latest_request_paints(self):
        from _fuzz_common import FakePage
        from ui import screenshot_gallery as ui

        root, refresh = ui.build_screenshot_gallery_tab(FakePage())
        scans = inspect.getclosurevars(refresh).nonlocals["scans"]
        original_apply = scans.apply
        entered, release, done = (threading.Event() for _ in range(3))
        reader_threads, applied = [], []
        ui_thread = threading.get_ident()

        def read():
            reader_threads.append(threading.get_ident())
            if len(reader_threads) == 1:
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("test release timed out")
                return [{"stale": True}]
            return []

        def apply(items):
            applied.append(items)
            original_apply(items)
            done.set()

        with patch.object(ui.store, "list_screenshots", side_effect=read), \
             patch.object(ui.thread_safe_ui, "refresh"), \
             patch.object(scans, "apply", side_effect=apply):
            refresh()
            try:
                self.assertTrue(entered.wait(3))
                self.assertNotEqual(reader_threads[0], ui_thread)
                refresh()
            finally:
                release.set()
            self.assertTrue(done.wait(3))
            self.assertEqual(applied, [[]])

    def test_unchanged_inventory_retains_thumbnails_and_selection(self):
        from _fuzz_common import FakePage
        from ui import screenshot_gallery as ui

        root, refresh = ui.build_screenshot_gallery_tab(FakePage())
        scans = inspect.getclosurevars(refresh).nonlocals["scans"]
        values = inspect.getclosurevars(scans.apply).nonlocals
        render = inspect.getclosurevars(values["_render_list"]).nonlocals
        state, column = values["state"], render["thumb_column"]
        items = [{"filename": "one.png", "name": "one", "date": "today",
                  "width": 3, "height": 3, "bytes": 1}]
        with patch.object(ui.threading.Thread, "start") as start, \
             patch.object(ui.thread_safe_ui, "refresh"), ui.thread_safe_ui.TREE_LOCK:
            scans.apply(items)
            controls = tuple(column.controls)
            scans.apply(list(items))
            self.assertEqual(tuple(column.controls), controls)
            self.assertEqual(state["selected"], "one.png")
            start.assert_called_once()

    def test_scroll_discards_old_artwork_and_skips_outdated_work(self):
        from _fuzz_common import FakePage
        from ui import screenshot_gallery as ui

        page = FakePage()
        _, refresh = ui.build_screenshot_gallery_tab(page)
        scans = inspect.getclosurevars(refresh).nonlocals["scans"]
        values = inspect.getclosurevars(scans.apply).nonlocals
        render = inspect.getclosurevars(values["_render_list"]).nonlocals
        column, refs = render["thumb_column"], render["thumb_refs"]
        items = [
            {"filename": f"{index}.png", "name": str(index), "date": "today",
             "width": 640, "height": 360, "bytes": 100}
            for index in range(128)
        ]
        initial, entered, release, current = (threading.Event() for _ in range(4))
        readers = []
        viewport_rows = {f"{index}.png" for index in (*range(3), *range(95, 108))}

        def read(filename, *, max_size=(960, 640)):
            if max_size == (180, 112):
                readers.append(filename)
                if filename == "42.png":
                    entered.set()
                    release.wait(3)
            return filename.encode()

        def repaint(control):
            if refs.get("7.png", (None,))[0] is control and refs["7.png"][1].visible:
                initial.set()
            if all(refs[name][1].visible for name in viewport_rows):
                current.set()

        with patch.object(ui.store, "image_bytes", side_effect=read), \
             patch.object(ui.thread_safe_ui, "refresh", side_effect=repaint):
            with ui.thread_safe_ui.TREE_LOCK:
                scans.apply(items)
                self.assertEqual(readers, [])
                self.assertTrue(all(
                    ref[2].value == "?" and ref[2].visible and not ref[1].visible
                    for ref in refs.values()
                ))
                cards = tuple(column.controls)
            column.on_size_change(SimpleNamespace(width=211, height=204))
            self.assertTrue(initial.wait(3))
            column.on_scroll(SimpleNamespace(pixels=42 * 68))
            try:
                self.assertTrue(entered.wait(3))
                column.on_scroll(SimpleNamespace(pixels=100 * 68))
            finally:
                release.set()
            self.assertTrue(current.wait(3))
            with ui.thread_safe_ui.TREE_LOCK:
                self.assertEqual(tuple(column.controls), cards)
                self.assertEqual(values["state"]["selected"], "0.png")
                self.assertEqual({name for name, ref in refs.items() if ref[1].visible},
                                 viewport_rows)
                self.assertEqual(refs["0.png"][1].src, b"0.png")
                self.assertFalse(refs["0.png"][2].visible)
                self.assertEqual(refs["7.png"][1].src, "icon.svg")
                self.assertTrue(refs["7.png"][2].visible)
                self.assertEqual(refs["7.png"][2].value, "?")
                self.assertEqual(refs["42.png"][1].src, "icon.svg")
                self.assertTrue(refs["42.png"][2].visible)
        self.assertEqual(readers, [f"{index}.png" for index in range(8)] + ["42.png"]
                         + [f"{index}.png" for index in (*range(100, 108), *range(95, 100))])
        self.assertEqual(page.update_calls, 0)

    def test_live_ui_loop_paces_thumbnails_one_by_one_and_tab_defers_scan(self):
        from _fuzz_common import FakePage
        from ui import screenshot_gallery as ui

        page = FakePage()
        _, refresh = ui.build_screenshot_gallery_tab(page)
        scans = inspect.getclosurevars(refresh).nonlocals["scans"]
        values = inspect.getclosurevars(scans.apply).nonlocals
        render = inspect.getclosurevars(values["_render_list"]).nonlocals
        column, refs = render["thumb_column"], render["thumb_refs"]
        items = [
            {"filename": f"{index}.png", "name": str(index), "date": "today",
             "width": 640, "height": 360, "bytes": 100}
            for index in range(3)
        ]
        done = threading.Event()
        sleeps = []

        def repaint(control):
            if all(refs[f"{i}.png"][1].visible for i in range(3)):
                done.set()

        with patch.object(ui.store, "image_bytes", side_effect=lambda f, **_: f.encode()), \
             patch.object(ui.thread_safe_ui, "refresh", side_effect=repaint), \
             patch.object(ui.thread_safe_ui, "has_ui_loop", return_value=True), \
             patch.object(ui.time, "sleep", side_effect=sleeps.append):
            with ui.thread_safe_ui.TREE_LOCK:
                scans.apply(items)
            column.on_size_change(SimpleNamespace(width=211, height=204))
            self.assertTrue(done.wait(3))
        self.assertEqual(len(sleeps), 3)

        main_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
        )
        with open(main_path, encoding="utf-8") as fh:
            main_src = fh.read()
        self.assertIn("initial_scan=False", main_src)
        self.assertNotIn("initial_scan=True", main_src)


class RenderTests(unittest.TestCase):
    def test_cached_render_respects_exif_rotation_and_transparency(self):
        with tempfile.TemporaryDirectory(prefix="cubeon-screenshot-render-") as root, \
             patch.object(gallery, "SCREENSHOTS_DIR", root), \
             patch.object(gallery, "_RENDER_CACHE_DIR", os.path.join(root, "renders")):
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (120, 60), "red").save(
                os.path.join(root, "rotated.jpg"), exif=exif)
            Image.new("RGB", (120, 60), "red").save(
                os.path.join(root, "transparent.png"), transparency=(255, 0, 0))
            with Image.open(io.BytesIO(gallery.image_bytes("rotated.jpg", max_size=(80, 60)))) as rendered:
                self.assertEqual(rendered.size, (30, 60))
                self.assertIsNone(rendered.getexif().get(274))
            with Image.open(io.BytesIO(gallery.image_bytes("transparent.png"))) as rendered:
                self.assertEqual(rendered.mode, "RGBA")
                self.assertEqual(rendered.getpixel((0, 0))[3], 0)


if __name__ == "__main__":
    unittest.main()
