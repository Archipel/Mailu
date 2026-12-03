""" Single sign-on through an authenticating proxy: /ui/sso/proxy.

Runs inside the admin image (it needs the image's pinned Flask stack):

    podman build -t localhost/mailu-admin:sso-test .
    podman run --rm -v ./tests:/tests:ro,z --entrypoint python3 \
        localhost/mailu-admin:sso-test /tests/test_sso_proxy.py
"""

import os
import tempfile
import time
import unittest

SECRET = 's3cret-shared-with-the-proxy'
DATA = tempfile.mkdtemp()
os.environ.update({
    'MEMORY_SESSIONS': 'true',
    'SQLITE_DATABASE_FILE': DATA.lstrip('/') + '/main.db',
    'DB_FLAVOR': 'sqlite',
    'SECRET_KEY': 'test-secret-key-0123456789abcdef',
    'SESSION_COOKIE_SECURE': 'false',
    'DOMAIN': 'example.org',
    'HOSTNAMES': 'mail.example.org',
    # every host is resolved at start-up; none is contacted by these tests
    'IMAP_ADDRESS': '127.0.0.1', 'POP3_ADDRESS': '127.0.0.1',
    'AUTHSMTP_ADDRESS': '127.0.0.1', 'SMTP_ADDRESS': '127.0.0.1',
    'REDIS_ADDRESS': '127.0.0.1',
})

from mailu import create_app, models  # noqa: E402

HEADERS = {'X-Sso-User': 'jan@example.org', 'X-Sso-Secret': SECRET}


class SsoProxyTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config['TESTING'] = True
        with cls.app.app_context():
            # the models hang off their own declarative Base, not db.Model
            models.Base.metadata.create_all(models.db.engine)
            domain = models.Domain(name='example.org')
            models.db.session.add(domain)
            for local, enabled in (('jan', True), ('off', False)):
                user = models.User(localpart=local, domain=domain, enabled=enabled)
                user.set_password('irrelevant-password')
                models.db.session.add(user)
            models.db.session.commit()

    def setUp(self):
        self.app.config['SSO_PROXY_SECRET'] = SECRET
        self.app.config['SSO_PROXY_LOGOUT_URL'] = ''
        self.client = self.app.test_client()

    def logged_in(self):
        """ the settings page answers 200 only with a session """
        # The in-memory session store has no TTL, so the app checks the
        # session's creation second itself and wants it strictly in the past.
        time.sleep(1.1)
        return self.client.get('/ui/user/settings').status_code == 200

    def test_secret_and_existing_mailbox_logs_in(self):
        response = self.client.get('/ui/sso/proxy', headers=HEADERS)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.logged_in())

    def test_address_is_matched_case_insensitively(self):
        headers = dict(HEADERS, **{'X-Sso-User': ' Jan@Example.org '})
        self.assertEqual(self.client.get('/ui/sso/proxy', headers=headers).status_code, 302)
        self.assertTrue(self.logged_in())

    def test_user_header_without_secret_is_refused(self):
        response = self.client.get('/ui/sso/proxy', headers={'X-Sso-User': 'jan@example.org'})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.logged_in())

    def test_wrong_secret_is_refused(self):
        headers = dict(HEADERS, **{'X-Sso-Secret': SECRET + 'x'})
        self.assertEqual(self.client.get('/ui/sso/proxy', headers=headers).status_code, 403)
        self.assertFalse(self.logged_in())

    def test_secret_without_user_is_refused(self):
        response = self.client.get('/ui/sso/proxy', headers={'X-Sso-Secret': SECRET})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.logged_in())

    def test_unknown_mailbox_is_refused_and_not_created(self):
        headers = dict(HEADERS, **{'X-Sso-User': 'nobody@example.org'})
        response = self.client.get('/ui/sso/proxy', headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertIn(b'no mailbox for nobody@example.org', response.data)
        self.assertFalse(self.logged_in())
        with self.app.app_context():
            self.assertIsNone(models.User.get('nobody@example.org'))

    def test_disabled_mailbox_is_refused(self):
        headers = dict(HEADERS, **{'X-Sso-User': 'off@example.org'})
        self.assertEqual(self.client.get('/ui/sso/proxy', headers=headers).status_code, 403)
        self.assertFalse(self.logged_in())

    def test_feature_off_without_a_configured_secret(self):
        self.app.config['SSO_PROXY_SECRET'] = ''
        for headers in (HEADERS, dict(HEADERS, **{'X-Sso-Secret': ''}), {}):
            self.assertEqual(self.client.get('/ui/sso/proxy', headers=headers).status_code, 404)
        self.assertFalse(self.logged_in())
        self.assertNotIn(b'/ui/sso/proxy', self.client.get('/ui/login').data)

    def test_login_page_offers_sso_and_keeps_the_password_form(self):
        page = self.client.get('/ui/login').data
        self.assertIn(b'/ui/sso/proxy', page)
        self.assertIn(b'name="pw"', page)

    def test_password_login_still_works(self):
        # the login form itself carries no CSRF token (LoginForm.Meta.csrf = False)
        response = self.client.post('/ui/login', data={
            'email': 'jan@example.org', 'pw': 'irrelevant-password',
            'submit': 'Sign in'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.logged_in())

    def test_logout_goes_to_the_idp_only_after_an_sso_login(self):
        self.app.config['SSO_PROXY_LOGOUT_URL'] = 'https://idm.example.org/ui/logout'
        self.client.get('/ui/sso/proxy', headers=HEADERS)
        self.assertTrue(self.logged_in())
        response = self.client.get('/ui/logout')
        self.assertEqual(response.headers['Location'], 'https://idm.example.org/ui/logout')
        self.assertFalse(self.logged_in())


if __name__ == '__main__':
    unittest.main(verbosity=2)
