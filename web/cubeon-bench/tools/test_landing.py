#!/usr/bin/env python3
"""Capture real editor assets and verify the Three.js landing page in isolation."""
import argparse
import importlib.util
import io
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bench_serve', ROOT / 'tools/serve.py')
serve = importlib.util.module_from_spec(spec)
spec.loader.exec_module(serve)


class Handler(serve.Handler):
    def log_message(self, *_):
        pass


def capture_editor(browser, url):
    assets = ROOT / 'landing-assets'
    assets.mkdir(exist_ok=True)
    context = browser.new_context(viewport={'width':1440,'height':900},color_scheme='light')
    page = context.new_page()
    page.goto(url + 'workspace', wait_until='domcontentloaded')
    page.wait_for_function('window.CB && window.Ed')
    page.evaluate('async()=>{await CB.ready;CB.D.set.calm=true;await enterApp({name:"Pixel maker"})}')
    page.locator('#home-grid .first-project').click()
    page.locator('#mn').fill('A little greener')
    page.locator('#mcreate').click()
    page.wait_for_function('document.querySelector("#edName").textContent==="A little greener" && document.querySelector("#edArea").style.display!=="none"')

    page.locator('#textureGuide summary').click()

    def save(name):
        page.wait_for_function('document.querySelector("#edGrid .tx[aria-pressed=true] canvas[data-texture-state=ready]")')
        page.locator('#edSave[data-state="saved"]').wait_for()
        page.evaluate('document.querySelectorAll("#toast,#packTask,#workspaceTask").forEach(e=>e.style.visibility="hidden")')
        png = page.screenshot()
        Image.open(io.BytesIO(png)).save(assets / ('editor-' + name + '.webp'), 'WEBP', quality=91, method=6)
        page.evaluate('document.documentElement.dataset.theme="dark"')
        Image.open(io.BytesIO(page.screenshot())).save(assets / ('editor-' + name + '-dark.webp'), 'WEBP', quality=91, method=6)
        page.evaluate('document.documentElement.dataset.theme="light"')

    save('draw')
    page.locator('#animationTab').click()
    page.locator('#animCreate').click()
    page.locator('[data-anim-action="add"]').click()
    page.locator('#animFrames [data-frame="1"]').click()
    page.locator('#animSeconds').fill('0.2')
    page.locator('#animSeconds').press('Tab')
    save('animate')
    page.locator('#edQ').fill('block/cactus_top')
    page.locator('#edRes button[data-id="block/cactus_top"]').click()
    page.wait_for_function('document.querySelector("#canvasTextureName").textContent==="Cactus Top"')
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#pvW .pv-face") && document.querySelector("#pvT").textContent==="Cactus Top"')
    for _ in range(4):
        page.keyboard.press('Equal')
    save('preview')
    context.close()
    print('Captured actual Draw, Animate, and Preview assets:', assets, flush=True)


