"""
Discord Rich Presence for Cubeon - show "Cubeon" on your Discord profile.

Just like TLauncher shows up as a game you're "playing", the launcher tells the
local Discord desktop client what it's doing. Two things are required, and they
live on different sides:

  1. DISCORD'S SIDE (you, once, no code):
     Register an application at https://discord.com/developers/applications,
     then copy its numeric Application ID into the launcher config as
     ``discord_client_id``. Discord only shows an activity for an application
     id it knows about - there is no way to skip this, and no "permission" to
     ask for; you just create the app yourself. Optionally add an image (the
     big icon shown next to the activity) under Rich Presence / Art Assets.

  2. OUR SIDE (code, this module):
     The launcher connects to the LOCAL Discord desktop client over its IPC
     pipe (NOT the internet, NOT a bot token - the Discord app must be running
     on this machine for the activity to appear anywhere) and issues
     SET_ACTIVITY frames via Discord's Local RPC protocol.

Why hand-rolled instead of pypresence: this launcher keeps its runtime tiny and
fully pinned, and every dependency has to be enumerated in the PyInstaller
specs. The protocol is only a few frames, so we speak it directly with the
standard library (socket / ctypes) - no new dependency to pin, no spec churn,
and nothing to break packaging on another machine.

Failure-safety is the whole job: if Discord isn't running, the client id is
empty, or any socket call fails, every method here is a silent no-op. A broken
or missing Rich Presence must never interfere with launching the game.
"""

import json
import os
import struct
import threading
import time

# Discord Local RPC opcodes (must match discord-rpc).
_OP_HANDSHAKE = 0
_OP_FRAME = 1
_STATUS_DISPLAY_NAME = 0

_HEADER = struct.Struct("<II")  # opcode (uint32 LE) + frame length (uint32 LE)

# The link every activity carries. Discord renders up to two buttons under an
# activity, and a button is just a label + a URL Discord opens in the browser
# itself - no app-side handling, nothing to break. It gives anyone who sees
# "Cubeon" on a friend's profile a way to find it again.
#
# The button opens Cubeon's public website. tools/test_ui_smoke.py verifies
# the activity payload and its website URL.
SITE_URL = "https://www.ylet.online"
SITE_BUTTONS = ({"label": "Cubeon website", "url": SITE_URL},)


def _frame(opcode: int, payload: dict) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    return _HEADER.pack(opcode, len(body)) + body


