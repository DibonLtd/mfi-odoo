"""Keycloak sign-in only: passwords and passkeys for administrators only."""

from urllib.parse import parse_qsl, urlsplit

from odoo import fields
from odoo.exceptions import AccessDenied
from odoo.tests import HttpCase, tagged
from odoo.tests.common import session_store

from odoo.addons.auth_oidc import session as keys

from ..services.keycloak_admin import PREFIX, SSO_ONLY_PARAM

PASSWORD = "Str0ng-enough-pass!"


BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}

@tagged("post_install", "-at_install")
class TestSsoOnly(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True, keycloak_skip=True)
        cls.staff = Users.create({"name": "Staff Member", "login": "staff-sso", "password": PASSWORD,
                                  "group_ids": [(6, 0, [cls.env.ref("base.group_user").id])]})
        cls.admin = Users.create({"name": "An Admin", "login": "admin-sso", "password": PASSWORD,
                                  "group_ids": [(6, 0, [cls.env.ref("base.group_system").id])]})
        cls.provider = cls.env["auth.oauth.provider"].create({
            "name": "Test SSO", "flow": "id_token_code", "client_id": "odoo", "enabled": True,
            "auth_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/auth",
            "token_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/token",
            "body": "Sign in with Keycloak",
        })

    def _check(self, user, credential, interactive=True):
        return user.with_user(user)._check_credentials(credential, {"interactive": interactive})

    def _sso_only(self, on=True):
        self.env["ir.config_parameter"].sudo().set_bool(SSO_ONLY_PARAM, on)

    def test_password_for_administrators_only(self):
        password = {"type": "password", "password": PASSWORD}
        self.assertEqual(self._check(self.staff, password)["auth_method"], "password")  # off: unchanged
        self._sso_only()
        with self.assertRaises(AccessDenied):
            self._check(self.staff, password)
        with self.assertRaises(AccessDenied):
            self._check(self.staff, password, interactive=False)  # RPC with a password
        self.assertEqual(self._check(self.admin, password)["auth_method"], "password")

    def test_keycloak_sign_in_and_api_keys_still_work(self):
        self._sso_only()
        self.staff.sudo().write({"oauth_provider_id": self.provider.id, "oauth_uid": "sub-1",
                                 "oauth_access_token": "one-time-secret"})
        token = {"type": "oauth_token", "token": "one-time-secret"}
        self.assertEqual(self._check(self.staff, token)["auth_method"], "oauth")
        key = self.env["res.users.apikeys"].with_user(self.staff)._generate(
            "rpc", "integration", fields.Datetime.add(fields.Datetime.now(), days=1))
        self.env.flush_all()  # the key is checked in SQL
        api = {"type": "password", "password": key}
        self.assertEqual(self._check(self.staff, api, interactive=False)["auth_method"], "apikey")

    def test_login_page_shows_only_keycloak(self):
        self._sso_only()
        self.env["ir.config_parameter"].sudo().set_int(PREFIX + "provider_id", self.provider.id)
        # Where Odoo's page still shows (an error to read), it holds the Keycloak button alone.
        page = self.url_open("/web/login?oauth_error=2").text
        self.assertIn("Sign in with Keycloak", page)
        for hidden in ('name="login"', 'name="password"', "/web/signup", "/web/reset_password",
                       "Sign in with Odoo.com", "passkey_login_link"):
            self.assertNotIn(hidden, page)
        full = self.url_open("/web/login?login_form=1").text  # the administrators' way in
        self.assertIn('name="password"', full)

    def test_login_goes_straight_to_keycloak(self):
        """No page with one button: /web/login goes to Keycloak's sign-in page, with the PKCE and nonce
        of this attempt and the page asked for. Off, or for the administrators' way in, Odoo's page."""
        self.env["ir.config_parameter"].sudo().set_int(PREFIX + "provider_id", self.provider.id)
        response = self.url_open("/web/login", allow_redirects=False)
        self.assertEqual(response.status_code, 200)  # Keycloak sign-in only off: Odoo's page, as before
        self._sso_only()
        # A health check (no browser, no text/html asked) gets Odoo's page: deploys check /web/login.
        self.assertEqual(self.url_open("/web/login", allow_redirects=False).status_code, 200)
        response = self.url_open("/web/login?redirect=/odoo/action-mfi", allow_redirects=False, headers=BROWSER)
        self.assertEqual(response.status_code, 303)
        location = urlsplit(response.headers["Location"])
        self.assertEqual(f"{location.scheme}://{location.netloc}{location.path}",
                         "https://sso.example.invalid/realms/staff/protocol/openid-connect/auth")
        query = dict(parse_qsl(location.query))
        self.assertEqual(query["client_id"], "odoo")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertTrue(query["nonce"])
        self.assertIn("action-mfi", query["state"])  # auth_oauth keeps it, URL-quoted, in the state
        for stays in ("/web/login?login_form=1", "/web/login?oauth_error=2"):
            self.assertEqual(self.url_open(stays, allow_redirects=False, headers=BROWSER).status_code, 200, stays)


