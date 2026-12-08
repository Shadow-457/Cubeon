#!/usr/bin/env python3
"""Offline crawl checks for production canonical URLs and discoverable pages."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import struct
import unittest
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from prepare_website_faq import Answers
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'
ORIGIN = 'https://www.ylet.online'


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.meta, self.canonicals, self.links, self.headings, self.schemas = {}, [], [], [], []
        self.favicons = []
        self.images = []
        self.language = None
        self.title = ''
        self.active = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'html':
            self.language = attrs.get('lang')
        if tag == 'meta':
            key = attrs.get('name') or attrs.get('property')
            self.meta.setdefault(key, []).append(attrs.get('content', ''))
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonicals.append(attrs.get('href'))
        if tag == 'link' and attrs.get('rel') == 'icon':
            self.favicons.append(attrs)
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'img':
            self.images.append(attrs)
        if tag == 'title':
            self.active = 'title'
        if tag == 'h1':
            self.headings.append('')
            self.active = 'h1'
        if tag == 'script' and attrs.get('type') == 'application/ld+json':
            self.schemas.append('')
            self.active = 'schema'

    def handle_endtag(self, tag):
        if tag in ('title', 'h1', 'script'):
            self.active = None

    def handle_data(self, data):
        if self.active == 'title':
            self.title += data
        elif self.active == 'h1':
            self.headings[-1] += data
        elif self.active == 'schema':
            self.schemas[-1] += data


class SEOTests(unittest.TestCase):
    def setUp(self):
        self.pages = {path.stem: Page(path.read_text()) for path in WEB.glob('*.html')
                      if not re.fullmatch(r'google[0-9a-f]+', path.stem)}
        self.bench = Page((WEB / 'cubeon-bench/index.html').read_text())

    def test_canonical_inventory_and_sitemap(self):
        expected = set()
        titles, descriptions = [], []
        for key, page in {**self.pages, 'cubeon-bench': self.bench}.items():
            with self.subTest(page=key):
                if key.isdigit():
                    self.assertIn('noindex', ','.join(page.meta.get('robots', [])))
                    continue
                url = ORIGIN + ('/' if key == 'index' else '/' + key)
                expected.add(url)
                self.assertEqual(page.canonicals, [url])
                self.assertEqual(page.meta['og:url'], [url])
                self.assertEqual(page.meta['og:site_name'], ['Cubeon Launcher'])
                self.assertNotIn('noindex', ','.join(page.meta.get('robots', [])))
                self.assertEqual(len(page.headings), 1)
                self.assertTrue(page.title.strip())
                self.assertEqual(len(page.meta['description']), 1)
                titles.append(page.title)
                descriptions.append(page.meta['description'][0])
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(len(descriptions), len(set(descriptions)))
        sitemap = ET.parse(WEB / 'sitemap.xml')
        locations = [entry.text for entry in sitemap.findall('./{*}url/{http://www.sitemaps.org/schemas/sitemap/0.9}loc')]
        self.assertEqual(len(locations), len(set(locations)))
        self.assertEqual(set(locations), expected)
        # Error pages, API routes, redirect-only downloads and personal log fragments stay out.
        self.assertTrue(all(not urlsplit(url).query and not urlsplit(url).fragment for url in locations))
        robots = (WEB / 'robots.txt').read_text()
        # Python 3.12's robots parser takes the first matching rule.
        self.assertIn('User-agent: *\nDisallow: /api/\nAllow: /', robots)
        self.assertIn('Sitemap: ' + ORIGIN + '/sitemap.xml', robots)

    def test_image_discovery_matches_visible_page_content(self):
        """Every sitemap image appears in ordinary HTML on its associated page."""
        namespace = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9',
                     'image': 'http://www.google.com/schemas/sitemap-image/1.1'}
        sitemap = ET.parse(WEB / 'sitemap.xml')
        images = []
        for page in sitemap.findall('s:url', namespace):
            page_url = page.find('s:loc', namespace).text
            page_key = urlsplit(page_url).path.strip('/') or 'index'
            html = self.bench if page_key == 'cubeon-bench' else self.pages[page_key]
            for image in page.findall('image:image', namespace):
                location = image.find('image:loc', namespace)
                self.assertIsNotNone(location)
                url = urlsplit(location.text)
                self.assertEqual(url.scheme + '://' + url.netloc, ORIGIN)
                self.assertFalse(url.query or url.fragment)
                file = WEB / url.path.lstrip('/')
                self.assertTrue(file.is_file(), location.text)
                self.assertIn(file.suffix, ('.png', '.webp'))
                matches = [img for img in html.images if urljoin(page_url, img.get('src', '')) == location.text]
                self.assertEqual(len(matches), 1, (page_url, location.text))
                displayed, = matches
                self.assertGreater(len(displayed.get('alt', '').strip()), 25)
                self.assertGreater(int(displayed['width']), 0)
                self.assertGreater(int(displayed['height']), 0)
                self.assertEqual(displayed['loading'], 'lazy')
                self.assertIn(displayed['src'], html.links, 'A full-size image link must be available')
                # Deprecated caption/title tags are no longer read by Google.
                self.assertEqual([child.tag for child in image], ['{' + namespace['image'] + '}loc'])
                if '/screenshots/' in url.path:
                    self.assertRegex(file.name, r'^cubeon-[a-z-]+\.png$')
                    data = file.read_bytes()
                    self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
                    width, height = struct.unpack('>II', data[16:24])
                    self.assertGreaterEqual(width, 1000)
                    self.assertGreaterEqual(height, 500)
                    self.assertIn(b'Title\x00', data)
                    self.assertIn(b'Description\x00', data)
                    self.assertNotIn(b'eXIf', data)
                images.append(location.text)
        self.assertEqual(len(images), 12)
        self.assertEqual(len(images), len(set(images)))
        public_copies = {ORIGIN + '/' + str(file.relative_to(WEB))
                         for file in (WEB / 'assets/screenshots').glob('*.png')}
        self.assertTrue(public_copies.issubset(set(images)), 'Every public copy must be discoverable')
        self.assertEqual(len(self.pages['docs'].images) - 2, 12)  # Two brand icons outside the gallery.
        for url in images:
            preview = WEB / 'assets/screenshots/previews' / (Path(urlsplit(url).path).stem + '.webp')
            data = preview.read_bytes()
            self.assertEqual(data[:4], b'RIFF')
            self.assertEqual(data[8:12], b'WEBP')

    def test_search_favicon_is_a_crawlable_cube_bitmap(self):
        # Google Search's favicon formats exclude SVG. Every page supplies
        # the same stable PNG URL, and the conventional ICO fallback exists.
        for key, page in self.pages.items():
            with self.subTest(page=key):
                self.assertEqual(len(page.favicons), 1)
                icon, = page.favicons
                self.assertEqual(icon['href'], '/assets/favicon.png')
                self.assertEqual(icon['type'], 'image/png')
                self.assertEqual(icon['sizes'], '256x256')
        data = (WEB / 'assets/favicon.png').read_bytes()
        self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        self.assertEqual(struct.unpack('>II', data[16:24]), (256, 256))
        self.assertEqual(data, (ROOT / 'assets/icon_256.png').read_bytes())
        fallback = (WEB / 'favicon.ico').read_bytes()
        self.assertEqual(fallback[:4], b'\x00\x00\x01\x00')
        self.assertEqual(fallback, (ROOT / 'assets/icon.ico').read_bytes())
        self.assertNotIn('Disallow: /assets', (WEB / 'robots.txt').read_text())

    def test_site_is_english_only_without_language_switching(self):
        for folder in ('ar', 'ru', 'uk', 'i18n'):
            self.assertFalse((WEB / folder).exists(), folder)
        for key, page in self.pages.items():
            with self.subTest(page=key):
                self.assertEqual(page.language, 'en')
                path = WEB / f'{key}.html'
                source = path.read_text()
                for marker in ('hreflang=', 'cubeon:language', 'cubeon:auto-language',
                               'cubeon-lang', 'navigator.language', 'navigator.languages'):
                    self.assertNotIn(marker, source)
        for asset in ('site.js', 'site.css'):
            source = (WEB / 'assets' / asset).read_text()
            for marker in ('lang-menu', 'lang-list', 'cubeon-lang', 'hreflang',
                           'navigator.language', 'navigator.languages'):
                self.assertNotIn(marker, source)

    def test_retired_locale_urls_redirect_to_english_pages(self):
        for config in (ROOT / 'vercel.json', WEB / 'vercel.json'):
            redirects = {entry['source']: entry for entry in json.loads(config.read_text())['redirects']
                         if not entry.get('has')}
            for locale in ('ar', 'ru', 'uk'):
                for suffix in ('', '/index', '/index.html', '/:path*'):
                    with self.subTest(config=config, source=locale + suffix):
                        rule = redirects['/' + locale + suffix]
                        self.assertEqual(rule['destination'], '/:path*' if suffix == '/:path*' else '/')
                        self.assertTrue(rule['permanent'])

    def test_launcher_social_metadata_is_complete(self):
        for key, page in self.pages.items():
            if key.rsplit('/', 1)[-1].isdigit():
                continue
            with self.subTest(page=key):
                self.assertEqual(page.meta['og:image'], [ORIGIN + '/assets/og.png'])
                self.assertEqual(page.meta['og:image:secure_url'], page.meta['og:image'])
                self.assertEqual(page.meta['og:image:type'], ['image/png'])
                self.assertEqual(page.meta['og:image:width'], ['1200'])
                self.assertEqual(page.meta['og:image:height'], ['630'])
                self.assertEqual(page.meta['twitter:card'], ['summary_large_image'])
                for field in ('title', 'description', 'image', 'image:alt'):
                    self.assertEqual(page.meta['twitter:' + field], page.meta['og:' + field])
                self.assertEqual(page.meta['og:locale'], ['en_US'])
                self.assertNotIn('og:locale:alternate', page.meta)
                self.assertNotIn('an account name', page.meta['og:image:alt'][0])
        image = (WEB / 'assets/og.png').read_bytes()
        self.assertEqual(struct.unpack('>II', image[16:24]), (1200, 630))

    def test_bench_landing_and_workspace_are_connected(self):
        bench = WEB / 'cubeon-bench'
        for key, page in self.pages.items():
            self.assertIn('/cubeon-bench', page.links, key)
        self.assertIn('/', self.bench.links)
        self.assertIn('workspace', self.bench.links)
        self.assertNotIn('workspace.html', self.bench.links)
        self.assertEqual((bench / 'index.html').read_bytes(), (bench / 'landing.html').read_bytes())
        self.assertEqual(self.bench.favicons[0]['href'], 'icons/bench-32.png')
        self.assertEqual(self.bench.meta['og:image'], [ORIGIN + '/cubeon-bench/og.png'])
        self.assertEqual(struct.unpack('>II', (bench / 'og.png').read_bytes()[16:24]), (1200, 630))
        workspace = Page((bench / 'workspace.html').read_text())
        self.assertIn('noindex', ','.join(workspace.meta['robots']))
        self.assertEqual(workspace.canonicals, [ORIGIN + '/cubeon-bench/workspace'])
        manifest = json.loads((bench / 'manifest.webmanifest').read_text())
        self.assertEqual(manifest['start_url'], '/cubeon-bench/workspace')
        self.assertEqual(manifest['scope'], '/cubeon-bench/')
        for name in ('index', 'workspace'):
            source = (bench / f'{name}.html').read_text()
            self.assertIn('<base href="/cubeon-bench/">', source)
            self.assertEqual(source.count('/_vercel/insights/script.js'), 1)
            self.assertIn('window.vaq', source)
        for config_path in (ROOT / 'vercel.json', WEB / 'vercel.json'):
            config = json.loads(config_path.read_text())
            self.assertTrue(config['cleanUrls'])
            self.assertFalse(config['trailingSlash'])
            self.assertFalse(any('/cubeon-bench' in route['source'] for route in config['rewrites']))
            self.assertIn({'source': '/cubeon-bench.html', 'destination': '/cubeon-bench', 'permanent': True},
                          config['redirects'])

    def test_product_data_matches_visible_product(self):
        page = self.pages['index']
        self.assertIn('Cubeon', page.headings[0])
        self.assertIn('Launcher', page.headings[0])
        self.assertIn('Cubeon Launcher', page.title)
        self.assertIn('Minecraft Launcher', page.title)
        self.assertIn('Minecraft Launcher', self.pages['download'].title)
        schema, = [json.loads(value) for value in page.schemas]
        self.assertEqual(schema['@context'], 'https://schema.org')
        graph = {entry['@type']: entry for entry in schema['@graph']}
        self.assertEqual(graph['WebSite']['url'], page.canonicals[0])
        self.assertEqual(graph['WebSite']['name'], 'Cubeon Launcher')
        self.assertIn('Cubeon', graph['WebSite']['alternateName'])
        self.assertEqual(graph['Organization']['name'], 'Cubeon Launcher')
        self.assertEqual(graph['Organization']['url'], page.canonicals[0])
        self.assertEqual(graph['WebPage']['mainEntity'], {'@id': graph['SoftwareApplication']['@id']})
        product = graph['SoftwareApplication']
        self.assertTrue(product['isAccessibleForFree'])
        self.assertEqual(product['offers']['price'], '0')
        self.assertEqual(product['downloadUrl'], self.pages['download'].canonicals[0])
        self.assertNotIn('aggregateRating', product)
        self.assertNotIn('review', product)
        for asset in ['screenshot', 'image']:
            self.assertTrue((WEB / urlsplit(product[asset]).path.lstrip('/')).is_file())
        for guide in ['minecraft-launcher', 'getting-started', 'mods', 'modpacks', 'multiplayer', 'troubleshooting']:
            self.assertTrue(any(urlsplit(link).path in [guide + '.html', '/' + guide] for link in page.links))

    def test_launcher_guide_is_connected_and_has_accurate_structured_data(self):
        guide = self.pages['minecraft-launcher']
        self.assertIn('Choosing a Minecraft launcher', guide.headings[0])
        for page in ('index', 'docs', 'download', 'getting-started', 'mods', 'modpacks'):
            self.assertIn('minecraft-launcher.html', self.pages[page].links, page)
        schema, = [json.loads(value) for value in guide.schemas]
        graph = {entry['@type']: entry for entry in schema['@graph']}
        article = graph['Article']
        self.assertEqual(article['headline'], guide.headings[0])
        self.assertEqual(article['mainEntityOfPage'], {'@id': graph['WebPage']['@id']})
        self.assertEqual(article['about'], {'@id': ORIGIN + '/#launcher'})
        self.assertEqual(article['publisher'], {'@id': ORIGIN + '/#organization'})
        breadcrumbs = graph['BreadcrumbList']['itemListElement']
        self.assertEqual([entry['item'] for entry in breadcrumbs],
                         [ORIGIN + '/', ORIGIN + '/docs', guide.canonicals[0]])
        self.assertEqual([entry['position'] for entry in breadcrumbs], [1, 2, 3])
        source = (WEB / 'minecraft-launcher.html').read_text()
        for fact in ('In-Game Account Switcher', 'Bedrock is not supported',
                     'cannot guarantee higher FPS', 'free launcher does not include a Minecraft license'):
            self.assertIn(fact, source)

    def test_domain_migration_preserves_paths_and_identity(self):
        for config in [ROOT / 'vercel.json', WEB / 'vercel.json']:
            rules = json.loads(config.read_text())['redirects']
            hosts = {}
            for rule in rules:
                for condition in rule.get('has', []):
                    if condition['type'] == 'host':
                        hosts[condition['value']] = rule
            for host in ['ylet.online', 'cubeon.ylet.online']:
                with self.subTest(config=config, host=host):
                    self.assertEqual(hosts[host]['source'], '/:path*')
                    self.assertEqual(hosts[host]['destination'], ORIGIN + '/:path*')
                    self.assertTrue(hosts[host]['permanent'])
            self.assertNotIn('www.ylet.online', hosts, 'Canonical host must not redirect to itself')
        for key in self.pages:
            path = WEB / f'{key}.html'
            source = path.read_text()
            with self.subTest(page=key):
                self.assertNotIn('https://cubeon.ylet.online', source)
                self.assertNotRegex(source, r'>Ylet<|operated by Ylet|Ylet.*product')

    def test_official_product_identity_is_connected_across_pages(self):
        graphs = {}
        for key in ('index', 'about'):
            page = self.pages[key]
            schema, = [json.loads(value) for value in page.schemas]
            graphs[key] = {entry['@type']: entry for entry in schema['@graph']}
        home, about = graphs['index'], graphs['about']
        self.assertEqual(home['SoftwareApplication'], about['SoftwareApplication'])
        self.assertEqual(home['SoftwareApplication']['sameAs'], 'https://github.com/Shadow-457/Cubeon')
        self.assertEqual(about['AboutPage']['mainEntity'], {'@id': home['SoftwareApplication']['@id']})
        self.assertEqual(about['AboutPage']['url'], self.pages['about'].canonicals[0])
        self.assertEqual(home['SoftwareSourceCode']['targetProduct'], home['WebPage']['mainEntity'])
        self.assertEqual(home['SoftwareSourceCode']['codeRepository'], home['SoftwareApplication']['sameAs'])
        self.assertIn('LICENSE', home['SoftwareApplication']['license'])
        for page in ('index', 'docs'):
            self.assertIn('about.html', self.pages[page].links)
        for link in ('https://www.ylet.online/', 'https://github.com/Shadow-457/Cubeon',
                     'https://github.com/Shadow-457/Cubeon/releases/latest'):
            self.assertIn(link, self.pages['about'].links)

    def test_search_crawlers_can_read_pages_but_not_private_api(self):
        policy = RobotFileParser()
        policy.parse((WEB / 'robots.txt').read_text().splitlines())
        for crawler in ('Googlebot', 'bingbot', 'OAI-SearchBot', 'ChatGPT-User', 'Claude-SearchBot', 'Claude-User'):
            for page in ('/', '/about', '/download', '/llms.txt', '/assets/favicon.png'):
                self.assertTrue(policy.can_fetch(crawler, ORIGIN + page), (crawler, page))
            self.assertFalse(policy.can_fetch(crawler, ORIGIN + '/api/doctor'))

    def test_faq_answers_match_visible_text(self):
        source = (WEB / 'index.html').read_text()
        visible = Answers(source).answers
        schema, = self.pages['index'].schemas
        faq, = [node for node in json.loads(schema)['@graph'] if node['@type'] == 'FAQPage']
        self.assertEqual(faq['mainEntity'], visible)
        self.assertGreaterEqual(len(visible), 10)
        self.assertEqual(faq['about'], {'@id': ORIGIN + '/#launcher'})
        self.assertEqual(visible[0]['name'], 'What is Cubeon Launcher?')
        self.assertIn('Minecraft Java Edition', visible[0]['acceptedAnswer']['text'])
        self.assertIn('GPL-3.0', visible[0]['acceptedAnswer']['text'])

    def test_plain_text_project_guide_uses_public_official_sources(self):
        guide = (WEB / 'llms.txt').read_text()
        self.assertTrue(guide.startswith('# Cubeon Launcher\n'))
        self.assertIn('GPL-3.0', guide)
        self.assertIn('local/offline', guide)
        self.assertIn('In-Game Account Switcher', guide)
        self.assertIn('/llms.txt', self.pages['about'].links)
        urls = re.findall(r'\]\((https://[^)]+)\)', guide)
        self.assertGreaterEqual(len(urls), 15)
        for url in urls:
            parts = urlsplit(url)
            self.assertIn(parts.netloc, ('www.ylet.online', 'github.com', 'discord.gg'))
            if parts.netloc == 'www.ylet.online':
                stem = parts.path.strip('/') or 'index'
                page = self.bench if stem == 'cubeon-bench' else self.pages.get(stem)
                self.assertIsNotNone(page, url)
                self.assertNotIn('noindex', ','.join(page.meta['robots']))


    def test_analytics_is_disclosed_and_wired(self):
        """Every content page loads the counter; the policy pages explain it.

        Status pages (403/404/...) are numeric and served during outages, so
        they are not instrumented. Adding a page without the snippet would make
        its traffic invisible; dropping the disclosure would make the privacy
        page untrue - both are regressions worth failing on.
        """
        snippet = '/_vercel/insights/script.js'
        for key in self.pages:
            if key.isdigit():
                continue
            with self.subTest(page=key):
                source = (WEB / f'{key}.html').read_text()
                self.assertEqual(source.count(snippet), 1)
                self.assertIn('window.vaq', source)
        for policy in ('privacy', 'cookies'):
            text = (WEB / f'{policy}.html').read_text()
            with self.subTest(policy=policy):
                self.assertIn('Vercel Web Analytics', text)
                self.assertIn('24 hours', text)


if __name__ == '__main__':
    unittest.main()
