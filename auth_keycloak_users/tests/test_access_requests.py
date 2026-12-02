"""Access requests: a second person approves every role change (D-027, interim)."""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from ..services.keycloak_admin import PREFIX


@tagged("post_install", "-at_install")
class TestAccessRequests(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True, keycloak_skip=True)
        internal = cls.env.ref("base.group_user")

        def user(login):
            return Users.create({"name": login.title(), "login": login, "group_ids": [(6, 0, [internal.id])]})

        cls.asker, cls.ceo, cls.jane = user("asker"), user("ceo"), user("jane")
        Role = cls.env["keycloak.access.role"]
        cls.approver_role = Role.create({"name": "Test approver", "key": "test-approver"})
        cls.officer = Role.create({"name": "Test officer", "key": "test-officer"})
        cls.admin_role = Role.create({"name": "Test admin", "key": "test-admin", "conflict_ids": [(4, cls.approver_role.id)]})
        cls.approver_role.user_ids = [(4, cls.ceo.id)]
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "approval_required", True)
        params.set_int(PREFIX + "approver_role_id", cls.approver_role.id)

    def request(self, user=None, **values):
        return self.env["keycloak.access.request"].with_user(self.asker).create(dict({
            "user_id": (user or self.jane).id, "add_role_ids": [(4, self.officer.id)], "reason": "New officer",
        }, **values))

    def test_direct_changes_are_refused(self):
        with self.assertRaises(UserError):
            self.jane.access_role_ids = self.officer
        with self.assertRaises(UserError):
            self.officer.user_ids = [(4, self.jane.id)]
        with self.assertRaises(UserError):
            self.env["res.users"].create({"name": "X", "login": "x", "group_ids": [(4, self.officer.group_id.id)]})

    def test_second_person_approves_then_it_applies(self):
        req = self.request()
        req.action_submit()
        self.assertEqual(req.state, "to_approve")
        self.assertEqual(req.activity_ids.user_id, self.ceo)
        with self.assertRaises(UserError):
            req.with_user(self.asker).action_approve()  # not an approver
        req.with_user(self.ceo).action_approve()
        self.assertEqual(req.state, "done")
        self.assertEqual(req.decided_by, self.ceo)
        self.assertEqual(self.jane.access_role_ids, self.officer)
        self.assertIn(self.officer.group_id, self.jane.group_ids)

    def test_approver_never_decides_their_own(self):
        req = self.env["keycloak.access.request"].with_user(self.ceo).create({
            "user_id": self.jane.id, "add_role_ids": [(4, self.officer.id)], "reason": "x"})
        with self.assertRaises(UserError):  # the only approver asked: nobody left to decide
            req.action_submit()
        for_ceo = self.request(user=self.ceo)
        with self.assertRaises(UserError):
            for_ceo.action_submit()  # the only approver is the person it is for

    def test_effective_date_waits(self):
        req = self.request(effective_date=fields.Date.today() + timedelta(days=3))
        req.action_submit()
        req.with_user(self.ceo).action_approve()
        self.assertEqual(req.state, "approved")
        self.assertFalse(self.jane.access_role_ids)
        req.sudo()._step({"effective_date": fields.Date.today()})
        self.env["keycloak.access.request"]._cron_apply_due()
        self.assertEqual(req.state, "done")
        self.assertEqual(self.jane.access_role_ids, self.officer)

    def test_conflict_refused_when_asked(self):
        req = self.request(user=self.ceo, add_role_ids=[(4, self.admin_role.id)])
        with self.assertRaises(ValidationError):
            req.action_submit()

    def test_state_and_requester_cant_be_forged(self):
        with self.assertRaises(UserError):
            self.request(state="approved")
        req = self.request()
        with self.assertRaises(UserError):
            req.write({"state": "done"})
        req.action_submit()
        with self.assertRaises(UserError):
            req.write({"add_role_ids": [(4, self.admin_role.id)]})
        self.assertEqual(req.requested_by, self.asker)

    def test_refuse_and_remove(self):
        req = self.request()
        req.action_submit()
        req.with_user(self.ceo).action_refuse()
        self.assertEqual(req.state, "refused")
        self.assertFalse(self.jane.access_role_ids)
        give = self.request()
        give.action_submit()
        give.with_user(self.ceo).action_approve()
        take = self.request(add_role_ids=False, remove_role_ids=[(4, self.officer.id)], reason="Left")
        take.action_submit()
        take.with_user(self.ceo).action_approve()
        self.assertFalse(self.jane.access_role_ids)