@tagged("post_install", "-at_install")
class TestKeycloakSignOut(HttpCase):

    def test_sign_out_ends_the_keycloak_session(self):
        provider = self.env["auth.oauth.provider"].create({
            "name": "Test SSO", "flow": "id_token_code", "client_id": "odoo", "enabled": True,
            "auth_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/auth",
            "token_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/token",
            "body": "Sign in with Keycloak",
        })
        self.env["res.users"].with_context(no_reset_password=True, keycloak_skip=True).create({
            "name": "Staff Member", "login": "staff-out", "password": PASSWORD,
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        session = self.authenticate("staff-out", PASSWORD)
        session[keys.PROVIDER] = provider.id
        session[keys.ID_TOKEN] = "the.id.token"
        session_store().save(session)
        response = self.url_open("/web/session/logout", data={"csrf_token": self.csrf_token()},
                                 allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        location = urlsplit(response.headers["Location"])
        self.assertEqual(f"{location.scheme}://{location.netloc}{location.path}",
                         "https://sso.example.invalid/realms/staff/protocol/openid-connect/logout")
        query = dict(parse_qsl(location.query))
        self.assertEqual(query["id_token_hint"], "the.id.token")
        self.assertEqual(query["client_id"], "odoo")
        # No return address unless it is switched on: Keycloak refuses one it doesn't know.
        self.assertNotIn("post_logout_redirect_uri", query)
        # Odoo's own session is gone too
        self.assertIn("/web/login", self.url_open("/odoo", allow_redirects=True).url)
        # With the return switched on, Keycloak sends the person back to Odoo's login page.
        self.env["ir.config_parameter"].sudo().set_bool(PREFIX + "logout_return", True)
        session = self.authenticate("staff-out", PASSWORD)
        session[keys.PROVIDER] = provider.id
        session_store().save(session)
        response = self.url_open("/web/session/logout", data={"csrf_token": self.csrf_token()},
                                 allow_redirects=False)
        query = dict(parse_qsl(urlsplit(response.headers["Location"]).query))
        self.assertTrue(query["post_logout_redirect_uri"].endswith("/web/login"))

    def test_sign_out_from_odoo_20_menu_reaches_keycloak(self):
        """Odoo 20's Log out is a fetch() that follows redirects and then moves the page. A cross-site
        redirect to Keycloak fails that fetch (no CORS), so the fetch must end on Odoo's own page, and the
        page's own navigation go on to Keycloak's end-session address."""
        provider = self.env["auth.oauth.provider"].create({
            "name": "Test SSO", "flow": "id_token_code", "client_id": "odoo", "enabled": True,
            "auth_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/auth",
            "token_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/token",
            "body": "Sign in with Keycloak",
        })
        self.env["res.users"].with_context(no_reset_password=True, keycloak_skip=True).create({
            "name": "Staff Member", "login": "staff-menu", "password": PASSWORD,
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        session = self.authenticate("staff-menu", PASSWORD)
        session[keys.PROVIDER] = provider.id
        session[keys.ID_TOKEN] = "the.id.token"
        session_store().save(session)
        fetch = {"Sec-Fetch-Mode": "same-origin"}
        navigate = {"Sec-Fetch-Mode": "navigate"}
        response = self.url_open("/web/session/logout", data={"csrf_token": self.csrf_token()},
                                 headers=fetch, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(urlsplit(response.headers["Location"]).path, "/auth_keycloak_users/signed_out")
        # The fetch follows it and ends there, on Odoo's own page: no redirect to another site.
        response = self.url_open("/auth_keycloak_users/signed_out", headers=fetch, allow_redirects=False)
        self.assertEqual(response.status_code, 204)
        # The page then goes there itself, and on to Keycloak, with the ID token as the hint.
        response = self.url_open("/auth_keycloak_users/signed_out", headers=navigate, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        location = urlsplit(response.headers["Location"])
        self.assertEqual(f"{location.scheme}://{location.netloc}{location.path}",
                         "https://sso.example.invalid/realms/staff/protocol/openid-connect/logout")
        self.assertEqual(dict(parse_qsl(location.query))["id_token_hint"], "the.id.token")
        # The address is used once: coming back lands on Odoo's login page.
        response = self.url_open("/auth_keycloak_users/signed_out", headers=navigate, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("/web/login", response.headers["Location"])

    def test_password_session_signs_out_as_before(self):
        self.authenticate("admin", "admin")
        response = self.url_open("/web/session/logout", data={"csrf_token": self.csrf_token()},
                                 allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertNotIn("openid-connect", response.headers["Location"])
