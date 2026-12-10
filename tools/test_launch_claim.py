"""The install-done -> game-spawning window must hold a launch claim (7.1).

Report: pressing PLAY again while Cubeon was still preparing the launch (doctor
verify, mod repair, spawning the game) started a SECOND game. Between
``installing_version`` being cleared and ``running_version`` being set the
button had no claim to honour, so any repaint showed an enabled PLAY, and both
click paths (_main_action_click -> on_play_click and the Java prompt ->
_begin_install_and_launch) saw nothing in flight either.

These checks drive the real handlers against the headless UI:
  1. set the claim; set_button_mode("play") must paint disabled LAUNCHING...
  2. a second on_play_click() must be refused and start no worker
  3. the hero click and the direct install path must also refuse
  4. the worker must claim the launch slot when the install phase ends (and
     keep the button disabled until "running" takes over), then release it in
     its finally when the launch fails

Run: python tools/test_launch_claim.py
"""
import inspect
import os
import sys
import time
from unittest.mock import patch
import flet as ft

sys.path[:0] = [os.path.dirname(__file__),
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import _sandbox_home
_sandbox_home.isolate()
import _fuzz_common as fz
import app_driver
from cubeon import thread_safe_ui

passed = failed = 0


def check(label, condition, extra=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'ok' if condition else 'FAIL'} {label}"
          f"{(' - ' + extra) if extra and not condition else ''}")


def function_from_controls(controls, name):
    seen = set()

    def visit(fn):
        if not inspect.isfunction(fn) or id(fn) in seen:
            return None
        seen.add(id(fn))
        if fn.__name__ == name:
            return fn
        for value in inspect.getclosurevars(fn).nonlocals.values():
            found = visit(value)
            if found:
                return found

    for control in controls:
        found = visit(getattr(control, "on_click", None))
        if found:
            return found
    raise AssertionError(f"Missing callback {name}")


stubs = fz.install_safe_stubs()
installed = [{"id": "1.20.1", "type": "release"}]
stubs.core.get_installed_versions = lambda: list(installed)
page = app_driver.DriverPage()
stubs.app.run_sync(page)
controls = list(fz.every_control(page))

begin = function_from_controls(controls, "_begin_install_and_launch")
main_action = function_from_controls(controls, "_main_action_click")
on_play = function_from_controls(controls, "on_play_click")
scope = inspect.getclosurevars(begin).nonlocals
play_scope = inspect.getclosurevars(on_play).nonlocals
state = scope["state"]
set_button_mode = scope["set_button_mode"]
version_dropdown = play_scope["version_dropdown"]
launch_config = play_scope["cfg"]
play_button = next(c for c in controls
                   if getattr(c, "on_click", None) is main_action)
play_text = next(c for c in fz.walk(play_button)
                 if type(c).__name__ == "Text"
                 and getattr(c, "value", None) == "PLAY")

version_dropdown.value = "1.20.1"
launch_config["username"] = "SmokePilot"
state["mod_loader"] = "vanilla"

jobs = []


class DeferredThread:
    def __init__(self, target, args=(), **kwargs):
        self.target = target
        self.run = lambda: target(*args)

    def start(self):
        target = self.target
        # Snackbars and loader-support notices also start short workers; only
        # defer the install/launch worker (the one that owns the claim).
        if inspect.isfunction(target) and "do_install_and_launch" in \
                inspect.getclosurevars(target).nonlocals:
            jobs.append(self.run)


