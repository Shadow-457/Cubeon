"""Headless scroll contracts and an optional Linux/X11 wheel probe."""
import asyncio
import os
import sys
import weakref

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _sandbox_home
_sandbox_home.isolate()

import flet as ft
from cubeon import motion, scrolling
from _fuzz_common import every_control, walk
import app_driver
from ui.content_tiles import GLASS, style_tile
from ui.versions import VersionPicker
from ui.screenshot_gallery import build_screenshot_gallery_tab

passed = 0
failed = 0


def check(label, condition):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'ok' if condition else 'FAIL'}   {label}")


class ScrollPage:
    parent = None
    def __init__(self):
        self.calls = []

    def run_task(self, handler, **kwargs):
        self.calls.append(kwargs)
        return asyncio.run(handler(**kwargs))


page = ScrollPage()
viewport = ft.ListView()
viewport._parent = weakref.ref(page)
commands = []


async def record_method(name, args):
    commands.append((name, args))


viewport._invoke_method = record_method
motion.set_level("full")
scrolling.follow_end(page, viewport)
check("following uses one native scroll command, not Python animation frames", len(commands) == 1)
check("normal following has a short ease-out animation",
      commands[0] == ("scroll_to", {"offset": -1, "delta": None, "scroll_key": None,
                                 "duration": 180, "curve": ft.AnimationCurve.EASE_OUT_CUBIC}))
scrolling.to_top(page, viewport)
check("changed result pages reset with one native animation", commands[-1][1]['offset'] == 0 and commands[-1][1]['duration'] == 180)
scrolling.to_top(page, viewport, animate=False)
check("catalogues jump directly to the new results", commands[-1][1]["duration"] == 0)
motion.set_level("reduced")
scrolling.follow_end(page, viewport)
check("reduced motion takes effect on the very next scroll", commands[-1][1]["duration"] == 0)
check("automatic following uses the same reduced-motion policy", scrolling.animation().duration == 0)
motion.set_level("full")

async def lost_listener(name, args):
    raise RuntimeError(f"TimeoutException after 0:00:10.000000: Timeout waiting for invoke method listener for ListView({viewport._i}).scroll_to")

viewport._invoke_method = lost_listener
scrolling.follow_end(page, viewport)
check("a disappearing native scroll listener completes quietly", True)
for message in ("Session closed", f"ListView({viewport._i}) Control must be added to the page first"):
    async def detached(name, args):
        raise RuntimeError(message)
    viewport._invoke_method = detached
    scrolling.follow_end(page, viewport)
check("session teardown and detachment complete quietly", True)

for message in ("Unexpected renderer error", "TimeoutException after 0:00:10.000000: unrelated timeout"):
    async def broken(name, args):
        raise RuntimeError(message)
    viewport._invoke_method = broken
    try:
        scrolling.follow_end(page, viewport)
    except RuntimeError as error:
        check("unrelated scroll failures stay visible", str(error) == message)
    else:
        check("unrelated scroll failures stay visible", False)

viewport._invoke_method = record_method
ancestor = ft.Column(visible=False)
ancestor._parent = weakref.ref(page)
viewport._parent = weakref.ref(ancestor)
before = len(commands)
scrolling.follow_end(page, viewport)
check("hidden cached tabs do not request native scroll", len(commands) == before)
scrolling.to_top(page, viewport)
check("hidden result panes do not reset their scroll", len(commands) == before)
ancestor.visible = True
scrolling.follow_end(page, viewport)
check("visible mounted ancestors allow native scroll", len(commands) == before + 1)
viewport._parent = None
before = len(commands)
scrolling.follow_end(page, viewport)
check("detached lists do not request native scroll", len(commands) == before)

picker = VersionPicker(page, get_selected=lambda: None, label_for=None,
                       on_pick=lambda value: None, on_browse_online=lambda: None)
check("version panel builds rows on demand",
      isinstance(picker.list, ft.ListView) and picker.list.build_controls_on_demand)
check("version panel stays bounded and preloads a small nearby area",
      picker.list.expand and picker.list.cache_extent == 320)
gallery, _refresh = build_screenshot_gallery_tab(page)
check("screenshot thumbnails use a lazy native viewport",
      any(isinstance(control, ft.ListView) and control.build_controls_on_demand for control in walk(gallery)))
tile = style_tile(ft.Container(ft.Row()), None, None, None, glass=True)
check("frosted catalogue tiles reuse the blurred tab background",
      tile.bgcolor == GLASS and tile.blur is None)