class DiscordPresence:
    """A tiny Discord Local RPC client. Everything is fail-safe: any error at
    any point just stops the activity from being sent - it never raises to the
    caller (the launcher) and never breaks gameplay."""

    def __init__(self, client_id: str, *, enabled: bool = True):
        self.client_id = (client_id or "").strip()
        self.enabled = bool(enabled)
        self._ipc = None            # socket (unix) or ("pipe", handle) on Windows
        # RLock, not Lock: close() holds the lock while it calls clear(), and
        # clear() -> _memoize_and_send() takes it again. A plain Lock is not
        # reentrant, so that nested take blocked FOREVER - observed live
        # 2026-10-06 as the "Cubeon keeps running in the background after I
        # close it" bug: the window-close handler deadlocked the flet event
        # loop inside _rpc.close(), so ft.run() never returned and the process
        # sat there with no window. Self-nesting is the only reentrancy here
        # (the retry thread takes it once per cycle), so an RLock is enough.
        self._lock = threading.RLock()
        self._last = {}             # last sent activity, to dedupe no-op updates
        self._image_provider = None
        self._image_text = None
        self._stop = threading.Event()
        # Discord may not be running when the launcher starts (or may be
        # restarted mid-session). set_activity only fires on real state changes,
        # so without a retry the presence would stay missing until the next
        # state change. A quiet background thread re-attempts the connection
        # and replays the current activity every few seconds until it sticks.
        if self.enabled and self.client_id:
            t = threading.Thread(target=self._retry_loop, daemon=True)
            t.start()

    def _retry_loop(self) -> None:
        # Every cycle: replay the current activity. Two jobs in one:
        #   1. Discord wasn't running at startup -> connect now, announce.
        #   2. Discord restarted mid-session -> the OLD socket died without
        #      anyone noticing (a dead unix socket raises on write, not on
        #      idle). Replaying through it makes the send raise, which drops
        #      the socket so the NEXT cycle reconnects. Without this, a
        #      Discord restart left the launcher holding a corpse socket and
        #      the presence silently missing until some unrelated state
        #      change happened to write again.
        # Re-sending the same activity is harmless (Discord treats it as an
        # idempotent update) and it's a local IPC write, not network traffic.
        while not self._stop.wait(10.0):
            with self._lock:
                if not self._last:
                    continue  # nothing to announce yet
                activity = self._with_avatar(self._last.get("activity") or {})
                self._last["activity"] = activity
                payload = {
                    "cmd": "SET_ACTIVITY",
                    "args": {"pid": os.getpid(), "activity": activity},
                    "nonce": _nonce(),
                }
                try:
                    if not self._ensure_connected():
                        continue
                    self._write_frame(_OP_FRAME, payload)
                except Exception:
                    self._drop_ipc()

    # ------------------------------------------------------------------
    # Public API - the only things main.py should call.
    # ------------------------------------------------------------------

    def set_activity(self, *, details=None, state=None, start=None, end=None,
                     large_image=None, large_text=None,
                     small_image=None, small_text=None,
                     small_image_provider=None,
                     buttons=SITE_BUTTONS) -> None:
        """Publish a Rich Presence activity. Any field may be omitted (empty
        fields are dropped, as Discord rejects clutter). Thread-safe; a no-op if
        the feature is off or Discord isn't reachable.

        ``buttons`` defaults to the website link (see SITE_BUTTONS) so that
        every activity - in the launcher, playing Minecraft - carries it without
        each call site having to remember. Pass ``buttons=[]`` for a bare card.
        """
        activity = {"status_display_type": _STATUS_DISPLAY_NAME}
        if details:
            activity["details"] = str(details)[:128]
        if state:
            activity["state"] = str(state)[:128]
        if start is not None:
            activity.setdefault("timestamps", {})["start"] = int(start)
        if end is not None:
            activity.setdefault("timestamps", {})["end"] = int(end)
        assets = {}
        if large_image:
            assets["large_image"] = str(large_image)
        if large_text:
            assets["large_text"] = str(large_text)
        if small_image:
            assets["small_image"] = str(small_image)
        if small_text:
            assets["small_text"] = str(small_text)
        if assets:
            activity["assets"] = assets
        if buttons:
            cleaned = [b for b in buttons
                       if isinstance(b, dict) and b.get("label") and b.get("url")]
            if cleaned:
                activity["buttons"] = cleaned[:2]  # Discord caps at 2 buttons

        payload = {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": _nonce(),
        }
        with self._lock:
            self._image_provider = small_image_provider
            self._image_text = small_text
            activity = self._with_avatar(activity)
            payload["args"]["activity"] = activity
            self._memoize_and_send("activity", activity, payload)

    def clear(self) -> None:
        """Removes Cubeon's activity from the profile (empty activity, per the
        Discord spec). Safe to call when the launcher window closes or when a
        disconnected/exited state should show nothing."""
        payload = {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": {}},
            "nonce": _nonce(),
        }
        with self._lock:
            self._image_provider = None
            self._image_text = None
            self._memoize_and_send("activity", None, payload)

    def close(self) -> None:
        """Best-effort clear + drop the socket. Also stops the retry thread so
        a closed launcher keeps no background IPC loop. Idempotent."""
        with self._lock:
            try:
                self.clear()
            finally:
                try:
                    self._drop_ipc()
                finally:
                    self._stop.set()

    # ------------------------------------------------------------------
    # Internal plumbing.
    # ------------------------------------------------------------------

    def _with_avatar(self, activity):
        """Refresh the local publication marker on the existing IPC retry loop."""
        if not activity or self._image_provider is None:
            return activity
        try:
            image = self._image_provider()
        except Exception:
            return activity
        result = dict(activity)
        assets = dict(result.get("assets") or {})
        if image:
            assets["small_image"] = str(image)
            if self._image_text:
                assets["small_text"] = str(self._image_text)
        else:
            assets.pop("small_image", None)
            assets.pop("small_text", None)
        if assets:
            result["assets"] = assets
        else:
            result.pop("assets", None)
        return result

    def _memoize_and_send(self, key, value, payload) -> None:
        if not self.enabled or not self.client_id:
            return
        with self._lock:
            if self._last.get(key) == value and self._ipc is not None:
                return  # nothing changed - don't spam Discord every call
            # Remember the desired state even if the send fails, so the
            # background retry loop can replay it once Discord appears.
            self._last[key] = value
            try:
                if not self._ensure_connected():
                    return
                self._write_frame(_OP_FRAME, payload)
            except Exception:
                self._drop_ipc()

    def _ensure_connected(self) -> bool:
        if self._ipc is not None:
            return True
        if os.name == "nt":
            return self._connect_windows_pipe() is not None
        for path in _unix_ipc_paths():
            try:
                import socket
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect(path)
                self._ipc = s
                break
            except OSError:
                continue
        if self._ipc is None:
            return False
        try:
            self._write_frame(_OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
            return True
        except Exception:
            self._drop_ipc()
            return False

    def _connect_windows_pipe(self):
        try:
            import ctypes
            from ctypes import wintypes

            PIPE_PATH = r"\\?\pipe\discord-ipc-0"
            GENERIC_READ = 0x80000000
            GENERIC_WRITE = 0x40000000
            FILE_SHARE_READ = 0x00000001
            FILE_SHARE_WRITE = 0x00000002
            OPEN_EXISTING = 3
            ERROR_PIPE_BUSY = 231

            kernel32 = ctypes.windll.kernel32
            for _ in range(50):
                handle = kernel32.CreateFileW(
                    PIPE_PATH,
                    GENERIC_READ | GENERIC_WRITE,
                    FILE_SHARE_READ | FILE_SHARE_WRITE,
                    None, OPEN_EXISTING, 0, None)
                INVALID = ctypes.c_void_p(-1).value
                if handle and handle != INVALID:
                    self._ipc = ("pipe", handle)
                    try:
                        self._write_frame(_OP_HANDSHAKE,
                                          {"v": 1, "client_id": self.client_id})
                    except Exception:
                        self._drop_ipc()
                        return None
                    return self._ipc
                err = ctypes.get_last_error()
                if err == ERROR_PIPE_BUSY:
                    time.sleep(0.05)
                    continue
                return None
        except Exception:
            return None
        return None

    def _write_frame(self, opcode: int, payload: dict) -> None:
        data = _frame(opcode, payload)
        if isinstance(self._ipc, tuple):
            self._write_pipe(data)
        else:
            self._ipc.sendall(data)
            # Drain pending responses so the socket buffer can't fill across
            # many updates (Discord replies to every frame). Best-effort: a
            # would-block just means nothing is buffered.
            try:
                self._ipc.setblocking(False)
                while True:
                    chunk = self._ipc.recv(4096)
                    if not chunk:
                        # EOF: Discord closed its end (quit/restart). Treat as
                        # dead RIGHT NOW instead of waiting for the next send
                        # to blow up - the retry loop reconnects next cycle.
                        raise OSError("Discord IPC closed by peer")
                    # keep draining; WouldBlock raises out of the loop
            except OSError as e:
                if e.errno is not None:  # EAGAIN/EWOULDBLOCK = buffer empty, fine
                    # errno 11 = EAGAIN on Linux; anything else is a real error
                    import errno as _errno
                    if e.errno not in (_errno.EAGAIN, _errno.EWOULDBLOCK):
                        raise

    def _write_pipe(self, data: bytes) -> None:
        import ctypes

        written = ctypes.c_ulong(0)
        buf = ctypes.create_string_buffer(data)
        handle = self._ipc[1]
        ok = ctypes.windll.kernel32.WriteFile(
            handle, buf, len(data), ctypes.byref(written), None)
        if not ok:
            raise OSError("WriteFile failed for Discord pipe")

    def _drop_ipc(self) -> None:
        if not self._ipc:
            return
        try:
            if isinstance(self._ipc, tuple):
                import ctypes
                ctypes.windll.kernel32.CloseHandle(self._ipc[1])
            else:
                self._ipc.close()
        except Exception:
            pass
        self._ipc = None


def _nonce() -> str:
    return "cubeon-" + str(int(time.time() * 1000)) + "-" + str(id(object()))


def _unix_ipc_paths():
    candidates = []
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        candidates.append(os.path.join(runtime, "discord-ipc-0"))
    tmp = os.environ.get("TMPDIR") or "/tmp"
    candidates.append(os.path.join(tmp, "discord-ipc-0"))
    try:
        candidates.append(f"/run/user/{os.getuid()}/discord-ipc-0")
    except (AttributeError, OSError):
        pass
    return candidates