with patch("main.threading.Thread", DeferredThread):
    state["java_runtime_busy"] = True
    set_button_mode("play")
    check("Java repair paints a disabled, honest Play action",
          play_button.disabled and play_text.value == "CHECKING JAVA...")
    main_action(None)
    check("Java repair blocks hero and direct Play requests",
          on_play() is False and jobs == [])
    check("Java repair blocks the shared install/launch funnel",
          begin("1.20.1", "tester") is False and jobs == [])
    from cubeon import storage
    check("Java repair blocks storage migration", storage.application_busy(state))
    state["java_runtime_busy"] = False
    set_button_mode("play")
    check("completed Java repair restores Play", not play_button.disabled and play_text.value == "PLAY")

    # Cancellation remains claimed until the worker acknowledges its Event.
    on_cancel = function_from_controls(controls, "on_cancel_install")
    switch_tab = function_from_controls(controls, "switch_tab")
    sync_button = function_from_controls(controls, "_sync_play_button")
    cancel = scope["_cancel_event"]("1.20.1")
    state["installing_version"] = "1.20.1"
    cancel.clear()
    set_button_mode("busy")
    on_cancel()
    switch_tab("mods")
    switch_tab("play")
    check("returning from Mods preserves the pending cancellation",
          cancel.is_set() and play_button.disabled and play_text.value == "CANCELLING...")
    check("the native keyboard action stays disabled while cancelling",
          isinstance(play_button, ft.FilledButton) and play_button.disabled)
    for mode in ("busy", "play", "download", "install_loader"):
        set_button_mode(mode)
        check(f"a stale {mode} repaint cannot offer Cancel again",
              play_button.disabled and play_text.value == "CANCELLING...")
    state["installing_version"] = None
    sync_button()
    check("acknowledged cancellation restores Play", not play_button.disabled and play_text.value == "PLAY")
    cancel.clear()
    state["installing_version"] = "1.20.1"
    set_button_mode("busy")
    check("a fresh install has its own active Cancel", not play_button.disabled and play_text.value == "CANCEL")
    state["installing_version"] = None

    # --- the window between "install done" and "game running" --------------
    state["installing_version"] = None
    state["launching_version"] = "1.20.1"
    set_button_mode("play")
    check("a launch claim turns a repainted play into LAUNCHING...",
          play_button.disabled and play_text.value == "LAUNCHING...",
          f"disabled={play_button.disabled} text={play_text.value!r}")

    check("a second on_play_click() is refused", on_play() is False)
    check("...and starts no worker", jobs == [],
          f"jobs={len(jobs)}")

    main_action(None)
    check("the hero click does nothing while launching", jobs == [],
          f"jobs={len(jobs)}")

    check("the direct install path refuses too",
          begin("1.20.1", "tester") is False and jobs == [],
          f"jobs={len(jobs)}")

    # --- the claim is released when the window closes ----------------------
    state["launching_version"] = None
    set_button_mode("play")
    check("clearing the claim restores a clickable PLAY",
          play_text.value == "PLAY" and not play_button.disabled,
          f"disabled={play_button.disabled} text={play_text.value!r}")

    check("a free claim starts exactly one worker",
          begin("1.20.1", "tester") is True and len(jobs) == 1,
          f"jobs={len(jobs)}")

    observed = {}
    from ui import toast
    real_notice = toast.show

    def flaky_notice(page, message, **kwargs):
        # The launch notice lands after installing_version transfers to
        # launching_version, before the game can be registered as running.
        if message == "Launching" and kwargs.get("busy"):
            observed["text"] = play_text.value
            observed["disabled"] = play_button.disabled
            observed["launching"] = state.get("launching_version")
            observed["installing"] = state.get("installing_version")
            raise RuntimeError("fixture: repaint failed")
        return real_notice(page, message, **kwargs)

    try:
        with patch.object(toast, "show", flaky_notice):
            jobs.pop(0)()
    except RuntimeError as ex:
        observed["error"] = str(ex)

    check("the worker claims the launch slot when the install phase ends",
          observed.get("launching") == "1.20.1"
          and observed.get("installing") is None,
          f"observed={observed}")
    check("the button is disabled LAUNCHING... in that window",
          observed.get("disabled") is True
          and observed.get("text") == "LAUNCHING...",
          f"observed={observed}")
    check("a failure in that window releases the claim in the finally",
          state.get("launching_version") is None
          and state.get("installing_version") is None,
          f"launching={state.get('launching_version')!r} "
          f"installing={state.get('installing_version')!r}")
    check("the button is usable again after the failure",
          play_text.value == "PLAY" and not play_button.disabled,
          f"disabled={play_button.disabled} text={play_text.value!r}")

from cubeon import watchdog

restarted_page = app_driver.DriverPage()
session = {"version": "1.20.1", "pid": 1234, "session_id": "restart-fixture"}
second = {"version": "1.21.11", "pid": 5678, "session_id": "other-fixture"}
installed.append({"id": second["version"], "type": "release"})
with patch.dict(os.environ, {"CUBEON_RELAUNCH": "1"}), \
        patch.object(watchdog, "live_sessions", return_value=[session, second]) as live:
    stubs.app.run_sync(restarted_page)
    restarted_controls = list(fz.every_control(restarted_page))
    restarted_begin = function_from_controls(restarted_controls, "_begin_install_and_launch")
    restarted_action = function_from_controls(restarted_controls, "_main_action_click")
    restarted_state = inspect.getclosurevars(restarted_begin).nonlocals["state"]
    restarted_button = next(c for c in restarted_controls if getattr(c, "on_click", None) is restarted_action)
    launch_other = next(c for c in restarted_controls if getattr(c, "data", None) == "launch-another-instance")
    restarted_text = next(c for c in fz.walk(restarted_button) if type(c).__name__ == "Text")
    check("settings restart restores both live games and the split action",
          list(restarted_state["running_sessions"]) == ["1.20.1", "1.21.11"]
          and restarted_text.value == "QUIT GAME" and not launch_other.disabled
          and isinstance(launch_other, ft.FilledButton) and launch_other.visible)
    check("a restored instance cannot start a second time",
          restarted_begin("1.20.1", "tester") is False and restarted_state["installing_version"] is None)

    picked = function_from_controls(restarted_controls, "_pick_version")
    picked("1.20.1")
    launch_other.on_click(None)
    launch_picker = inspect.getclosurevars(launch_other.on_click).nonlocals["picker"]
    check("Launch Another opens the instance chooser", launch_picker.is_open())
    launch_picker.close()

    def stop_first(pid, sid):
        live.return_value = [second]
        return True

    with patch.object(watchdog, "terminate", side_effect=stop_first) as quit_game:
        restarted_action(None)
        deadline = time.monotonic() + 3
        while restarted_state.get("ending_session") and time.monotonic() < deadline:
            time.sleep(.02)
        check("Quit targets the selected game instead of the latest",
              quit_game.call_args is not None and quit_game.call_args.args == (1234, "restart-fixture"))
        check("the second game remains running after Quit",
              list(restarted_state["running_sessions"]) == ["1.21.11"]
              and restarted_text.value == "QUIT GAME" and not launch_other.disabled
              and restarted_state["selected_version"] == "1.21.11")

    jobs.clear()
    picked("1.20.1")
    with patch("main.threading.Thread", DeferredThread):
        launch_other.on_click(None)
        check("Launch Another can start an inactive selection while a game is open",
              len(jobs) == 1 and restarted_state["installing_version"] == "1.20.1"
              and restarted_text.value == "CANCEL" and launch_other.disabled)
    restarted_state["installing_version"] = None
    live.return_value = []
    deadline = time.monotonic() + 7
    while restarted_state["running_sessions"] and time.monotonic() < deadline:
        time.sleep(.05)
    check("the restored game's exit makes Play available again",
          restarted_state["running_version"] is None and restarted_text.value != "QUIT GAME")

print()
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
