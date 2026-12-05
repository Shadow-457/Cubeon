"""Optional offline Chromium review of the search-focused homepage/download copy."""
import os
from pathlib import Path
from urllib.parse import urlsplit, unquote
from playwright.sync_api import sync_playwright, expect
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def main():
    with Image.open(ROOT / 'web/assets/cubeon-play.webp') as original:
        play_size = list(original.size)
    captures = ROOT / 'archive/ui-captures'
    captures.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        executable = os.environ.get('CUBEON_TEST_CHROMIUM')
        browser = p.chromium.launch(headless=True, **({'executable_path': executable} if executable else {}))
        online = {'value': 1}

        def route(request):
            url = request.request.url
            if url.startswith('https://cubeon-downloads.'):
                request.fulfill(json={'count': 0})
                return
            if url == 'https://cubeon-friends.hamza-457-shahbaz.workers.dev/online':
                if online['value'] is None:
                    request.fulfill(status=503, headers={'Access-Control-Allow-Origin': '*'})
                else:
                    request.fulfill(json={'online': online['value']},
                                    headers={'Access-Control-Allow-Origin': '*'})
                return
            if not url.startswith('https://cubeon.test/'):
                request.abort()
                return
            path = urlsplit(url).path.lstrip('/') or 'index.html'
            if (ROOT / 'web' / path).is_dir():
                path += '/index.html'
            elif not Path(path).suffix:
                path += '.html'
            file = ROOT / 'web' / path
            request.fulfill(path=str(file)) if file.is_file() else request.fulfill(status=404, body='Not found')

        for width in [1440, 768, 390, 320]:
            page = browser.new_page(viewport={'width': width, 'height': 1000}, reduced_motion='reduce')
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', route)
            for path in ['/?time=day', '/download', '/about', '/docs', '/minecraft-launcher']:
                page.goto('https://cubeon.test' + path)
                page.evaluate('document.fonts.ready')
                expect(page.locator('link[rel="icon"]')).to_have_attribute('href', '/assets/favicon.png')
                assert page.evaluate('''async () => {
                    const icon = new Image();
                    icon.src = document.querySelector('link[rel="icon"]').href;
                    await icon.decode();
                    return icon.naturalWidth === 256 && icon.naturalHeight === 256;
                }'''), (width, path, 'favicon failed to load')
                expect(page.locator('h1')).to_contain_text('Choosing a Minecraft launcher' if path == '/minecraft-launcher' else 'Cubeon')
                if path == '/minecraft-launcher':
                    expect(page.locator('table caption')).to_have_text('Launcher requirements and Cubeon support')
                    expect(page.locator('article a[href="download.html"]').last).to_be_visible()
                    expect(page.locator('link[rel="canonical"]')).to_have_attribute('href', 'https://www.ylet.online/minecraft-launcher')
                if path == '/docs':
                    recovery = page.locator('#guide-recovery-mods')
                    expect(recovery.locator('h2')).to_have_text('Recovery mods')
                    recovery.screenshot(path=str(captures / ('recovery-mods-' + str(width) + '.png')))
                    links = recovery.locator('a[download]')
                    expected_jars = {jar.name for jar in (ROOT / 'assets/jars').glob('cubeon-client-*.jar')}
                    assert {link.get_attribute('download') for link in links.all()} == expected_jars
                    for link in links.all():
                        url = urlsplit(link.get_attribute('href'))
                        assert url.netloc == 'github.com'
                        assert unquote(url.path).endswith('/v1.4.0/' + link.get_attribute('download'))
                    # Native accordions must work by keyboard and expose every download.
                    closed = recovery.locator('details').nth(1)
                    closed.locator('summary').focus()
                    closed.locator('summary').press('Enter')
                    expect(closed).to_have_attribute('open', '')
                    for group in recovery.locator('details').all():
                        if group.get_attribute('open') is None:
                            group.locator('summary').click()
                    for link in links.all():
                        link.scroll_into_view_if_needed()
                        expect(link).to_be_visible()
                    assert recovery.evaluate('(e) => e.scrollWidth <= e.clientWidth + 1'), (width, 'recovery section overflow')
                    page.locator('#docsSearch').fill('recovery mods')
                    expect(recovery).to_be_visible()
                    expect(page.locator('a.docs-nav-link[href="#guide-recovery-mods"]')).to_be_visible()
                    expect(page.locator('#guide-getting-started')).to_be_hidden()
                    page.locator('#docsSearchClear').click()
                    expect(page.locator('.docs-gallery figure')).to_have_count(12)
                    for screenshot in page.locator('.docs-gallery img').all():
                        screenshot.scroll_into_view_if_needed()
                        expect(screenshot).to_be_visible()
                        expect(screenshot).to_have_js_property('complete', True)
                        expect(screenshot).not_to_have_js_property('naturalWidth', 0)
                        assert screenshot.evaluate('''async (img) => {
                            await img.decode();
                            return img.naturalWidth > 0 && img.naturalWidth <= 900 &&
                                img.currentSrc.includes('/screenshots/previews/') &&
                                img.clientWidth <= innerWidth && img.clientHeight > 0;
                        }'''), (width, 'gallery preview did not load')
                    page.evaluate('scrollTo(0, 0)')
                name = 'home' if path.startswith('/?') else path.lstrip('/')
                page.screenshot(path=str(captures / ('seo-' + name + '-' + str(width) + '.png')), full_page=True)
                if page.evaluate('document.documentElement.scrollWidth > innerWidth + 1'):
                    print(page.evaluate('''() => [...document.querySelectorAll('body *')].map(e=>({tag:e.tagName,cls:e.className,text:e.textContent.slice(0,80),right:e.getBoundingClientRect().right})).filter(e=>e.right>innerWidth+1).slice(0,15)'''))
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth + 1'), (width, path, 'horizontal overflow')
                assert page.locator('h1').evaluate('(e) => e.scrollWidth <= e.clientWidth + 1'), (width, path, 'heading clipped')
                if path.startswith('/?'):
                    expect(page.locator('[data-online-count]')).to_have_text('1 player online in Cubeon')
                    assert page.locator('.hero .shot img').evaluate('''async (img, size) => {
                        await img.decode();
                        return img.currentSrc.endsWith('/assets/cubeon-play.webp') &&
                            img.naturalWidth === size[0] && img.naturalHeight === size[1] &&
                            Math.abs(img.width / img.height - size[0] / size[1]) < 0.01;
                    }''', play_size), (width, 'WebP hero failed to load')
                    expect(page.locator('.sign .lede')).to_contain_text('Minecraft Java Edition launcher')
                    expect(page.locator('link[rel="canonical"]')).to_have_attribute('href', 'https://www.ylet.online/')
                    expect(page.locator('.sign .pane.on .btn')).to_be_visible()
                    page.locator('[data-pick="mac"]').click()
                    expect(page.locator('.sign .pane.on .btn')).to_be_enabled()
                    expect(page.locator('.sign .pane.on .btn')).to_have_attribute('href', '/macosarm64download')
                    expect(page.locator('.sign .pane.on a[href="/macosx64download"]')).to_have_count(1)
                    question = page.locator('#what-is-cubeon-launcher .q-a')
                    question.click()
                    expect(question).to_have_attribute('aria-expanded', 'true')
                    expect(page.locator('#what-is-cubeon-launcher .q-body p')).to_be_visible()
                    expect(page.locator('#what-is-cubeon-launcher .q-body')).to_contain_text('GPL-3.0')
                    carousel = page.get_by_role('region', name='Cubeon screenshots')
                    track = carousel.locator('.sl-track')
                    expect(track.locator('figure')).to_have_count(11)
                    track.press('ArrowRight')
                    expect(carousel.locator('.sl-dot').nth(1)).to_have_attribute('aria-current', 'true')
                    carousel.get_by_role('button', name='Slide 11: In game').click()
                    expect(carousel.locator('.sl-dot').last).to_have_attribute('aria-current', 'true')
                    expect(track.locator('img').last).not_to_have_js_property('naturalWidth', 0)
                if path == '/about':
                    expect(page.locator('link[rel="canonical"]')).to_have_attribute('href', 'https://www.ylet.online/about')
                    expect(page.locator('.project-facts')).to_contain_text('Minecraft Java Edition')
            assert not errors, errors
            page.close()
        page = browser.new_page(reduced_motion='reduce')
        page.route('**/*', route)
        page.goto('https://cubeon.test/')
        count = page.locator('[data-online-count]')
        expect(count).to_be_visible()
        online['value'] = None
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(count).to_be_hidden()
        online['value'] = 0
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(count).to_be_visible()
        expect(count).to_have_text('0 players online in Cubeon')
        page.close()
        # Retired browser preferences and a foreign browser locale must leave
        # English pages in place, with working shared controls.
        for width in [1440, 390, 320]:
            context = browser.new_context(viewport={'width': width, 'height': 1000},
                                          locale='ar', reduced_motion='reduce')
            context.add_init_script("localStorage.setItem('cubeon-lang', 'ar')")
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', route)
            for path in ['/docs', '/minecraft-launcher', '/?time=night', '/download']:
                page.goto('https://cubeon.test' + path)
                expect(page.locator('html')).to_have_attribute('lang', 'en')
                expect(page.locator('.lang-menu')).to_have_count(0)
                assert page.url == 'https://cubeon.test' + path
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth + 1'), (width, path)
                if path == '/docs':
                    expect(page.locator('#guide-recovery-mods h2')).to_have_text('Recovery mods')
                    expect(page.locator('#guide-recovery-mods a[download]')).to_have_count(25)
                if path == '/minecraft-launcher':
                    expect(page.locator('table tbody tr')).to_have_count(6)
                    expect(page.locator('article')).to_contain_text('Microsoft')
                if path.startswith('/?'):
                    expect(page.locator('.sign .pane.on .btn')).to_be_visible()
            assert not errors, errors
            context.close()
        for width in (1440, 881, 390):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
            page.route('**/*', route)
            page.goto('https://cubeon.test/')
            if width < 881:
                page.locator('#navToggle').click()
            bench_link = page.locator('#navSlots').get_by_role('link', name='Bench', exact=True)
            expect(bench_link).to_be_visible()
            assert page.locator('.navbar').evaluate('header => header.scrollWidth <= innerWidth')
            bench_link.click()
            expect(page).to_have_url('https://cubeon.test/cubeon-bench')
            expect(page.locator('h1')).to_be_visible()
            page.get_by_role('link', name='Open Bench').first.click()
            expect(page).to_have_url('https://cubeon.test/cubeon-bench/workspace.html')
            page.wait_for_function('window.CB && window.Ed && window.Workspace')
            page.close()
        page = browser.new_page(java_script_enabled=False)
        page.route('**/*', route)
        page.goto('https://cubeon.test/')
        expect(page.locator('h1')).to_contain_text('Cubeon')
        expect(page.locator('.sign .lede')).to_contain_text('Minecraft Java Edition launcher')
        expect(page.locator('a[href="mods.html"]').first).to_be_visible()
        expect(page.locator('a[href="about.html"]').first).to_be_visible()
        expect(page.locator('#what-is-cubeon-launcher .q-body p')).to_be_visible()
        expect(page.locator('#cubeon-supported-loaders .q-body p')).to_be_visible()
        expect(page.locator('#cubeon-supported-loaders .q-body')).to_contain_text('NeoForge')
        expect(page.locator('#choosing-minecraft-launcher .q-body p')).to_be_visible()
        expect(page.locator('#choosing-minecraft-launcher a[href="/minecraft-launcher"]')).to_be_visible()
        page.goto('https://cubeon.test/minecraft-launcher')
        expect(page.locator('h1')).to_contain_text('Choosing a Minecraft launcher')
        expect(page.locator('table tbody tr')).to_have_count(6)
        expect(page.locator('article')).to_contain_text('Microsoft sign-in through In-Game Account Switcher')
        page.goto('https://cubeon.test/about')
        expect(page.locator('.project-facts')).to_contain_text('Shadow-457/Cubeon')
        expect(page.locator('.project-facts a[href="https://github.com/Shadow-457/Cubeon"]').first).to_be_visible()
        expect(page.locator('a[href="/llms.txt"]')).to_be_visible()
        page.goto('https://cubeon.test/docs')
        expect(page.locator('#guide-recovery-mods a[download]')).to_have_count(25)
        page.locator('#guide-recovery-mods details').nth(1).locator('summary').click()
        expect(page.locator('#guide-recovery-mods a[download]').nth(5)).to_be_visible()
        expect(page.locator('.docs-gallery img')).to_have_count(12)
        expect(page.locator('.docs-gallery img').first).to_have_attribute('alt', 'Cubeon Launcher Play screen with Minecraft version selection and the Play button.')
        page.locator('.docs-gallery img').first.scroll_into_view_if_needed()
        expect(page.locator('.docs-gallery img').first).to_be_visible()
        print('PASS homepage/download/about/docs/launcher guide, WebP hero and 12 gallery images at 1440, 768, 390 and 320px, no overflow/errors, readable without JavaScript')
        browser.close()


if __name__ == '__main__':
    main()
