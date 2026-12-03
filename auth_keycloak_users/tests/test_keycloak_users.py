"""Users created and archived in Odoo, against a fake Keycloak admin API."""

import json
import re
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..services import keycloak_admin
from ..services.keycloak_admin import PREFIX, KeycloakAdmin

TOKEN_URL = "https://sso.example.invalid/realms/staff/protocol/openid-connect/token"
BASE = "https://sso.example.invalid/admin/realms/staff"


class Response:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeKeycloak:
    """Keycloak's users, in memory."""

    def __init__(self):
        self.users = {}  # id -> representation
        self.calls = []
        self.down = False
        self.next_id = 0

    def __call__(self, method, url, **kwargs):
        path = url.replace(BASE, "")
        self.calls.append((method, path, kwargs.get("params"), kwargs.get("json"), kwargs.get("auth")))
        if self.down:
            raise keycloak_admin.KeycloakError("Keycloak could not be reached (ConnectionError).")
        if url == TOKEN_URL:
            return Response(200, {"access_token": "t", "expires_in": 300})
        if method == "POST" and path == "/users":
            body = kwargs["json"]
            if any(u["username"] == body["username"] or u["email"] == body["email"] for u in self.users.values()):
                return Response(409, {"errorMessage": "User exists with same username"})
            self.next_id += 1
            user_id = f"00000000-0000-4000-8000-{self.next_id:012d}"
            self.users[user_id] = dict(body, id=user_id)
            return Response(201, headers={"Location": f"{BASE}/users/{user_id}"})
        if method == "GET" and path == "/users":
            name = kwargs["params"]["username"]
            return Response(200, [u for u in self.users.values() if u["username"] == name])
        match = re.fullmatch(r"/users/([0-9a-f-]+)(/.*)?", path)
        if match and not match.group(2) and method == "GET":
            found = self.users.get(match.group(1))
            return Response(200, found) if found else Response(404, {"error": "User not found"})
        if match and match.group(1) in self.users:
            user = self.users[match.group(1)]
            if method == "PUT" and not match.group(2):
                user.update(kwargs["json"])
                return Response(204)
            if match.group(2) in ("/execute-actions-email", "/logout"):
                user.setdefault("events", []).append(match.group(2))
                return Response(204)
        return Response(404, {"error": "not found"})


