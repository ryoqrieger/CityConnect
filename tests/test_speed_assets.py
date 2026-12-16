"""Speed, part 3: one stylesheet, the font served from this site, and the load-ahead (prefetch) rules."""
import re
from pathlib import Path

from django.test import Client

from apps.core.components import PREFETCH_CACHE_SECONDS
from tests.base import DBTestCase, execute, login, make_mail, make_user, one

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / 'static' / 'css'
PREFETCH_HEADER = {'HTTP_SEC_PURPOSE': 'prefetch'}


class OneStylesheetTests(DBTestCase):
    def test_there_is_exactly_one_css_file(self):
        self.assertEqual([p.name for p in CSS.glob('*.css')], ['site.css'])

    def test_every_page_links_that_one_file_and_nothing_else(self):
        member = login(make_user('me', is_admin=True))
        for client, url in ((Client(), '/'), (Client(), '/login/'), (Client(), '/nope/'), (member, '/dashboard/'),
                            (member, '/groups/'), (member, '/events/'), (member, '/mail/inbox/'), (member, '/profile/'),
                            (member, '/admin-panel/')):
            html = client.get(url).content.decode()
            self.assertEqual(re.findall(r'<link[^>]+rel="stylesheet"[^>]*href="([^"]+)"', html).__len__(), 1, url)
            self.assertRegex(html, r'href="/static/css/site(\.[0-9a-f]+)?\.css"', url)
            self.assertNotRegex(html, r'googleapis|gstatic', url)

    def test_no_template_still_asks_for_a_page_stylesheet(self):
        for path in (ROOT / 'templates').rglob('*.html'):
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('extra_css', text, path.name)
            if path.name not in ('base.html', '500.html'):
                self.assertNotRegex(text, r"static 'css/", path.name)

    def test_the_standalone_500_page_uses_it_too(self):
        text = (ROOT / 'templates' / '500.html').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r"static 'css/([a-z.]+)'", text), ['site.css'])


class FontTests(DBTestCase):
    def test_every_font_file_the_css_points_to_exists_and_is_woff2(self):
        css = (CSS / 'site.css').read_text(encoding='utf-8')
        files = re.findall(r"url\('\.\./fonts/([a-z0-9-]+\.woff2)'\)", css)
        self.assertEqual(len(files), 3)
        for name in files:
            data = (ROOT / 'static' / 'fonts' / name).read_bytes()
            self.assertEqual(data[:4], b'wOF2', name)
        self.assertTrue((ROOT / 'static' / 'fonts' / 'OFL-LICENSE.txt').exists())

    def test_text_never_waits_for_the_font(self):
        self.assertEqual((CSS / 'site.css').read_text(encoding='utf-8').count('font-display: swap'), 3)

    def test_no_page_or_stylesheet_contacts_another_server_for_fonts(self):
        for path in list((ROOT / 'templates').rglob('*.html')) + [CSS / 'site.css']:
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'googleapis|gstatic|@import', path.name)

    def test_the_csp_allows_only_this_site_for_styles_and_fonts(self):
        csp = {part.split()[0]: part for part in Client().get('/').headers['Content-Security-Policy'].split('; ')}
        self.assertEqual(csp['style-src'], "style-src 'self'")
        self.assertEqual(csp['font-src'], "font-src 'self'")
        self.assertNotIn('unsafe-inline', csp['style-src'])

    def test_the_two_preloaded_fonts_are_real_files(self):
        html = Client().get('/').content.decode()
        preloads = re.findall(r'<link rel="preload" href="([^"]+)" as="font" type="font/woff2" crossorigin>', html)
        self.assertEqual(len(preloads), 2)
        for href in preloads:
            self.assertRegex(href, r'^/static/fonts/space-grotesk-(400|700)(\.[0-9a-f]+)?\.woff2$')
            name = re.sub(r'\.[0-9a-f]{12}(?=\.woff2)', '', href.rsplit('/', 1)[1])
            self.assertTrue((ROOT / 'static' / 'fonts' / name).exists(), href)


