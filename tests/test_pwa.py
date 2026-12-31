"""Sprint 12: installable app (manifest, icons, service worker, offline page)."""
import json
import re
import struct
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from tests.base import DBTestCase, login, make_mail, make_user

ROOT = Path(settings.BASE_DIR)


def config_of(script):
    return json.loads(script.split('\n', 1)[0].removeprefix('var CONFIG = ').rstrip(';'))


class ManifestTests(DBTestCase):
    def test_manifest_has_what_a_browser_needs_to_offer_installing(self):
        r = Client().get(reverse('core:manifest'))
        self.assertEqual(r['Content-Type'], 'application/manifest+json')
        data = r.json()
        self.assertEqual((data['name'], data['start_url'], data['display']), ('CityConnect', '/', 'standalone'))
        self.assertEqual([(i['sizes'], i['purpose']) for i in data['icons']],
                         [('192x192', 'any'), ('512x512', 'any'), ('512x512', 'maskable')])

    def test_icons_exist_and_really_have_the_promised_size(self):
        for name, size in (('icon-192', 192), ('icon-512', 512), ('icon-maskable-512', 512)):
            header = Path(finders.find(f'img/{name}.png')).read_bytes()[:24]
            self.assertEqual(struct.unpack('>II', header[16:24]), (size, size), name)

    def test_every_page_links_the_manifest_and_script(self):
        html = Client().get(reverse('core:home')).content.decode()
        self.assertIn('rel="manifest" href="/manifest.webmanifest"', html)
        self.assertIn('js/pwa', html)
        self.assertIn('data-install-app hidden', html)


class ServiceWorkerTests(DBTestCase):
    def test_served_from_the_root_as_javascript_and_always_rechecked(self):
        r = Client().get('/sw.js')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('text/javascript'))
        self.assertEqual(r['Cache-Control'], 'no-cache')

    def test_works_with_the_live_sites_fingerprinted_file_names(self):
        live = {**settings.STORAGES, 'staticfiles': {
            'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'}}
        with tempfile.TemporaryDirectory() as folder, override_settings(STATIC_ROOT=folder, STORAGES=live):
            call_command('collectstatic', interactive=False, verbosity=0)
            r = Client().get('/sw.js')
            self.assertEqual(r.status_code, 200)
            for url in config_of(r.content.decode())['assets']:
                self.assertRegex(url, r'\.[0-9a-f]{12}\.\w+$')

    def test_only_design_files_and_the_offline_page_are_saved_in_advance(self):
        config = config_of(Client().get('/sw.js').content.decode())
        self.assertEqual(config['offlineUrl'], '/offline/')
        self.assertTrue(config['assets'])
        for url in config['assets']:
            self.assertTrue(url.startswith(config['staticUrl']), url)
            name = re.sub(r'\.[0-9a-f]{12}(?=\.\w+$)', '', url.removeprefix(config['staticUrl']))
            self.assertIsNotNone(finders.find(name), url)

    def test_the_worker_is_the_same_for_every_person(self):
        member = login(make_user('ria'))
        self.assertEqual(member.get('/sw.js').content, Client().get('/sw.js').content)


class OfflinePageTests(DBTestCase):
    def test_it_holds_nothing_about_the_signed_in_person(self):
        me, pal = make_user('secretname', is_admin=True), make_user('pal')
        make_mail(pal, me, 'hi', 'there')
        html = login(me).get('/offline/').content.decode()
        self.assertIn('You are offline', html)
        for private in ('secretname', 'csrfmiddlewaretoken', 'id="sidebar"', 'badges', 'Logout'):
            self.assertNotIn(private, html)

    def test_it_does_not_use_up_a_waiting_message(self):
        client = Client()
        client.get(reverse('accounts:verify_signup'))      # leaves "fill in the signup form first"
        self.assertNotIn('signup form first', client.get('/offline/').content.decode())
        self.assertIn('signup form first', client.get(reverse('accounts:signup')).content.decode())