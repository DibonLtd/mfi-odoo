"""Access roles (D-027): defined in Odoo, published to Keycloak as realm roles that
include service permissions, and given to their holders. Against a fake Keycloak."""

import re
import uuid

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from ..services.keycloak_admin import PREFIX, KeycloakAdmin
from .test_keycloak_users import BASE, FakeKeycloak, Response, TestKeycloakUsers

LENDING_UUID = "aaaaaaaa-0000-4000-8000-000000000001"


class FakeKeycloakWithRoles(FakeKeycloak):
    """Adds the lending-service client and its permissions, realm roles with composites
    and attributes, and users' realm role mappings."""

    def __init__(self):
        super().__init__()
        self.client_roles = {LENDING_UUID: [
            {"id": f"22222222-0000-4000-8000-00000000000{i}", "name": name, "description": f"Can {name}",
             "clientRole": True, "containerId": LENDING_UUID}
            for i, name in enumerate(["client.read", "client.create", "client.submit", "client.reveal"], 1)]}
        self.realm_roles = {"offline_access": {"id": str(uuid.uuid4()), "name": "offline_access", "attributes": {}}}
        self.composites = {}  # realm role name -> {id: role}
        self.mappings = {}  # user id -> {name: role}

    def __call__(self, method, url, **kwargs):
        path = url.replace(BASE, "")
        body = kwargs.get("json")
        if path == "/clients" and method == "GET":
            found = kwargs["params"]["clientId"] == "lending-service"
            return Response(200, [{"id": LENDING_UUID, "clientId": "lending-service"}] if found else [])
        match = re.fullmatch(r"/clients/([0-9a-f-]+)/roles", path)
        if match and method == "GET":
            return Response(200, self.client_roles[match.group(1)])
        if path == "/roles" and method == "POST":
            role = dict(body, id=str(uuid.uuid4()))
            self.realm_roles[body["name"]] = role
            return Response(201)
        match = re.fullmatch(r"/roles/([a-z0-9_-]+)(/composites)?", path)
        if match:
            name, composites = match.groups()
            role = self.realm_roles.get(name)
            if role is None:
                return Response(404, {"error": "Could not find role"})
            if not composites:
                if method == "GET":
                    return Response(200, role)
                if method == "PUT":
                    role.update({k: v for k, v in body.items() if k != "id"})
                    return Response(204)
                if method == "DELETE":
                    del self.realm_roles[name]
                    return Response(204)
            current = self.composites.setdefault(name, {})
            if method == "GET":
                return Response(200, list(current.values()))
            everything = {r["id"]: r for roles in self.client_roles.values() for r in roles}
            for r in body:
                if method == "POST":
                    current[r["id"]] = everything[r["id"]]
                else:
                    current.pop(r["id"], None)
            return Response(204)
        match = re.fullmatch(r"/users/([0-9a-f-]+)/role-mappings/realm", path)
        if match:
            current = self.mappings.setdefault(match.group(1), {})
            if method == "GET":
                return Response(200, list(current.values()))
            for r in body:
                if method == "POST":
                    current[r["name"]] = r
                else:
                    current.pop(r["name"], None)
            return Response(204)
        return super().__call__(method, url, **kwargs)


