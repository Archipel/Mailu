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

import hashlib  # noqa: E402
import hmac  # noqa: E402
import html  # noqa: E402
import re  # noqa: E402

HEADERS = {'X-Sso-User': 'jan@example.org', 'X-Sso-Secret': SECRET}
PASSWORD = 'irrelevant-password'
# identity -> mailboxes it is coupled to (none of these has a mailbox itself)
#   ext@partner.org  -> sales
#   team@partner.org -> sales, support, off (disabled)
MAILBOXES = (
    # localpart, enabled, global_admin, sso_identities
    ('jan', True, False, []),
    ('off', False, False, ['team@partner.org']),
    ('sales', True, False, ['ext@partner.org', 'team@partner.org']),
    ('support', True, False, ['team@partner.org']),
    ('edit', True, False, []),
    ('boss', True, True, []),
)


def sso(identity):
    return {'X-Sso-User': identity, 'X-Sso-Secret': SECRET}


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
            for local, enabled, admin, identities in MAILBOXES:
                user = models.User(localpart=local, domain=domain, enabled=enabled,
                                   global_admin=admin, sso_identities=identities)
                user.set_password(PASSWORD)
                models.db.session.add(user)
            models.db.session.commit()

    def setUp(self):
        self.app.config['SSO_PROXY_SECRET'] = SECRET
        self.app.config['SSO_PROXY_LOGOUT_URL'] = ''
        self.client = self.app.test_client()

    def settings_page(self):
        """ the settings page answers 200 only with a session """
        # The in-memory session store has no TTL, so the app checks the
        # session's creation second itself and wants it strictly in the past.
        time.sleep(1.1)
        return self.client.get('/ui/user/settings')

    def logged_in(self):
        return self.settings_page().status_code == 200

    def logged_in_as(self):
        """ the mailbox whose settings page we get, or None """
        page = self.settings_page()
        if page.status_code != 200:
            return None
        found = {local + '@example.org' for local, *_ in MAILBOXES} & set(
            re.findall(r'[a-z]+@example\.org', page.data.decode()))
        self.assertEqual(len(found), 1, found)
        return found.pop()

    def stored(self, email, column):
        with self.app.app_context():
            return getattr(models.User.get(email), column)

    def password_login(self, email):
        response = self.client.post('/ui/login', data={'email': email, 'pw': PASSWORD,
                                                       'submit': 'Sign in'})
        self.assertEqual(response.status_code, 302)
        time.sleep(1.1)  # see settings_page

    def post_form(self, url, data):
        """ post like a browser: with the CSRF token of the page's form """
        token = re.search(r'name="csrf_token" type="hidden" value="([^"]+)"',
                          self.client.get(url).data.decode())
        self.assertIsNotNone(token, url)
        return self.client.post(url, data=dict(data, csrf_token=token.group(1)))

    @staticmethod
    def chooser_links(response):
        return {html.unescape(href) for href in
                re.findall(r'href="(/ui/sso/proxy\?[^"]+)"', response.data.decode())}

    def chooser_link(self, identity, mailbox):
        page = self.client.get('/ui/sso/proxy', headers=sso(identity))
        links = [link for link in self.chooser_links(page)
                 if 'mailbox=' + mailbox.replace('@', '%40') in link]
        self.assertEqual(len(links), 1, links)
        return links[0]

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

    # --- several addresses per account: User.sso_identities -----------------

    def test_coupled_identity_logs_into_the_other_mailbox(self):
        response = self.client.get('/ui/sso/proxy', headers=sso(' EXT@Partner.org '))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.logged_in_as(), 'sales@example.org')

    def test_own_address_still_logs_into_its_own_mailbox(self):
        self.assertEqual(self.client.get('/ui/sso/proxy', headers=HEADERS).status_code, 302)
        self.assertEqual(self.logged_in_as(), 'jan@example.org')

    def test_identity_on_two_mailboxes_gets_the_chooser(self):
        page = self.client.get('/ui/sso/proxy', headers=sso('team@partner.org'))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Cache-Control'], 'no-store')
        links = self.chooser_links(page)
        self.assertEqual(len(links), 2, links)
        self.assertIn(b'sales@example.org', page.data)
        self.assertIn(b'support@example.org', page.data)
        self.assertFalse(self.logged_in())

    def test_disabled_coupled_mailbox_is_not_offered(self):
        page = self.client.get('/ui/sso/proxy', headers=sso('team@partner.org'))
        self.assertNotIn(b'off@example.org', page.data)
        link = self.chooser_link('team@partner.org', 'sales@example.org')
        response = self.client.get(link.replace('sales%40', 'off%40'), headers=sso('team@partner.org'))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.logged_in())

    def test_chooser_can_pick_each_mailbox(self):
        for mailbox in ('sales@example.org', 'support@example.org'):
            self.client = self.app.test_client()
            link = self.chooser_link('team@partner.org', mailbox)
            response = self.client.get(link, headers=sso('team@partner.org'))
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.logged_in_as(), mailbox)

    def test_picking_a_mailbox_that_is_not_a_candidate_is_refused(self):
        for mailbox in ('jan@example.org', 'boss@example.org', 'nobody@example.org'):
            response = self.client.get('/ui/sso/proxy?mailbox=' + mailbox,
                                       headers=sso('team@partner.org'))
            self.assertEqual(response.status_code, 403)
        # a signed link from someone else's chooser does not help either
        link = self.chooser_link('team@partner.org', 'support@example.org')
        self.assertEqual(self.client.get(link, headers=sso('ext@partner.org')).status_code, 403)
        self.assertFalse(self.logged_in())

    def test_pick_needs_the_proxy_headers(self):
        link = self.chooser_link('team@partner.org', 'sales@example.org')
        self.assertEqual(self.client.get(link).status_code, 403)
        self.assertEqual(self.client.get(link, headers={'X-Sso-User': 'team@partner.org'}).status_code, 403)
        self.assertFalse(self.logged_in())

    def test_unsigned_or_foreign_pick_only_shows_the_chooser(self):
        # what a third-party page could make a visitor's browser request
        for query in ('mailbox=sales@example.org',
                      'mailbox=sales@example.org&ts=%d&sig=%s' % (time.time(), '0' * 64)):
            response = self.client.get('/ui/sso/proxy?' + query, headers=sso('team@partner.org'))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(self.chooser_links(response)), 2)
        # signed for team@, presented by ext@ (also a candidate for sales)
        link = self.chooser_link('team@partner.org', 'sales@example.org')
        self.assertEqual(self.client.get(link, headers=sso('ext@partner.org')).status_code, 200)
        self.assertFalse(self.logged_in())

    def test_stale_pick_only_shows_the_chooser(self):
        link = self.chooser_link('team@partner.org', 'sales@example.org')
        stamp = re.search(r'ts=(\d+)', link).group(1)
        stale = link.replace('ts=' + stamp, 'ts=%d' % (int(stamp) - 3600))
        self.assertEqual(self.client.get(stale, headers=sso('team@partner.org')).status_code, 200)
        self.assertFalse(self.logged_in())

    def test_admin_edits_the_coupled_list(self):
        self.password_login('boss@example.org')
        form = {'localpart': 'edit', 'quota_bytes': '1000000000', 'enable_imap': 'y',
                'enable_pop': 'y', 'enabled': 'y', 'displayed_name': '', 'comment': '',
                'submit': 'Save'}
        page = self.client.get('/ui/user/edit/edit@example.org')
        self.assertIn(b'name="sso_identities"', page.data)
        response = self.post_form('/ui/user/edit/edit@example.org', data=dict(
            form, sso_identities=' Ext@Partner.org\nteam@partner.org, ext@partner.org\n\n'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.stored('edit@example.org', 'sso_identities'),
                         ['ext@partner.org', 'team@partner.org'])
        self.assertTrue(self.stored('edit@example.org', 'enabled'))
        # and the identity now reaches it
        login = self.app.test_client()
        page = login.get('/ui/sso/proxy', headers=sso('ext@partner.org'))
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'edit@example.org', page.data)
        # clean up for the other tests
        self.post_form('/ui/user/edit/edit@example.org', data=dict(form, sso_identities=''))
        self.assertEqual(self.stored('edit@example.org', 'sso_identities'), [])

    def test_validation_rejects_junk(self):
        self.password_login('boss@example.org')
        form = {'localpart': 'edit', 'quota_bytes': '1000000000', 'enabled': 'y', 'submit': 'Save'}
        for junk in ('partner.org', '@partner.org', '*@partner.org', 'no-at-sign',
                     'a"b@partner.org', 'x@partner.org\nnot an address',
                     '\n'.join('u%d@partner.org' % n for n in range(models.User.SSO_IDENTITIES_MAX + 1))):
            response = self.post_form('/ui/user/edit/edit@example.org',
                                        data=dict(form, sso_identities=junk))
            self.assertEqual(response.status_code, 200, junk)
            self.assertIn(b'has-error', response.data)
            self.assertEqual(self.stored('edit@example.org', 'sso_identities'), [], junk)

    def test_user_cannot_edit_their_own_coupled_list(self):
        self.client.get('/ui/sso/proxy', headers=HEADERS)
        self.assertTrue(self.logged_in())
        response = self.client.post('/ui/user/edit/jan@example.org',
                                    data={'localpart': 'jan', 'sso_identities': 'evil@partner.org'})
        self.assertEqual(response.status_code, 403)
        page = self.client.get('/ui/user/settings')
        self.assertNotIn(b'sso_identities', page.data)
        self.post_form('/ui/user/settings', data={
            'displayed_name': '', 'spam_threshold': '80', 'spam_allowlist': '',
            'sso_identities': 'evil@partner.org', 'submit': 'Save settings'})
        self.assertEqual(self.stored('jan@example.org', 'sso_identities'), [])
        with self.app.app_context():
            self.assertEqual(models.User.sso_candidates('evil@partner.org'), [])

    # --- product name -------------------------------------------------------

    def test_login_page_shows_imagiromail_with_mailu_credit(self):
        page = self.client.get('/ui/login').data.decode()
        self.assertIn('<title>ImagiroMail Admin</title>', page)
        self.assertIn('brand-text font-weight-light">ImagiroMail<', page)
        self.assertIn('based on <a class="white-text" href="https://github.com/Mailu/Mailu">Mailu</a>', page)
        self.assertNotIn('Mailu-Admin', page)

    def test_title_keeps_the_product_name_when_sitename_is_set(self):
        self.app.config['SITENAME'] = 'Weyn Mail'
        try:
            page = self.client.get('/ui/login').data.decode()
        finally:
            self.app.config['SITENAME'] = 'ImagiroMail'
        self.assertIn('<title>ImagiroMail Admin - Weyn Mail</title>', page)

    # --- regressions for code shared with the spam allowlist ---------------

    def test_spam_allowlist_still_saves_normalised(self):
        self.password_login('support@example.org')
        settings = {'displayed_name': '', 'spam_enabled': 'y', 'spam_threshold': '80',
                    'submit': 'Save settings'}
        self.post_form('/ui/user/settings', data=dict(
            settings, spam_allowlist='News@Example.com\n@example.net, example.net'))
        self.assertEqual(self.stored('support@example.org', 'spam_allowlist'),
                         ['example.net', 'news@example.com'])
        page = self.client.get('/ui/user/settings')
        self.assertIn(b'example.net\nnews@example.com', page.data)
        response = self.post_form('/ui/user/settings', data=dict(settings, spam_allowlist='a"b'))
        self.assertIn(b'a&#34;b', response.data)
        self.assertEqual(self.stored('support@example.org', 'spam_allowlist'),
                         ['example.net', 'news@example.com'])

    def test_allowlist_hook_signature_is_unchanged(self):
        """ the imap container signs as core/dovecot/start.py does """
        key = hmac.new(b'test-secret-key-0123456789abcdef', b'mailu-allowlist',
                       hashlib.sha256).hexdigest().encode()
        stamp = str(int(time.time()))
        url = '/internal/dovecot/allowlist/add/jan@example.org'
        body = 'friend@example.com'
        good = hmac.new(key, '\n'.join(('add', 'jan@example.org', body, stamp)).encode(),
                        hashlib.sha256).hexdigest()
        for signature, status in (('0' * 64, 403), (good, 200)):
            response = self.client.post(url, data=body, headers={
                'X-Mailu-Timestamp': stamp, 'X-Mailu-Signature': signature})
            self.assertEqual(response.status_code, status)
        self.assertIn('friend@example.com', self.stored('jan@example.org', 'spam_allowlist'))
        old = str(int(time.time()) - 600)
        stale = hmac.new(key, '\n'.join(('add', 'jan@example.org', body, old)).encode(),
                         hashlib.sha256).hexdigest()
        self.assertEqual(self.client.post(url, data=body, headers={
            'X-Mailu-Timestamp': old, 'X-Mailu-Signature': stale}).status_code, 403)


if __name__ == '__main__':
    unittest.main(verbosity=2)
