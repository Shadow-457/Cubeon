"""Capture the compact Minecraft screenshots page with isolated fixture images."""
import asyncio
import inspect
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT)]
os.environ.setdefault('LIBGL_ALWAYS_SOFTWARE', '1')
os.environ.setdefault('GALLIUM_DRIVER', 'llvmpipe')
import _sandbox_home
_sandbox_home.isolate()
import flet as ft
from PIL import Image, ImageDraw, ImageGrab
from _fuzz_common import install_safe_stubs
from cubeon import thread_safe_ui
from cubeon.theme import THEME, FONT_URLS, apply_page_theme
from ui import screenshot_gallery as ui

OUT = ROOT / 'archive/ui-captures/compact-screenshots'
completed = False


async def main(page):
    global completed
    install_safe_stubs()
    page.title = 'Cubeon Compact Screenshots Check'
    page.bgcolor = THEME['BG']
    page.fonts = FONT_URLS
    apply_page_theme(page)
    page.padding = 12
    page.window.width, page.window.height = 1280, 720
    page.window.left = page.window.top = 0
    page.window.frameless = True
    thread_safe_ui.install(page)
    back_calls = []
    root, refresh = ui.build_screenshot_gallery_tab(page, on_back=lambda e: back_calls.append(True))
    page.add(root)
    thread_safe_ui.mark_mounted(page)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cubeon-native-screenshots-') as folder:
        ui.store.SCREENSHOTS_DIR = folder
        ui.store._RENDER_CACHE_DIR = str(Path(folder) / 'renders')
        ui.store._folders = lambda: {'': folder}
        for i in range(8):
            # Deliberately synthetic frames, including a wide aspect ratio,
            # let the native probe show thumbnail/preview sizing and clipping.
            image = Image.new('RGB', (1600, 900), (54 + 8 * i, 92 + 5 * i, 118 + 5 * i))
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 580, 1600, 900), fill=(36, 76 + 8 * i, 42))
            draw.polygon([(0, 620), (380, 230 + 20 * i), (720, 620)], fill=(56, 88, 55))
            draw.polygon([(560, 620), (1080, 180 + 25 * i), (1600, 620)], fill=(77, 103, 69))
            draw.rectangle((1220, 70, 1340, 190), fill=(216, 200, 133))
            draw.text((70, 720), f'Screenshot fixture {i + 1}', fill='white', font_size=44)
            image.save(Path(folder) / f'2026-11-16_capture_{i + 1:02}.png')
        try:
            await asyncio.sleep(.5)
            refresh()
            scans = inspect.getclosurevars(refresh).nonlocals['scans']
            values = inspect.getclosurevars(scans.apply).nonlocals
            render = inspect.getclosurevars(values['_render_list']).nonlocals
            for _ in range(50):
                await asyncio.sleep(.1)
                if len(render['thumb_column'].controls) == 8:
                    break
            assert len(render['thumb_column'].controls) == 8
            async def capture(name, width):
                await asyncio.sleep(.8)
                ImageGrab.grab(xdisplay=os.environ['DISPLAY']).crop(
                    (0, 0, width, 720)).save(OUT / f'{name}.png')
                print('CAPTURE:', name, flush=True)
            await capture('wide', 1280)
            original = tuple(render['thumb_column'].controls)
            render['thumb_column'].controls[-1].on_click(None)
            await capture('wide-last-selected', 1280)
            assert tuple(render['thumb_column'].controls) == original
            selected = values['state']['selected']
            for width in (840, 480):
                page.window.width = width
                page.update()
                await capture(f'width-{width}', width)
                assert render['thumb_column'].horizontal == (width < 680)
                assert values['state']['selected'] == selected
                assert tuple(render['thumb_column'].controls) == original
            root.controls[0].controls[0].on_click(None)
            assert back_calls == [True]
            ui.store.list_screenshots = lambda: []
            refresh()
            await capture('empty-480', 480)
            assert values['state']['selected'] is None
            assert render['copy_button'].disabled
            print('PASS: compact native preview, retained selection/cards, Back and empty state', flush=True)
            completed = True
        finally:
            await page.window.close()


if __name__ == '__main__':
    ft.run(main, assets_dir=str(ROOT / 'assets'))
    sys.exit(0 if completed else 1)