@tagged("post_install", "-at_install")
class TestAccessRoles(TestKeycloakUsers):
    """Runs the user tests again with access roles on, plus the access role tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "roles_enabled", True)
        params.set_str(PREFIX + "role_clients", "lending-service")
        cls.odoo_rights = cls.env["res.groups"].create({"name": "Test: officer rights in Odoo"})

    def setUp(self):
        super().setUp()
        self.keycloak.__class__ = FakeKeycloakWithRoles
        FakeKeycloakWithRoles.__init__(self.keycloak)
        self.env["keycloak.role"].action_load_from_keycloak()

    def perm(self, *names):
        return self.env["keycloak.role"].search([("name", "in", names)])

    def officer_role(self, **values):
        return self.env["keycloak.access.role"].create(dict({
            "name": "Credit officer", "key": "credit-officer", "description": "Applications and clients",
            "implied_group_ids": [(4, self.odoo_rights.id)],
            "permission_ids": [(6, 0, self.perm("client.read", "client.create", "client.submit").ids)],
        }, **values))

    def realm_roles_of(self, user):
        return set(self.keycloak.mappings.get(user.oauth_uid, {}))

    def bundled(self, key):
        return {r["name"] for r in self.keycloak.composites.get(key, {}).values()}

    # ------------------------------------------------------------------

    def test_permissions_are_read_not_made(self):
        Perm = self.env["keycloak.role"]
        self.assertEqual(sorted(Perm.search([]).mapped("display_name")), [
            "lending-service: client.create", "lending-service: client.read",
            "lending-service: client.reveal", "lending-service: client.submit"])
        self.keycloak.client_roles[LENDING_UUID].pop()  # the service drops client.reveal
        Perm.search([]).action_load_from_keycloak()  # as the header button calls it, on the list's records
        self.assertTrue(self.perm("client.reveal").missing)
        self.assertEqual(len(Perm.search([])), 4)  # nothing deleted

    def test_role_is_published_as_a_composite_realm_role(self):
        role = self.officer_role()
        self.assertEqual(role.keycloak_state, "published")
        realm_role = self.keycloak.realm_roles["credit-officer"]
        self.assertEqual(realm_role["attributes"], {"managed-by": ["odoo"]})
        self.assertEqual(realm_role["description"], "Applications and clients")
        self.assertEqual(self.bundled("credit-officer"), {"client.read", "client.create", "client.submit"})
        role.permission_ids = [(3, self.perm("client.submit").id), (4, self.perm("client.reveal").id)]
        self.assertEqual(self.bundled("credit-officer"), {"client.read", "client.create", "client.reveal"})

    def test_holding_a_role_gives_odoo_groups_and_the_keycloak_role(self):
        role = self.officer_role()
        user = self._user()
        user.access_role_ids = role
        self.assertIn(self.odoo_rights, user.all_group_ids)
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})
        self.assertEqual(role.user_ids, user)
        user.access_role_ids = False
        self.assertNotIn(self.odoo_rights, user.all_group_ids)
        self.assertEqual(self.realm_roles_of(user), set())

    def test_held_by_from_the_role_side(self):
        role = self.officer_role()
        user = self._user()
        role.user_ids = [(4, user.id)]
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})
        self.assertEqual(user.access_role_ids, role)

    def test_new_user_created_with_a_role(self):
        role = self.officer_role()
        user = self._user(login="newofficer@roan.example",
                          group_ids=[(6, 0, [self.env.ref("base.group_user").id, role.group_id.id])])
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})

    def test_groups_picked_on_the_user_form_count_as_the_role(self):
        """Settings → Users: picking the role's group (e.g. Microfinance: Loan Officer) on a
        new user gives the Keycloak role too, as holding the access role does."""
        role = self.officer_role()
        user = self._user(login="formofficer@roan.example",
                          group_ids=[(6, 0, [self.env.ref("base.group_user").id, self.odoo_rights.id])])
        self.assertEqual(user.access_role_ids, role)
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})
        user.group_ids = [(3, self.odoo_rights.id)]  # unpicked on the form
        self.assertEqual(self.realm_roles_of(user), set())
        user.group_ids = [(4, self.odoo_rights.id)]  # picked on an existing user
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})
        user.access_role_ids = False  # taken away on the Access roles tab: the group goes too
        self.assertNotIn(self.odoo_rights, user.all_group_ids)
        self.assertEqual(self.realm_roles_of(user), set())

    def test_conflicts_and_approval_apply_to_groups_picked_on_the_form(self):
        auditing = self.env["res.groups"].create({"name": "Test: auditing in Odoo"})
        self.officer_role()
        self.env["keycloak.access.role"].create({
            "name": "Test auditor", "key": "test-auditor", "implied_group_ids": [(4, auditing.id)],
            "conflict_ids": [(4, self.env["keycloak.access.role"].search([("key", "=", "credit-officer")]).id)]})
        user = self._user()
        user.group_ids = [(4, self.odoo_rights.id)]
        with self.assertRaises(ValidationError):
            user.group_ids = [(4, auditing.id)]
        with self.assertRaises(ValidationError):
            self._user(login="both@roan.example", group_ids=[(6, 0, [
                self.env.ref("base.group_user").id, self.odoo_rights.id, auditing.id])])
        self.env["ir.config_parameter"].sudo().set_bool("auth_keycloak_users.approval_required", True)
        with self.assertRaises(UserError):
            user.group_ids = [(3, self.odoo_rights.id)]  # no going round the approval

    def test_a_role_giving_only_everyones_groups_is_not_held_by_default(self):
        role = self.officer_role(implied_group_ids=[(6, 0, [self.env.ref("base.group_user").id])])
        self.assertFalse(role in self._user().access_role_ids)

    def test_archiving_a_role_takes_it_back(self):
        role = self.officer_role()
        user = self._user()
        user.access_role_ids = role
        role.active = False
        self.assertEqual(self.realm_roles_of(user), set())
        role.active = True
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})

    def test_roles_made_by_hand_are_left_alone(self):
        user = self._user()
        self.keycloak.mappings[user.oauth_uid] = {"offline_access": {"id": "x", "name": "offline_access"}}
        self.officer_role().user_ids = [(4, user.id)]
        self.assertEqual(self.realm_roles_of(user), {"offline_access", "credit-officer"})
        hand_made = {"id": str(uuid.uuid4()), "name": "committee", "attributes": {}}
        self.keycloak.realm_roles["committee"] = hand_made
        clash = self.env["keycloak.access.role"].create({"name": "Committee", "key": "committee"})
        self.assertEqual(clash.keycloak_state, "failed")
        self.assertIn("Odoo did not make", clash.keycloak_error)

    def test_conflicting_roles_are_refused(self):
        admin_role = self.env["keycloak.access.role"].create({"name": "Administrator", "key": "administrator"})
        approver = self.env["keycloak.access.role"].create({"name": "Access approver", "key": "access-approver",
                                                             "conflict_ids": [(4, admin_role.id)]})
        user = self._user()
        user.access_role_ids = admin_role
        with self.assertRaises(ValidationError):
            user.access_role_ids = admin_role | approver
        with self.assertRaises(ValidationError):
            approver.user_ids = [(4, user.id)]

    def test_published_key_is_fixed_and_unlink_needs_no_holders(self):
        role = self.officer_role()
        with self.assertRaises(UserError):
            role.key = "loan-officer"
        user = self._user()
        user.access_role_ids = role
        with self.assertRaises(UserError):
            role.unlink()
        user.access_role_ids = False
        group = role.group_id
        role.unlink()
        self.assertNotIn("credit-officer", self.keycloak.realm_roles)
        self.assertFalse(group.exists())

    def test_failure_is_retried(self):
        role = self.officer_role()
        user = self._user()
        self.keycloak.down = True
        KeycloakAdmin._tokens.clear()
        user.access_role_ids = role
        self.assertTrue(user.keycloak_roles_pending)
        self.keycloak.down = False
        self.env["res.users"]._cron_keycloak_retry()
        self.assertFalse(user.keycloak_roles_pending)
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})

    def test_header_buttons_as_the_web_client_calls_them(self):
        """The list's header buttons go through call_kw with the list's ids (often none):
        exactly the call that failed with "takes 1 positional argument but 2 were given"."""
        from odoo.service.model import call_kw  # noqa: PLC0415
        self.officer_role()
        for model, method in (("keycloak.role", "action_load_from_keycloak"),
                              ("keycloak.access.role", "action_publish_all")):
            for ids in ([], self.env[model].search([]).ids):
                with self.subTest(method=method, ids=ids):
                    result = call_kw(self.env[model], method, [ids], {})
                    self.assertEqual(result["tag"], "display_notification")

    def test_publish_all_repairs_keycloak(self):
        role = self.officer_role()
        user = self._user()
        user.access_role_ids = role
        self.keycloak.composites["credit-officer"].clear()  # changed by hand in Keycloak
        self.keycloak.mappings[user.oauth_uid].clear()
        # As the list's header button calls it: with the list's records as an argument-less call on them.
        self.env["keycloak.access.role"].search([]).action_publish_all()
        self.assertEqual(self.bundled("credit-officer"), {"client.read", "client.create", "client.submit"})
        self.assertEqual(self.realm_roles_of(user), {"credit-officer"})