def run(browser, url, artifacts):
    context = browser.new_context(viewport={'width':1440,'height':1000},reduced_motion='reduce')
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda r: requests.append(r.url))
    page.goto(url, wait_until='networkidle')
    page.wait_for_selector('.stage')
    assert page.locator('h1').inner_text() == 'Draw, animate, preview.'
    assert page.locator('button.btn:disabled').count() == 2
    assert page.locator('button.btn:disabled').all_inner_texts() == ['Google sign-in · Coming soon'] * 2
    assert page.locator('a[href="workspace"]').filter(has_text='continue as guest').count() == 2
    assert page.locator('a[href="landing"].brand').count() == 2
    assert page.locator('.links a[href="#editor"], .links a[href="#inside"], .links a[href="#faq"]').count() == 3
    assert page.locator('body').evaluate('e=>e.scrollWidth<=innerWidth')
    assert page.locator('.shot img').count() == 6
    assert page.locator('.shot img').evaluate_all('''async images=>{
      await Promise.all(images.map(image=>{image.loading='eager';return image.decode();}));
      return images.every(image=>image.naturalWidth===1440 && image.naturalHeight===900);
    }''')
    page.screenshot(path=str(artifacts / 'landing-desktop.png'))
    page.locator('.slot').nth(1).click()
    assert page.locator('#dt').inner_text() == 'Animation frames'
    assert 'play the loop' in page.locator('#dp').inner_text()
    page.locator('button[data-th="light"]').click()
    assert page.locator('#editor').evaluate('e=>e.classList.contains("light")')
    assert page.locator('button[data-th="light"]').get_attribute('aria-pressed') == 'true'
    page.locator('button[data-th="dark"]').click()
    assert not page.locator('#editor').evaluate('e=>e.classList.contains("light")')
    page.locator('#faq details').nth(1).locator('summary').click()
    assert 'Google sign-in is coming soon' in page.locator('#faq details').nth(1).inner_text()
    page.locator('#faq details').nth(3).locator('summary').click()
    assert 'Import a skin PNG' in page.locator('#faq details').nth(3).inner_text()
    page.screenshot(path=str(artifacts / 'landing-full.png'), full_page=True)
    origin = url.split('/cubeon-bench/')[0]
    assert all(r.startswith(url) or r == origin + '/_vercel/insights/script.js' or r.startswith('data:') for r in requests), requests
    page.wait_for_function('navigator.serviceWorker && navigator.serviceWorker.controller', timeout=30000)
    context.set_offline(True)
    page.goto(url + 'landing.html?from=bookmark#faq', wait_until='domcontentloaded')
    assert page.url == url + 'landing?from=bookmark#faq'
    assert page.locator('h1').inner_text() == 'Draw, animate, preview.'
    page.locator('a[href="workspace"]').filter(has_text='continue as guest').first.click()
    page.wait_for_url(url + 'workspace')
    page.wait_for_function('window.CB && window.Ed')
    assert page.locator('#guest').is_visible()
    page.goto(url + 'workspace.html?from=install', wait_until='domcontentloaded')
    assert page.url == url + 'workspace?from=install'
    context.set_offline(False)
    context.close()

    phone = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,reduced_motion='reduce')
    mobile = phone.new_page()
    mobile.on('pageerror', lambda e: errors.append(str(e)))
    mobile.goto(url, wait_until='networkidle')
    assert mobile.locator('body').evaluate('e=>e.scrollWidth<=innerWidth')
    mobile.screenshot(path=str(artifacts / 'landing-mobile.png'))
    mobile.screenshot(path=str(artifacts / 'landing-mobile-full.png'),full_page=True)
    assert mobile.locator('button.btn:disabled').count() == 2
    assert mobile.locator('a[href="workspace"]').filter(has_text='continue as guest').count() == 2
    phone.close()

    fallback = browser.new_context(viewport={'width':1440,'height':900},java_script_enabled=False)
    static = fallback.new_page()
    static.goto(url + 'landing.html?from=bookmark#faq', wait_until='networkidle')
    assert static.url == url + 'landing?from=bookmark#faq'
    assert static.locator('.stairs .word').first.is_visible()
    assert static.locator('.step').first.evaluate('e=>getComputedStyle(e).animationName') == 'none'
    assert static.locator('button.btn:disabled').count() == 2
    assert static.locator('a[href="workspace"]').filter(has_text='continue as guest').count() == 2
    fallback.close()
    assert not errors, errors
    print('PASS: supplied landing design, local assets and offline cache, responsive layout, disabled Google sign-in, guest links, interactive inventory, theme controls, FAQ and no-JS fallback', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--capture-editor', action='store_true')
    parser.add_argument('--artifacts',default='/tmp/cubeon-bench-landing')
    args = parser.parse_args()
    artifacts = Path(args.artifacts);artifacts.mkdir(parents=True,exist_ok=True)
    candidates = [*Path.home().glob('.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell'),Path('/opt/google/chrome/chrome')]
    executable = next(str(p) for p in candidates if p.exists())
    server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox','--disable-dev-shm-usage','--disable-crashpad-for-testing','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
            try:
                url = f'http://127.0.0.1:{server.server_port}/cubeon-bench/'
                if args.capture_editor: capture_editor(browser,url)
                run(browser,url,artifacts)
            finally:
                browser.close()
    finally:
        server.shutdown();server.server_close()


if __name__ == '__main__':
    main()
