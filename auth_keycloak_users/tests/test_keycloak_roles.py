"""Keycloak roles given by Odoo groups, against a fake Keycloak with roles."""

import re

from odoo.tests import tagged

from ..services.keycloak_admin import PREFIX, KeycloakAdmin
from .test_keycloak_users import BASE, FakeKeycloak, Response, TestKeycloakUsers

LENDING_UUID = "aaaaaaaa-0000-4000-8000-000000000001"


class FakeKeycloakWithRoles(FakeKeycloak):
    def __init__(self):
        super().__init__()
        self.realm_roles = [{"id": "11111111-0000-4000-8000-000000000001", "name": "offline_access"}]
        self.client_roles = {LENDING_UUID: [
            {"id": f"22222222-0000-4000-8000-00000000000{i}", "name": name, "description": f"Can {name}"}
            for i, name in enumerate(["client.read", "client.create", "client.reveal"], 1)]}
        self.mappings = {}  # (user id, client uuid or "realm") -> {name: role}

    def __call__(self, method, url, **kwargs):
        path = url.replace(BASE, "")
        if path == "/clients" and method == "GET":
            self.calls.append((method, path, kwargs.get("params"), None, None))
            return Response(200, [{"id": LENDING_UUID, "clientId": "lending-service"}]
                            if kwargs["params"]["clientId"] == "lending-service" else [])
        if path == "/roles" and method == "GET":
            return Response(200, self.realm_roles)
        match = re.fullmatch(r"/clients/([0-9a-f-]+)/roles", path)
        if match and method == "GET":
            return Response(200, self.client_roles[match.group(1)])
        match = re.fullmatch(r"/users/([0-9a-f-]+)/role-mappings/(realm|clients/([0-9a-f-]+))", path)
        if match:
            self.calls.append((method, path, None, kwargs.get("json"), None))
            key = (match.group(1), match.group(3) or "realm")
            current = self.mappings.setdefault(key, {})
            if method == "GET":
                return Response(200, list(current.values()))
            for role in kwargs["json"]:
                if method == "POST":
                    current[role["name"]] = role
                else:
                    current.pop(role["name"], None)
            return Response(204)
        return super().__call__(method, url, **kwargs)


@tagged("post_install", "-at_install")
class TestKeycloakRoles(TestKeycloakUsers):
    """Runs the user tests again with roles on, plus the role tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "roles_enabled", True)
        params.set_str(PREFIX + "role_clients", "lending-service")
        cls.officers = cls.env["res.groups"].create({"name": "Test officers"})
        cls.managers = cls.env["res.groups"].create({"name": "Test managers",
                                                     "implied_ids": [(4, cls.officers.id)]})

    def setUp(self):
        super().setUp()
        self.keycloak.__class__ = FakeKeycloakWithRoles
        FakeKeycloakWithRoles.__init__(self.keycloak)
        self.Role = self.env["keycloak.role"]
        self.Role.action_load_from_keycloak()

    def role(self, name):
        return self.Role.search([("name", "=", name)])

    def lending_roles(self, user):
        return set(self.keycloak.mappings.get((user.oauth_uid, LENDING_UUID), {}))

    def test_load_roles(self):
        self.assertEqual(sorted(self.Role.search([]).mapped("display_name")), [
            "lending-service: client.create", "lending-service: client.read", "lending-service: client.reveal",
            "offline_access"])
        self.keycloak.client_roles[LENDING_UUID].pop()  # client.reveal deleted in Keycloak
        self.Role.action_load_from_keycloak()
        self.assertTrue(self.role("client.reveal").missing)
        self.assertEqual(len(self.Role.search([])), 4)  # nothing deleted

    def test_new_user_gets_the_roles_of_its_groups(self):
        (self.role("client.read") | self.role("client.create")).group_ids = self.officers
        self.role("client.reveal").group_ids = self.managers
        officer = self._user(group_ids=[(6, 0, [self.env.ref("base.group_user").id, self.officers.id])])
        self.assertEqual(self.lending_roles(officer), {"client.read", "client.create"})
        manager = self._user(login="m@roan.example",
                             group_ids=[(6, 0, [self.env.ref("base.group_user").id, self.managers.id])])
        # implied group: a manager is also an officer
        self.assertEqual(self.lending_roles(manager), {"client.read", "client.create", "client.reveal"})

    def test_group_changes_add_and_remove_roles(self):
        self.role("client.read").group_ids = self.officers
        user = self._user()
        self.assertEqual(self.lending_roles(user), set())
        user.group_ids = [(4, self.officers.id)]
        self.assertEqual(self.lending_roles(user), {"client.read"})
        self.officers.user_ids = [(3, user.id)]  # removed from the group's side
        self.assertEqual(self.lending_roles(user), set())

    def test_unmapped_roles_are_left_alone(self):
        user = self._user()
        self.keycloak.mappings[(user.oauth_uid, LENDING_UUID)] = {
            "client.reveal": {"id": "22222222-0000-4000-8000-000000000003", "name": "client.reveal"}}
        self.role("client.read").group_ids = self.officers
        user.group_ids = [(4, self.officers.id)]
        self.assertEqual(self.lending_roles(user), {"client.read", "client.reveal"})

    def test_mapping_changes_apply_to_members(self):
        user = self._user(group_ids=[(6, 0, [self.env.ref("base.group_user").id, self.officers.id])])
        self.role("client.create").group_ids = self.officers
        self.assertEqual(self.lending_roles(user), {"client.create"})
        self.role("client.create").group_ids = False
        self.assertEqual(self.lending_roles(user), set())

    def test_failure_is_retried(self):
        self.role("client.read").group_ids = self.officers
        user = self._user()
        self.keycloak.down = True
        KeycloakAdmin._tokens.clear()
        user.group_ids = [(4, self.officers.id)]
        self.assertTrue(user.keycloak_roles_pending)
        self.assertTrue(user.keycloak_roles_error)
        self.keycloak.down = False
        self.env["res.users"]._cron_keycloak_retry()
        self.assertFalse(user.keycloak_roles_pending)
        self.assertEqual(self.lending_roles(user), {"client.read"})
