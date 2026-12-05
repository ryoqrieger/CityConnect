"""Profile pages, editing, and the photo upload rules."""
import io
import os

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image

from tests.base import CITY_B, INTERESTS, NB_A, NB_B, DBTestCase, login, make_user, one, q


def image_bytes(fmt='PNG', size=(600, 400), mode='RGB', color=(200, 30, 30), **kw):
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format=fmt, **kw)
    return buf.getvalue()


def upload(data, name='p.png', ctype='image/png'):
    return SimpleUploadedFile(name, data, content_type=ctype)


class ProfileViewTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('nila', interests=INTERESTS[:2])
        self.other = make_user('ria', email='ria-secret@example.com', interests=INTERESTS[1:3])
        self.client = login(self.me)

    def test_login_needed(self):
        self.assertEqual(Client().get('/profile/').status_code, 302)
        self.assertEqual(Client().get(f'/profile/{self.other["userid"]}/').status_code, 302)
        self.assertEqual(Client().get(f'/avatar/{self.other["userid"]}/').status_code, 302)

    def test_own_profile_has_edit_button_and_no_email(self):
        html = self.client.get('/profile/').content.decode()
        self.assertIn('Edit profile', html)
        self.assertNotIn('nila@example.com', html)

    def test_other_profile_has_no_edit_button_and_hides_email(self):
        html = self.client.get(f'/profile/{self.other["userid"]}/').content.decode()
        self.assertIn('ria', html)
        self.assertNotIn('Edit profile', html)
        self.assertNotIn('ria-secret@example.com', html)

    def test_unknown_profile_is_404_and_post_is_refused(self):
        self.assertEqual(self.client.get('/profile/999999/').status_code, 404)
        self.assertEqual(self.client.post('/profile/').status_code, 405)

    def test_restricted_profile_visible_but_badge_only_for_admins(self):
        bad = make_user('shanto', is_restricted=True)
        self.assertNotIn(b'badge-danger', self.client.get(f'/profile/{bad["userid"]}/').content)
        admin = make_user('boss', is_admin=True)
        self.assertIn(b'Restricted', login(admin).get(f'/profile/{bad["userid"]}/').content)

    def test_restricted_and_own_profiles_have_no_friend_buttons(self):
        bad = make_user('shanto', is_restricted=True)
        self.assertNotIn('Add friend', self.client.get(f'/profile/{bad["userid"]}/').content.decode())
        self.assertNotIn('Add friend', self.client.get('/profile/').content.decode())


class ProfileEditTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('nila', interests=INTERESTS[:2])
        self.client = login(self.me)

    def save(self, data=None, files=None):
        body = {'bio': 'Hello <b>there</b>', 'gender': 'Female', 'city': str(CITY_B), 'neighborhood': str(NB_B),
                'interests': [str(INTERESTS[0]), str(INTERESTS[2])]}
        body.update(data or {})
        body.update(files or {})
        return self.client.post('/profile/edit/', body)

    def test_form_is_prefilled(self):
        html = self.client.get('/profile/edit/').content.decode()
        self.assertIn('multipart/form-data', html)
        self.assertIn(f'value="{INTERESTS[0]}" checked', html)
        self.assertIn(f'value="{NB_A}" selected', html)

    def test_invalid_saves_change_nothing(self):
        for data, text in (({'neighborhood': str(NB_A)}, b'valid choice'), ({'interests': []}, b'at least one interest'),
                           ({'bio': 'x' * 501}, b'500'), ({'gender': 'Robot'}, b'')):
            r = self.save(data)
            self.assertEqual(r.status_code, 200)
            self.assertIn(text, r.content)
        self.assertEqual(len(q('SELECT 1 FROM user_interest WHERE userid = %s', self.me['userid'])), 2)

    def test_valid_save_is_stored_and_bio_is_escaped(self):
        r = self.save()
        self.assertEqual((r.status_code, r['Location']), (302, '/profile/'))
        row = one('SELECT bio, gender, city_code, postal_code FROM users WHERE userid = %s', self.me['userid'])
        self.assertEqual((row['gender'], row['city_code'], row['postal_code']), ('Female', CITY_B, NB_B))
        ids = sorted(r['interest_id'] for r in q('SELECT interest_id FROM user_interest WHERE userid = %s', self.me['userid']))
        self.assertEqual(ids, sorted([INTERESTS[0], INTERESTS[2]]))
        html = self.client.get('/profile/').content.decode()
        self.assertIn('&lt;b&gt;there&lt;/b&gt;', html)
        self.assertNotIn('<b>there</b>', html)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200, 'still signed in')

    def test_csrf_is_enforced_when_signed_in(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post('/profile/edit/', {'bio': 'x'}).status_code, 403)


class AvatarTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('nila', interests=INTERESTS[:1])
        self.client = login(self.me)
        self.url = f'/avatar/{self.me["userid"]}/'

    def save(self, data, name='p.png', ctype='image/png'):
        return self.client.post('/profile/edit/', {
            'bio': '', 'gender': 'Male', 'city': '1', 'neighborhood': str(NB_A), 'interests': [str(INTERESTS[0])],
            'photo': upload(data, name, ctype)})

    def test_png_with_alpha_becomes_a_256_square_jpeg(self):
        self.assertEqual(self.save(image_bytes('PNG', (600, 400), 'RGBA', (10, 200, 10, 128))).status_code, 302)
        r = self.client.get(self.url)
        img = Image.open(io.BytesIO(r.content))
        self.assertEqual((r.status_code, r['Content-Type'], img.size, img.format), (200, 'image/jpeg', (256, 256), 'JPEG'))
        self.assertIn('must-revalidate', r['Cache-Control'])

    def test_etag_gives_304_and_changes_with_a_new_photo(self):
        self.save(image_bytes())
        first = self.client.get(self.url)
        self.assertEqual(self.client.get(self.url, HTTP_IF_NONE_MATCH=first['ETag']).status_code, 304)
        self.save(image_bytes(color=(0, 0, 255)))
        self.assertNotEqual(self.client.get(self.url)['ETag'], first['ETag'])

    def test_other_users_can_see_it_and_no_photo_means_404(self):
        self.save(image_bytes())
        other = make_user('ria')
        self.assertEqual(login(other).get(self.url).status_code, 200)
        self.assertEqual(self.client.get(f'/avatar/{other["userid"]}/').status_code, 404)

    def test_exif_data_is_removed(self):
        exif = Image.Exif()
        exif[0x010f] = 'SecretCam'
        buf = io.BytesIO()
        Image.new('RGB', (400, 200), (0, 0, 255)).save(buf, 'JPEG', exif=exif)
        self.assertEqual(self.save(buf.getvalue(), 'e.jpg', 'image/jpeg').status_code, 302)
        r = self.client.get(self.url)
        self.assertNotIn(b'SecretCam', r.content)
        self.assertFalse(Image.open(io.BytesIO(r.content)).getexif())

    def test_bad_uploads_are_refused_and_keep_the_old_photo(self):
        self.save(image_bytes())
        before = self.client.get(self.url)['ETag']
        bomb = io.BytesIO()
        Image.new('1', (5000, 5000)).save(bomb, 'PNG')
        cases = [
            (b'this is not an image at all', 'a.png', 'image/png', b'not a valid'),
            (image_bytes('GIF'), 'a.gif', 'image/gif', b'not a valid'),
            (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 'a.svg', 'image/svg+xml', b'not a valid'),
            (b'<?php system($_GET[0]); ?>', 'a.jpg', 'image/jpeg', b'not a valid'),
            (image_bytes('PNG', (300, 300))[:100], 'a.png', 'image/png', b'not a valid'),
            (image_bytes('BMP', (200, 200)), 'a.bmp', 'image/bmp', b'not a valid'),
            (os.urandom(2 * 1024 * 1024 + 10), 'a.jpg', 'image/jpeg', b'too big'),
            (bomb.getvalue(), 'b.png', 'image/png', b'not a valid'),
        ]
        for data, name, ctype, text in cases:
            r = self.save(data, name, ctype)
            self.assertEqual(r.status_code, 200, name)
            self.assertIn(text, r.content, name)
        self.assertEqual(self.client.get(self.url)['ETag'], before)

    def test_webp_and_jpeg_are_accepted(self):
        self.assertEqual(self.save(image_bytes('WEBP'), 'a.webp', 'image/webp').status_code, 302)
        self.assertEqual(self.save(image_bytes('JPEG'), 'a.jpg', 'image/jpeg').status_code, 302)

    def test_remove_photo(self):
        self.save(image_bytes())
        self.assertEqual(self.client.get('/profile/photo/remove/').status_code, 405)
        self.assertEqual(self.client.post('/profile/photo/remove/').status_code, 302)
        self.assertEqual(self.client.get(self.url).status_code, 404)