"""Inspect the compact Mods toolbar in an isolated native Flet window.

Run with xvfb-run and the pinned Flet environment. Captures stay ignored in
archive/ui-captures/mods-header; reads, writes and catalogue calls are stubbed.
"""
import asyncio
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT)]
os.environ.setdefault('LIBGL_ALWAYS_SOFTWARE', '1')
os.environ.setdefault('GALLIUM_DRIVER', 'llvmpipe')
import _sandbox_home
_sandbox_home.isolate()
import _fuzz_common as fz
import flet as ft
from PIL import ImageGrab
from cubeon import thread_safe_ui
from cubeon.theme import THEME, FONT_URLS, section_label, apply_page_theme
from test_content_install_feedback import functions, env
from ui.mods_tab import build_mods_tab

OUT = ROOT / 'archive/ui-captures/mods-header'
completed = False


async def main(page):
    global completed
    stubs = fz.install_safe_stubs()
    projects = [dict(project_id=f'mod-{i}', slug=f'mod-{i}',
                     title=title, description='A community mod for Minecraft.',
                     author='Community', downloads=123456)
                for i, title in enumerate(('Sodium', 'Lithium', 'Iris Shaders',
                                            'Mod Menu', 'JEI', "Xaero's Minimap"))]
    stubs.core.get_recommended_mods = lambda **kw: [dict(m) for m in projects]
    stubs.core.search_mods = lambda *a, **kw: [dict(m) for m in projects]
    stubs.core.get_mod_icons = lambda *a, **kw: {}
    stubs.core.list_mods = lambda *a, **kw: [dict(
        filename='sodium.jar', slug='sodium', display_name='Sodium',
        size_kb=1200, enabled=True)]
    import ui.mods_tab as mods_ui
    mods_ui.check_content = lambda target: dict(unfixed=[], elapsed=.01)
    page.title = 'Cubeon Mods Header Check'
    page.bgcolor = THEME['BG']
    page.fonts = FONT_URLS
    apply_page_theme(page)
    page.padding = 12
    page.window.width, page.window.height = 1280, 720
    page.window.left = page.window.top = 0
    page.window.frameless = True
    thread_safe_ui.install(page)
    state = dict(selected_mc_version='1.21.11', mod_loader='fabric')
    root, refresh, load, profile = build_mods_tab(
        page, {}, state, ft.Dropdown(value='fabric-loader-0.18.4-1.21.11'),
        section_label=section_label,
        modpacks_content=ft.Container(ft.Text('Modpacks fixture'), expand=True), **THEME)
    fns = functions(refresh, load, profile,
                    *[getattr(c, 'on_click', None) for c in fz.walk(root)])
    page.add(root)
    thread_safe_ui.mark_mounted(page)
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        await asyncio.sleep(.6)
        # Run the snapshot/catalogue paths as real background requests.
        refresh(background=True)
        load()
        async def capture(name, width=1280):
            await asyncio.sleep(.8)
            ImageGrab.grab(xdisplay=os.environ['DISPLAY']).crop(
                (0, 0, width, 720)).save(OUT / f'{name}.png')
            print('CAPTURE:', name, flush=True)
        await capture('wide-browse')
        search = env(fns['_sync_view_hosts'])
        browse_host, installed_host = search['browse_search_host'], search['installed_search_host']
        field = browse_host.content
        fns['on_view_change']('installed')
        assert not browse_host.visible and browse_host.disabled
        assert installed_host.visible and not installed_host.disabled
        await capture('wide-installed')
        fns['on_view_change']('browse')
        assert search['search_port'].controls == [browse_host, installed_host]
        assert browse_host.content is field and browse_host.visible
        root.select_content_type('resourcepack')
        await capture('wide-resourcepacks')
        root.select_content_type('shader')
        await capture('wide-shaders')
        root.select_content_type('mod')
        field.value = 'a long search query that should stay inside the compact toolbar'
        field.on_submit(None)
        for width in (840, 480):
            page.window.width = width
            page.update()
            await capture(f'browse-{width}', width)
            assert browse_host.content is field and field.value.startswith('a long search')
            fns['on_view_change']('installed')
            await capture(f'installed-{width}', width)
            fns['on_view_change']('browse')
        print('PASS: retained search controls, view/type switches, wide and narrow native layouts', flush=True)
        completed = True
    finally:
        await page.window.close()


if __name__ == '__main__':
    ft.run(main, assets_dir=str(ROOT / 'assets'))
    sys.exit(0 if completed else 1)
