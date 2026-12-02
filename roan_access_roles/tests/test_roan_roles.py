"""Roan Capital's eight roles, as loaded."""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRoanRoles(TransactionCase):

    def test_the_eight_roles(self):
        roles = self.env["keycloak.access.role"].search([("key", "in", [
            "loan-officer", "credit-manager", "head-office", "ceo", "finance-cashier", "collections-officer",
            "auditor", "super-admin"])])
        self.assertEqual(len(roles), 8)
        officer = roles.filtered(lambda r: r.key == "loan-officer")
        self.assertIn(self.env.ref("mfi_loan.group_mfi_loan_officer"), officer.implied_group_ids)
        self.assertIn("lending-service:client.submit", officer.permission_keys)
        self.assertFalse(roles.filtered(lambda r: r.key == "super-admin").permission_keys)

    def test_never_held_together_and_approver(self):
        ref = self.env.ref
        self.assertIn(ref("roan_access_roles.role_ceo"), ref("roan_access_roles.role_super_admin").conflict_ids)
        self.assertIn(ref("roan_access_roles.role_credit_manager"),
                      ref("roan_access_roles.role_finance_cashier").conflict_ids)
        self.assertEqual(len(ref("roan_access_roles.role_auditor").conflict_ids), 7)
        self.assertEqual(self.env["ir.config_parameter"].sudo().get_int("auth_keycloak_users.approver_role_id"),
                         ref("roan_access_roles.role_ceo").id)

    def test_permissions_attach_once_loaded(self):
        Perm = self.env["keycloak.role"]
        for i, name in enumerate(["client.read", "client.create", "client.update", "client.phone",
                                  "client.documents", "client.submit"]):
            Perm.create({"client_id": "lending-service", "name": name, "keycloak_id": f"id-{i}"})
        officer = self.env.ref("roan_access_roles.role_loan_officer")
        officer._attach_permission_keys()
        self.assertEqual(len(officer.permission_ids), 6)
        self.assertFalse(officer.permission_keys)  # once: the tab is the list from now on