class PrefetchMarkTests(DBTestCase):
    def test_only_the_menu_links_are_marked_and_logout_never_is(self):
        member = login(make_user('me', is_admin=True))
        html = member.get('/dashboard/').content.decode()
        marked = re.findall(r'<a [^>]*data-prefetch[^>]*>', html)
        self.assertGreaterEqual(len(marked), 10)
        for tag in marked:
            self.assertIn('class="nav-item', tag)
            self.assertNotIn('logout', tag)
        self.assertNotIn('data-prefetch', re.search(r'<form[^>]*logout.*?</form>', html, re.S).group(0))
        where = [p.name for p in (ROOT / 'templates').rglob('*.html') if 'data-prefetch' in p.read_text(encoding='utf-8')]
        self.assertEqual(sorted(where), ['nav_item.html'])

    def test_opening_every_menu_page_changes_nothing(self):
        """Prefetch opens these pages without the person asking, so they may only read."""
        me = make_user('me', is_admin=True)
        other = make_user('other')
        make_mail(other, me, 'Hi')
        execute("INSERT INTO notification (recipient_id, notif_type, message, url) VALUES (%s, 'new_mail', 'm', '/mail/')",
                me['userid'])
        client = login(me)
        urls = sorted(set(re.findall(r'<a [^>]*data-prefetch[^>]*href="([^"]+)"', client.get('/dashboard/').content.decode())
                          + re.findall(r'<a [^>]*href="([^"]+)"[^>]*data-prefetch', client.get('/dashboard/').content.decode())))
        self.assertGreaterEqual(len(urls), 10, urls)
        tables = ('users', 'mail', 'notification', 'friendship', 'friendrequest', 'admin_log')

        def snapshot():
            return [one(f'SELECT COUNT(*) AS n, MD5(STRING_AGG(t::text, \'\' ORDER BY t::text)) AS h FROM {t} t') for t in tables]

        before = snapshot()
        for url in urls:
            self.assertEqual(client.get(url, **PREFETCH_HEADER).status_code, 200, url)
        self.assertEqual(snapshot(), before)
        self.assertFalse(one('SELECT is_read FROM notification')['is_read'])
        self.assertFalse(one('SELECT is_read FROM mail')['is_read'])


class PrefetchCacheTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.client = login(make_user('me'))

    def test_a_load_ahead_request_may_be_kept_for_a_few_seconds_privately(self):
        r = self.client.get('/groups/', **PREFETCH_HEADER)
        self.assertEqual(r.headers['Cache-Control'], f'private, max-age={PREFETCH_CACHE_SECONDS}')
        self.assertLessEqual(PREFETCH_CACHE_SECONDS, 5)

    def test_the_older_purpose_header_counts_too(self):
        r = self.client.get('/groups/', HTTP_PURPOSE='prefetch')
        self.assertIn('max-age', r.headers['Cache-Control'])

    def test_a_normal_page_view_is_never_cached(self):
        for url in ('/groups/', '/dashboard/', '/mail/inbox/', '/events/'):
            self.assertNotIn('Cache-Control', self.client.get(url).headers, url)

    def test_only_successful_gets_are_ever_cached(self):
        self.assertNotIn('Cache-Control', self.client.get('/no/such/page/', **PREFETCH_HEADER).headers)
        self.assertNotIn('Cache-Control', Client().get('/dashboard/', **PREFETCH_HEADER).headers)   # redirect to login
        r = self.client.post('/groups/new/', {}, **PREFETCH_HEADER)
        self.assertNotIn('max-age=3', r.headers.get('Cache-Control', ''))

    def test_a_cache_header_a_view_set_itself_is_kept(self):
        user = make_user('pic')
        r = self.client.get(f"/avatar/{user['userid']}/", **PREFETCH_HEADER)
        self.assertNotEqual(r.headers.get('Cache-Control'), f'private, max-age={PREFETCH_CACHE_SECONDS}')


class PrefetchScriptTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.js = (ROOT / 'static' / 'js' / 'prefetch.js').read_text(encoding='utf-8')

    def test_it_is_loaded_on_every_page(self):
        self.assertIn('js/prefetch', Client().get('/').content.decode())
        self.assertTrue((ROOT / 'static' / 'js' / 'prefetch.js').exists())

    def test_it_only_touches_marked_same_site_links(self):
        self.assertIn("a[data-prefetch]", self.js)
        self.assertIn('url.origin !== window.location.origin', self.js)

    def test_it_respects_data_saver_and_slow_connections(self):
        self.assertIn('saveData', self.js)
        self.assertIn('2g', self.js)

    def test_it_loads_each_page_once_and_never_writes_html(self):
        self.assertIn('requested[url.href]', self.js)
        self.assertNotRegex(self.js, r'innerHTML|insertAdjacentHTML|document\.write|eval\(')