@tagged("post_install", "-at_install")
class TestKeycloakUsers(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env["auth.oauth.provider"].create({
            "name": "Test SSO", "flow": "id_token_code", "client_id": "odoo", "enabled": True,
            "auth_endpoint": "https://sso.example.invalid/realms/staff/protocol/openid-connect/auth",
            "token_endpoint": TOKEN_URL, "body": "Sign in",
        })
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "enabled", True)
        params.set_int(PREFIX + "provider_id", cls.provider.id)
        params.set_str(PREFIX + "client_id", "dibon-setup")

    def setUp(self):
        super().setUp()
        KeycloakAdmin._tokens.clear()
        self.keycloak = FakeKeycloak()
        for target, value in ((KeycloakAdmin, "transport"),):
            patcher = patch.object(target, value, staticmethod(self.keycloak))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(keycloak_admin, "secret", lambda: "s3cret")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _user(self, login="wanjiku@roan.example", name="Wanjiku Achieng Kamau", **values):
        return self.env["res.users"].create(dict({
            "name": name, "login": login, "email": login,
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]}, **values))

    def test_new_user_is_created_linked_and_invited(self):
        user = self._user()
        self.assertEqual(user.keycloak_state, "invited")
        self.assertEqual(user.oauth_provider_id, self.provider)
        kc = self.keycloak.users[user.oauth_uid]
        self.assertEqual((kc["username"], kc["firstName"], kc["lastName"], kc["enabled"]),
                         ("wanjiku@roan.example", "Wanjiku", "Achieng Kamau", True))
        self.assertEqual(kc["requiredActions"], ["VERIFY_EMAIL", "UPDATE_PASSWORD"])
        invite = [c for c in self.keycloak.calls if c[1].endswith("/execute-actions-email")][0]
        self.assertEqual(invite[2], {"lifespan": 72 * 3600, "client_id": "odoo"})
        self.assertNotIn("realmRoles", json.dumps(kc))  # no roles granted here

    def test_existing_keycloak_user_is_linked_not_invited(self):
        first = self._user()
        kc_id = first.oauth_uid
        first.with_context(keycloak_skip=True).unlink()
        again = self._user()
        self.assertEqual((again.oauth_uid, again.keycloak_state), (kc_id, "linked"))

    def test_keycloak_down_keeps_the_odoo_user_and_retries(self):
        self.keycloak.down = True
        user = self._user()
        self.assertTrue(user.exists())
        self.assertEqual(user.keycloak_state, "failed")
        self.assertIn("could not be reached", user.keycloak_error)
        self.keycloak.down = False
        self.env["res.users"]._cron_keycloak_retry()
        self.assertEqual(user.keycloak_state, "invited")

    def test_archive_disables_and_signs_out(self):
        user = self._user()
        user.action_archive()
        kc = self.keycloak.users[user.oauth_uid]
        self.assertFalse(kc["enabled"])
        self.assertIn("/logout", kc["events"])
        self.assertEqual(user.keycloak_state, "disabled")
        user.action_unarchive()
        self.assertTrue(kc["enabled"])
        self.assertEqual(user.keycloak_state, "linked")

    def test_archive_while_keycloak_down_is_retried(self):
        user = self._user()
        self.keycloak.down = True
        user.action_archive()
        self.assertFalse(user.active)
        self.assertEqual(user.keycloak_state, "disable_failed")
        self.keycloak.down = False
        self.env["res.users"]._cron_keycloak_retry()
        self.assertEqual(user.keycloak_state, "disabled")
        self.assertFalse(self.keycloak.users[user.oauth_uid]["enabled"])

    def test_skipped_when_off_for_portal_and_when_already_linked(self):
        portal = self._user(login="client@example.com", name="A Client",
                            group_ids=[(6, 0, [self.env.ref("base.group_portal").id])])
        self.assertEqual(portal.keycloak_state, "none")
        linked = self._user(login="linked@roan.example", oauth_provider_id=self.provider.id,
                            oauth_uid="11111111-1111-4111-8111-111111111111")
        self.assertEqual(linked.keycloak_state, "none")
        self.env["ir.config_parameter"].sudo().set_bool(PREFIX + "enabled", False)
        off = self._user(login="off@roan.example")
        self.assertEqual(off.keycloak_state, "none")
        self.assertFalse(self.keycloak.users.get(off.oauth_uid or "x"))
        with self.assertRaises(UserError):
            off.action_keycloak_create()

    def test_provider_client_and_secret_by_default(self):
        self.env["ir.config_parameter"].sudo().set_str(PREFIX + "client_id", "")
        self.provider.client_secret = "provider-secret"
        with patch.object(keycloak_admin, "secret", lambda: ""):
            user = self._user(login="default@roan.example")
        self.assertEqual(user.keycloak_state, "invited")
        token = [c for c in self.keycloak.calls if c[1] == TOKEN_URL][0]
        self.assertEqual(token[4], ("odoo", "provider-secret"))
        self.provider.client_secret = False
        KeycloakAdmin._tokens.clear()
        with patch.object(keycloak_admin, "secret", lambda: ""):
            other = self._user(login="nosecret@roan.example")
        self.assertIn("no client secret", other.keycloak_error)

    def test_invitation_email_failing_keeps_the_link(self):
        real = self.keycloak.__call__

        def no_smtp(method, url, **kwargs):
            if url.endswith("/execute-actions-email") and not self.smtp:
                self.keycloak.calls.append((method, url, None, None, None))
                return Response(500, {"errorMessage": "Failed to send execute actions email"})
            return real(method, url, **kwargs)

        self.smtp = False
        with patch.object(KeycloakAdmin, "transport", staticmethod(no_smtp)):
            user = self._user(login="nosmtp@roan.example")
            self.assertTrue(user.oauth_uid)
            self.assertEqual(user.keycloak_state, "linked")
            self.assertIn("invitation email was not sent", user.keycloak_error)
            self.smtp = True
            user.action_keycloak_invite()
        self.assertEqual(user.keycloak_state, "invited")
        self.assertFalse(user.keycloak_error)

    def test_check_against_keycloak(self):
        Users = self.env["res.users"].with_context(keycloak_skip=True, no_reset_password=True)
        internal = [(6, 0, [self.env.ref("base.group_user").id])]
        made = {}
        for login, extra in (("active@roan.example", {"requiredActions": []}),
                             ("pending@roan.example", {"requiredActions": ["UPDATE_PASSWORD"]}),
                             ("off@roan.example", {"enabled": False, "requiredActions": []})):
            self.keycloak.next_id += 1
            kc_id = f"00000000-0000-4000-8000-{self.keycloak.next_id:012d}"
            self.keycloak.users[kc_id] = dict({"id": kc_id, "username": login, "email": login, "enabled": True},
                                              **extra)
            made[login] = Users.create({"name": login, "login": login, "group_ids": internal})
        nowhere = Users.create({"name": "Nowhere", "login": "nowhere@roan.example", "group_ids": internal})
        users = nowhere | Users.browse([u.id for u in made.values()])
        self.assertEqual(set(users.mapped("keycloak_state")), {"none"})  # before the check: unknown
        users.action_keycloak_check()
        self.assertEqual(made["active@roan.example"].keycloak_state, "linked")
        self.assertEqual(made["pending@roan.example"].keycloak_state, "invited")
        self.assertEqual(made["off@roan.example"].keycloak_state, "disabled")
        self.assertEqual(nowhere.keycloak_state, "none")
        self.assertEqual(made["active@roan.example"].oauth_provider_id, self.provider)
        self.assertTrue(made["active@roan.example"].oauth_uid)
        self.assertFalse([c for c in self.keycloak.calls if c[0] in ("POST", "PUT") and c[1] != TOKEN_URL])  # nothing made or sent

    def test_resend_invitation(self):
        user = self._user()
        user.action_keycloak_invite()
        self.assertEqual(self.keycloak.users[user.oauth_uid]["events"].count("/execute-actions-email"), 2)
