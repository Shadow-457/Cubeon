"""Window-close race tests. --native also probes both installed Flet clients.

Native probes open a small window, close it automatically, capture diagnostics
under /tmp, and terminate only their own process group if a client lingers.
"""
import asyncio
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cubeon.window_close import WindowCloser
from cubeon.tray import TrayController


class Page:
    def __init__(self, error=None, gate=None):
        self.window = self
        self.error = error
        self.gate = gate
        self.calls = 0
        self.tasks = []
        self.prevent_close = False
        self.visible = True
        self.minimized = False
        self.fronts = 0
        self.updates = []

    async def close(self):
        if self.prevent_close:
            raise AssertionError('Native close is still intercepted')
        self.calls += 1
        if self.gate:
            await self.gate.wait()
        if self.error:
            raise self.error

    def run_task(self, handler, *args):
        task = asyncio.create_task(handler(*args))
        self.tasks.append(task)
        return task

    def update(self):
        self.updates.append((self.visible, self.prevent_close))

    async def to_front(self):
        self.fronts += 1


class WindowCloseTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_disappears_before_close_reply(self):
        page = Page(RuntimeError('Session closed'))
        closer = WindowCloser(page)
        closer.request()
        self.assertEqual(await asyncio.gather(*page.tasks), [True])
        self.assertTrue(await closer.close())
        self.assertEqual(page.calls, 1)

    async def test_double_click_and_inflight_restart_send_one_request(self):
        page = Page(gate=asyncio.Event())
        closer = WindowCloser(page)
        closer.request()
        closer.request()
        await asyncio.sleep(0)
        self.assertTrue(await closer.close())
        page.gate.set()
        self.assertEqual(await asyncio.gather(*page.tasks), [True])
        self.assertEqual(page.calls, 1)

    async def test_close_event_before_queued_task(self):
        page = Page()
        closer = WindowCloser(page)
        closer.request()
        closer.mark_closed()
        self.assertEqual(await asyncio.gather(*page.tasks), [True])
        self.assertEqual(page.calls, 0)

    async def test_unexpected_error_is_logged_and_can_retry(self):
        page = Page(RuntimeError('Native close rejected'))
        states = []
        closer = WindowCloser(page, states.append)
        with self.assertLogs('cubeon.window_close', level='ERROR') as logged:
            self.assertFalse(await closer.close())
        self.assertIn('Native close rejected', '\n'.join(logged.output))
        self.assertFalse(states[-1])
        page.error = None
        self.assertTrue(await closer.close())
        self.assertEqual(page.calls, 2)

    async def test_page_already_gone_at_scheduling_time(self):
        page = Page()
        def gone(handler):
            raise RuntimeError('Session closed')
        page.run_task = gone
        closer = WindowCloser(page)
        self.assertTrue(closer.request())
        self.assertTrue(await closer.close())
        self.assertEqual(page.calls, 0)

    async def test_failed_quit_restores_native_close_interception(self):
        page = Page(RuntimeError("Native close rejected"))
        page.prevent_close = True
        closer = WindowCloser(page)
        with self.assertLogs("cubeon.window_close", level="ERROR"):
            self.assertFalse(await closer.close())
        self.assertEqual(page.updates, [(True, False), (True, True)])
        page.error = None
        self.assertTrue(await closer.close())
        self.assertFalse(page.prevent_close)


class TrayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.page = Page()
        self.save = Mock()
        self.closer = WindowCloser(self.page)
        self.backend = Mock()
        self.ready = True
        self.gate = None
        self.backend.start = self.start_backend
        self.callbacks = {}
        self.tray = TrayController(self.page, 'icon.png', on_hide=self.save,
                                   on_quit=self.closer.request, backend_factory=self.make_backend)
        self.addCleanup(self.tray.stop)

    def make_backend(self, path, **callbacks):
        self.callbacks.update(callbacks)
        return self.backend

    async def start_backend(self):
        if self.gate is not None:
            await self.gate.wait()
        return self.ready

    async def drain(self):
        tasks, self.page.tasks = self.page.tasks, []
        await asyncio.gather(*tasks)

    async def test_absent_tray_leaves_native_close_available(self):
        self.ready = False
        self.tray.set_enabled(True)
        await self.drain()
        self.assertFalse(self.tray.request_hide())
        self.assertFalse(self.page.prevent_close)
        self.assertTrue(self.page.visible)
        self.backend.stop.assert_called_once()

    async def test_hide_restore_and_quit_use_the_same_window(self):
        self.tray.set_enabled(True)
        await self.drain()
        self.assertTrue(self.tray.request_hide())
        self.assertTrue(self.tray.request_hide())
        await self.drain()
        self.save.assert_called_once()
        self.assertTrue(self.tray.hidden)
        self.assertFalse(self.page.visible)
        self.assertEqual(self.page.calls, 0)
        self.callbacks['on_open']()
        await self.drain()
        self.assertTrue(self.page.visible)
        self.assertEqual(self.page.fronts, 1)
        self.assertFalse(self.tray.hidden)
        self.callbacks['on_quit']()
        await self.drain()
        self.assertEqual(self.page.calls, 1)
        self.assertFalse(self.page.prevent_close)

    async def test_losing_the_tray_restores_a_hidden_window(self):
        self.tray.set_enabled(True)
        await self.drain()
        self.tray.request_hide()
        await self.drain()
        self.callbacks['on_lost']()
        await self.drain()
        self.assertTrue(self.page.visible)
        self.assertFalse(self.tray.hidden)
        self.assertEqual(self.page.calls, 0)
        self.assertFalse(self.page.prevent_close)
        self.backend.stop.assert_called_once()

    async def test_disable_during_registration_leaves_window_visible(self):
        self.gate = asyncio.Event()
        self.tray.set_enabled(True)
        await asyncio.sleep(0)
        self.tray.set_enabled(False)
        self.gate.set()
        await self.drain()
        self.assertTrue(self.page.visible)
        self.assertFalse(self.page.prevent_close)
        self.backend.stop.assert_called_once()


def native_child():
    import flet as ft
    async def main(page):
        page.title = 'Cubeon close verification'
        page.window.width = 240
        page.window.height = 160
        geometry = None
        for argument in sys.argv:
            if argument.startswith('--native-geometry='):
                geometry = json.loads(argument.split('=', 1)[1])
                for key in ('width', 'height', 'left', 'top', 'maximized'):
                    if '--native-defer-position' in sys.argv and key in ('left', 'top'):
                        continue
                    if geometry.get(key) is not None:
                        setattr(page.window, key, geometry[key])
                page.window.min_width = 720
                page.window.min_height = 480
                print('NATIVE_GEOMETRY', geometry, flush=True)
        page.add(ft.Text('Testing window close'), ft.ProgressRing())
        if geometry is not None and '--native-defer-position' in sys.argv:
            await page.window.wait_until_ready_to_show()
            for key in ('left', 'top'):
                if geometry.get(key) is not None:
                    setattr(page.window, key, geometry[key])
            page.window.update()
        if '--native-hidden' in sys.argv:
            page.window.visible = False
            page.window.visible = True
            page.window.update()
            await page.window.to_front()
        closer = WindowCloser(page)
        async def finish():
            await asyncio.sleep(1.5)
            print('NATIVE_CLOSE_REQUEST', flush=True)
            print('NATIVE_CLOSE_RESULT', await closer.close(), flush=True)
        page.run_task(finish)
    print('FLET_VERSION', importlib.metadata.version('flet'), flush=True)
    ft.run(main, view=ft.AppView.FLET_APP_HIDDEN if '--native-hidden' in sys.argv else ft.AppView.FLET_APP)


def native_probes():
    executables = [sys.executable, str(ROOT / '.venv-build/bin/python')]
    for index, executable in enumerate(dict.fromkeys(executables)):
        proc = subprocess.Popen([executable, str(Path(__file__).resolve()), '--native-child'],
                                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True)
        try:
            output, _ = proc.communicate(timeout=7)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            output, _ = proc.communicate(timeout=3)
        finally:
            # The process group contains only this test and its own Flet view.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        path = Path('/tmp') / f'cubeon-window-close-probe-{index}.log'
        path.write_text(output)
        if 'NATIVE_CLOSE_RESULT True' not in output or 'exception calling callback' in output:
            raise RuntimeError(f'Native close did not settle: {path}\n{output}')
        print(f'{executable}: close settled, captured native diagnostics in {path}')


if __name__ == '__main__':
    if '--native-child' in sys.argv:
        native_child()
    elif '--native' in sys.argv:
        native_probes()
    else:
        unittest.main()
