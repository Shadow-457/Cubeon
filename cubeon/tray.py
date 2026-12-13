"""Keep the mounted launcher window available through the desktop tray."""
import asyncio
import logging
import sys
import threading

log = logging.getLogger(__name__)


def supported():
    return sys.platform in ("win32", "linux")


def _backend(icon_path, **callbacks):
    if sys.platform == "win32":
        return _WindowsTray(icon_path, **callbacks)
    if sys.platform == "linux":
        from .tray_linux import LinuxTray
        return LinuxTray(icon_path, **callbacks)
    return None


class TrayController:
    """Link tray actions to one live Flet session."""

    def __init__(self, page, icon_path, *, on_hide, on_quit, backend_factory=_backend):
        self.page = page
        self.icon_path = icon_path
        self.on_hide = on_hide
        self.on_quit = on_quit
        self.backend_factory = backend_factory
        self.hidden = False
        self._enabled = False
        self._stopped = False
        self._backend = None
        self._lock = asyncio.Lock()

    @property
    def active(self):
        return self._backend is not None and self.page.window.prevent_close and not self._stopped

    def _schedule(self, handler, *args):
        if self._stopped:
            return False
        try:
            self.page.run_task(handler, *args)
            return True
        except Exception as error:
            if not isinstance(error, RuntimeError) or str(error) != "Session closed":
                log.debug("Could not schedule a tray action", exc_info=True)
            return False

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        self._schedule(self._configure)

    async def _configure(self):
        async with self._lock:
            if self._stopped:
                return
            if not self._enabled:
                await self._retire()
                return
            if self._backend is not None:
                return
            backend = None
            try:
                backend = self.backend_factory(
                    self.icon_path, on_open=lambda: self._schedule(self._open),
                    on_quit=self.on_quit, on_lost=lambda: self._schedule(self._lost, backend),
                )
                if backend is None or not await asyncio.wait_for(backend.start(), timeout=3):
                    return
                if not self._enabled or self._stopped:
                    return
                self._backend = backend
                self.page.window.prevent_close = True
                self.page.window.update()
            except Exception:
                self._backend = None
                self.page.window.prevent_close = False
                log.debug("System tray unavailable", exc_info=True)
            finally:
                if backend is not None and backend is not self._backend:
                    backend.stop()

    def request_hide(self):
        return self.active and self._enabled and self._schedule(self._hide)

    async def _hide(self):
        async with self._lock:
            if self.hidden or not self.active or not self._enabled:
                return
            window = self.page.window
            self.hidden = True
            try:
                self.on_hide()
                window.visible = False
                window.update()
            except Exception:
                log.warning("Could not hide the launcher in the system tray", exc_info=True)
                if self.hidden and not await self._show():
                    self.on_quit()

    async def _show(self):
        window = self.page.window
        try:
            window.visible = True
            if window.minimized:
                window.minimized = False
            window.update()
        except Exception:
            log.debug("Could not show the launcher window", exc_info=True)
            return False
        self.hidden = False
        try:
            await asyncio.wait_for(window.to_front(), timeout=2)
        except Exception:
            log.debug("Could not bring the launcher window forward", exc_info=True)
        return True

    async def _open(self):
        async with self._lock:
            if self.active:
                await self._show()

    async def _retire(self):
        backend, self._backend = self._backend, None
        try:
            if self.hidden and not await self._show():
                self.on_quit()
            if self.page.window.prevent_close:
                self.page.window.prevent_close = False
                self.page.window.update()
        except Exception:
            log.debug("Could not release the tray close handler", exc_info=True)
        finally:
            if backend is not None:
                backend.stop()

    async def _lost(self, backend):
        async with self._lock:
            if self._backend is backend and backend is not None:
                await self._retire()

    def stop(self):
        """Called when the Flet client has closed or the process is exiting."""
        self._stopped = True
        backend, self._backend = self._backend, None
        if backend is not None:
            backend.stop()


class _WindowsTray:
    """Use the Win32 backend of the launcher's previous tray library."""

    def __init__(self, icon_path, *, on_open, on_quit, on_lost):
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_quit = on_quit
        self.on_lost = on_lost
        self._icon = None

    async def start(self):
        from ctypes import sizeof, windll
        from PIL import Image
        import pystray
        from pystray._util import win32

        if not windll.user32.FindWindowW("Shell_TrayWnd", None):
            return False

        class TrayIcon(pystray.Icon):
            def _show(icon):
                # Pystray normally discards NIM_ADD's result. Require a
                # successful shell registration before hiding the window.
                icon._assert_icon_handle()
                data = win32.NOTIFYICONDATAW(
                    cbSize=sizeof(win32.NOTIFYICONDATAW), hWnd=icon._hwnd, hID=id(icon),
                    uFlags=win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP,
                    uCallbackMessage=win32.WM_NOTIFY, hIcon=icon._icon_handle,
                    szTip=icon.title,
                )
                if not win32.Shell_NotifyIcon(win32.NIM_ADD, data):
                    self.on_lost()
                    raise OSError("Windows could not register the system tray icon")

        with Image.open(self.icon_path) as image:
            icon = TrayIcon("Cubeon", image.convert("RGBA"), "Cubeon", pystray.Menu(
                pystray.MenuItem("Open Cubeon", lambda _icon, _item: self.on_open(), default=True),
                pystray.MenuItem("Quit Cubeon", lambda _icon, _item: self.on_quit()),
            ))
        self._icon = icon
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()

        def notify_ready():
            if not loop.is_closed():
                loop.call_soon_threadsafe(ready.set)

        def setup(tray_icon):
            try:
                if self._icon is tray_icon:
                    tray_icon.visible = True
                else:
                    tray_icon.stop()
            except Exception:
                log.debug("Could not show the Windows tray icon", exc_info=True)
            finally:
                notify_ready()

        def run():
            try:
                icon.run(setup=setup)
            except Exception:
                log.debug("Windows tray loop ended", exc_info=True)
            finally:
                if self._icon is icon:
                    self._icon = None
                    self.on_lost()
                notify_ready()

        threading.Thread(target=run, daemon=True, name="cubeon-tray").start()
        await ready.wait()
        return self._icon is icon and icon.visible

    def stop(self):
        icon, self._icon = self._icon, None
        if icon is not None:
            threading.Thread(target=icon.stop, daemon=True, name="cubeon-tray-stop").start()
