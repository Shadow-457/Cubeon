"""Pixel regression for both reveal directions in the native Flet client.

Run on an isolated display, for example:
    xvfb-run -a python tools/test_tab_reveal_native.py

Requires the pinned Flet desktop client and a working graphics backend. Samples
actual rendered pixels; this is a correctness check, not an FPS benchmark.
"""
import asyncio
import io
import math
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT)]

import _sandbox_home
_sandbox_home.isolate()

import flet as ft
from PIL import Image

from cubeon import thread_safe_ui
from ui.chrome import RevealViewport, TabLayer, TabReveal

WIDTH, HEIGHT = 760, 500
COLORS = ("#ff2222", "#2266ff")
RGB = ((255, 34, 34), (34, 102, 255))
# A small contrast square near the far corner exposes scaled/zoomed content:
# a scaled disk already shows it while the circle is still small, whereas a
# true clip only reveals it once the circle reaches that corner.
MARKERS = ("#00ff00", "#ffffff")
MARKER_RGB = ((0, 255, 0), (255, 255, 255))
MARKER_LEFT, MARKER_TOP, MARKER_SIZE = WIDTH - 104, 24, 72
completed = []
errors = []


def patterned_content(index):
    return ft.Stack(
        [
            ft.Container(bgcolor=COLORS[index], expand=True),
            ft.Container(left=MARKER_LEFT, top=MARKER_TOP,
                         width=MARKER_SIZE, height=MARKER_SIZE,
                         bgcolor=MARKERS[index]),
        ],
        expand=True,
    )


def destination_fraction(image, index):
    # Probe through the disk's centre; composited CLEAR uses opacity 0.996,
    # so tolerate the resulting one-channel rounding at either colour.
    y = min(image.height - 1, HEIGHT // 2)
    pixels = [image.getpixel((x, y)) for x in range(12, min(WIDTH, image.width) - 12)]
    target = RGB[index]
    return sum(max(abs(a - b) for a, b in zip(pixel, target)) <= 3
               for pixel in pixels) / len(pixels)


def marker_pixels(image, index):
    colors = image.getcolors(maxcolors=image.width * image.height) or []
    target = MARKER_RGB[index]
    return sum(count for count, color in colors
               if all(abs(a - b) <= 12 for a, b in zip(color, target)))


async def main(page):
    page.title = "Cubeon reveal regression"
    page.padding = 0
    page.bgcolor = "#000000"
    page.window.width, page.window.height = WIDTH, HEIGHT + 60
    thread_safe_ui.install(page)
    # The first forward transition attaches the new body and starts the
    # clip in one patch. Later transitions exercise the cached path.
    layers = [TabLayer(patterned_content(0), fill=COLORS[0], reveal=True),
              TabLayer(fill=COLORS[1], reveal=True)]
    for layer in layers:
        layer.select(False, animate=False)
    layers[0].select(True, animate=False)
    layers[0].viewport.open((WIDTH, HEIGHT))
    root = ft.Stack([layer.control for layer in layers], width=WIDTH, height=HEIGHT,
                    fit=ft.StackFit.EXPAND)
    capture = ft.Screenshot(root)
    reveal = TabReveal(page, lambda: thread_safe_ui.refresh(root))
    root.controls.append(reveal.input_cover)
    page.add(capture)
    thread_safe_ui.mark_mounted(page)
    await asyncio.sleep(.5)
    radius = math.hypot(WIDTH, HEIGHT / 2) + 3

    async def frame():
        png = await capture.capture(pixel_ratio=1.0, delay=0)
        return Image.open(io.BytesIO(png)).convert("RGB")

    for index in (1, 0, 1, 0):
        previous, incoming = layers[1-index], layers[index]
        if incoming.pane is None:
            incoming.mount(patterned_content(index))
        previous.select(True, animate=False)
        incoming.select(True, animate=False)
        reveal.start(previous, incoming, (0, HEIGHT / 2), (WIDTH, HEIGHT),
                     incoming_above=index == 1)
        if index == 1:
            assert incoming.viewport.clip.animate == RevealViewport.ANIMATION
            assert incoming.viewport.clip.scale is None, (
                "the incoming clip must grow without scaling its content")
        else:
            assert incoming.viewport.clip.animate.duration == 0
        page.update(root)
        fractions = []
        leaked = []
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            image = await frame()
            fraction = destination_fraction(image, index)
            fractions.append(fraction)
            if .02 < fraction < .55:
                count = marker_pixels(image, index)
                if count:
                    leaked.append((round(fraction, 3), count))
            if reveal.incoming is None:
                break
            await asyncio.sleep(.008)
        assert any(.01 < fraction < .99 for fraction in fractions), (
            f"direction {index} snapped without a visible circular edge: {fractions}")
        assert not leaked, (
            f"direction {index} scaled/zoomed the destination content inside the circle: "
            f"{leaked[:5]}")
        assert reveal.incoming is None and not reveal.input_cover.visible, (
            f"direction {index} did not release input after landing")
        final = await frame()
        assert destination_fraction(final, index) > .99, (
            f"direction {index} did not expose the entire destination")
        assert marker_pixels(final, index) > 100, (
            f"direction {index} lost the destination content marker")
        parked = previous.viewport.cutout.scale
        assert parked.scale == 0 and parked.scale_x is None and parked.scale_y is None
        assert previous.viewport.clip.width == previous.viewport.clip.height == 0
        assert abs(incoming.viewport.clip.width - 2 * radius) < .01
        assert abs(incoming.viewport.clip.height - 2 * radius) < .01
        print(f"PASS native {'incoming clip' if index else 'outgoing cutout'}: "
              f"{[round(f, 3) for f in fractions]}", flush=True)
        await asyncio.sleep(.08)
    assert RevealViewport.ANIMATION.duration == 460
    completed.append(True)
    print("NATIVE_REVEAL_PASS: both directions animate without scaling, "
          "reset and release input.", flush=True)


async def checked(page):
    try:
        await main(page)
    except Exception as error:
        errors.append(error)
        traceback.print_exc()
    finally:
        await page.window.close()


if __name__ == "__main__":
    ft.run(checked, assets_dir=str(ROOT / "assets"))
    sys.exit(0 if completed and not errors else 1)