def native_wheel():
    """Measure real X11 wheel positions in Flet without repainting from Python."""
    from math import isclose
    import signal
    import subprocess
    from unittest.mock import patch

    import flet_desktop
    from cubeon import desktop_scroll

    locate_client = flet_desktop.__locate_and_unpack_flet_view
    completed = False

    def locate(*args):
        command, env, pid_file = locate_client(*args)
        return command, desktop_scroll.client_environment(env), pid_file

    async def xdotool(*args):
        result = await asyncio.to_thread(subprocess.run, ["xdotool", *args],
                                         check=True, capture_output=True, text=True, timeout=8)
        return result.stdout

    async def exercise(page):
        nonlocal completed
        title = "Cubeon native wheel probe"
        page.title = title
        page.window.width, page.window.height = 690, 500
        page.window.left = page.window.top = 0
        offsets = {"list": [0.0], "column": [0.0]}

        async def record(event):
            ft.context.disable_auto_update()
            offsets[event.control.data].append(round(event.pixels, 2))

        controls = []
        for name, scrollable in (("list", ft.ListView), ("column", ft.Column)):
            content = scrollable([ft.Text(f"Row {index}", height=32) for index in range(80)],
                                 data=name, scroll=ft.ScrollMode.ALWAYS,
                                 on_scroll=record, scroll_interval=0)
            controls.append(ft.Container(content, width=300, height=420))
        page.add(ft.Row(controls))

        def peak_step(positions):
            return max((abs(b - a) for a, b in zip(positions, positions[1:])), default=0)

        async def wheel(name, *args, settle=0.45):
            positions = offsets[name]
            start, index = positions[-1], len(positions)
            await xdotool(*args)
            await asyncio.sleep(settle)
            return [start, *positions[index:]]

        try:
            window = (await xdotool("search", "--sync", "--onlyvisible", "--name", f"^{title}$")).split()[0]
            await asyncio.sleep(0.5)
            await xdotool("mousemove", "--window", window, "120", "175")
            single = await wheel("list", "click", "5")
            notch = single[-1] - single[0]
            check("one wheel notch moves through intermediate positions",
                  len(set(single)) >= 6 and single == sorted(single) and notch > 0)
            check("a single notch eases in and out in small steps",
                  peak_step(single) <= 0.23 * notch)

            burst = await wheel("list", "click", "--repeat", "4", "--delay", "18", "5")
            check("rapid notches keep their full travel",
                  isclose(burst[-1] - burst[0], 4 * notch, abs_tol=0.05))
            check("rapid notches spread travel across small steps",
                  peak_step(burst) <= 0.39 * notch)
            fast = await wheel("list", "click", "--repeat", "12", "--delay", "4", "5", settle=0.85)
            check("an extended burst delivers all travel without bouncing",
                  isclose(fast[-1] - fast[0], 12 * notch, abs_tol=0.05) and fast == sorted(fast))
            check("a fast spin avoids large jumps while clearing its travel",
                  peak_step(fast) <= 0.66 * notch)
            reversal = await wheel("list", "click", "--delay", "1", "5", "sleep", "0.04", "click", "4")
            check("reversing before the wheel settles preserves net travel",
                  len(set(reversal)) >= 3 and isclose(reversal[-1], reversal[0], abs_tol=0.05))

            client_pid = int(await xdotool("getwindowpid", window))
            start, index = offsets["list"][-1], len(offsets["list"])
            await xdotool("click", "--delay", "1", "5")
            for _ in range(20):
                if offsets["list"][-1] > start:
                    break
                await asyncio.sleep(0.005)
            os.kill(client_pid, signal.SIGSTOP)
            try:
                await asyncio.sleep(0.12)
            finally:
                os.kill(client_pid, signal.SIGCONT)
            await asyncio.sleep(0.35)
            stalled = [start, *offsets["list"][index:]]
            check("a missed frame keeps the wheel travel in small steps",
                  isclose(stalled[-1] - start, notch, abs_tol=0.05)
                  and peak_step(stalled) <= 0.23 * notch)

            await xdotool("mousemove", "--window", window, "420", "175")
            column = await wheel("column", "click", "5")
            check("the scrollable column also moves through intermediate positions",
                  len(set(column)) >= 3 and isclose(column[-1] - column[0], notch, abs_tol=0.05))
            check("the wheel only moves the viewport under the pointer", offsets["list"][-1] == stalled[-1])
            await xdotool("click", "--delay", "1", "4")
            completed = True
        finally:
            await page.window.close()

    with patch.object(flet_desktop, "__locate_and_unpack_flet_view", locate):
        ft.run(exercise)
    check("native wheel probe completed and closed the window", completed)


if "--native" in sys.argv:
    native_wheel()
else:
    driver = app_driver.build_headless()
    driver.open_tab("server")  # Mount the subnavigation before opening Console.
    driver.open_tab("server_console")
    console = next(control for control in every_control(driver.page)
                   if isinstance(control, ft.ListView) and control.auto_scroll)
    check("server log follows with client-side animation", console.auto_scroll_animation.duration == 180)
    check("server scrolling adds no Python wheel callback", console.on_scroll is None)
    driver.open_tab("chat")
    transcripts = [control for control in every_control(driver.page)
                   if isinstance(control, ft.ListView) and control.reverse]
    check("chat anchors latest at zero without scrolling through history", bool(transcripts) and all(not control.auto_scroll for control in transcripts))
    check("chat manual scrolling needs no Python callback", bool(transcripts) and all(control.on_scroll is None for control in transcripts))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
