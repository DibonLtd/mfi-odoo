"""CRM in front of onboarding, and statements on each application."""

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..services.lending import create_body
from .common import FILE, MfiCase
from .test_lending import LENDING_ID, LendingSetup


@tagged("post_install", "-at_install")
class TestStatementsPerApplication(MfiCase):

    def test_client_is_complete_without_statements(self):
        self.assertTrue(self.client.mfi_documents_complete, self.client.mfi_documents_missing)

    def test_onboarding_needs_only_the_id(self):
        client = self._new_client("Only Id", "22334455", "0733000111")
        client.mfi_document_ids.filtered(lambda d: d.kind == "passport_photo").sudo().unlink()
        self.assertTrue(client.mfi_documents_complete, client.mfi_documents_missing)
        client.mfi_document_ids.sudo().unlink()
        self.assertEqual(client.mfi_documents_missing, "National ID")

    def test_application_needs_its_own_statement(self):
        loan = self._new_loan()
        loan.sudo().document_ids.unlink()
        # A statement on the client is an old one: it does not count.
        self.client.write({"mfi_document_ids": [
            Command.create({"kind": "mpesa_statement", "file": FILE, "file_name": "old.pdf"})]})
        self.assertIn("statement", loan.checklist_missing)
        with self.assertRaisesRegex(UserError, "statement"):
            loan.action_submit()
        loan.write({"document_ids": [
            Command.create({"kind": "bank_statement", "file": FILE, "file_name": "bank.pdf"})]})
        self.assertNotIn("statement", loan.checklist_missing)
        loan.action_submit()
        self.assertEqual(loan.state, "pending_information")

    def test_a_new_application_starts_without_statements(self):
        loan = self._new_loan()
        self.assertFalse(loan.copy().document_ids)


@tagged("post_install", "-at_install")
class TestCrmOnboarding(MfiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer.write({"group_ids": [Command.link(cls.env.ref("sales_team.group_sale_salesman").id)]})
        cls.new_stage = cls.env.ref("crm.stage_lead1")
        cls.qualified = cls.env.ref("crm.stage_lead2")
        cls.lead = cls.env["crm.lead"].with_user(cls.officer).create({
            "name": "Chattels loan, KES 20,000", "type": "opportunity", "stage_id": cls.new_stage.id,
            "contact_name": "Neema Achieng Odhiambo", "phone": "0722 111 222",
            "email_from": "neema@example.com", "city": "Kisumu", "expected_revenue": 20000,
        })

    def _onboard(self):
        """Press Onboard client and save the form it opens."""
        action = self.lead.with_user(self.officer).action_mfi_onboard()
        Partner = self.env["res.partner"].with_user(self.officer).with_context(action["context"])
        return Partner.create({"mfi_id_number": "34567890", "mfi_id_type": "national_id"})

    def test_stages_ready_for_onboarding(self):
        self.assertFalse(self.new_stage.mfi_onboarding)
        self.assertTrue(self.qualified.mfi_onboarding)

    def test_onboarding_waits_for_a_qualified_opportunity(self):
        with self.assertRaisesRegex(UserError, "Qualified"):
            self.lead.with_user(self.officer).action_mfi_onboard()

    def test_onboard_fills_the_client_from_the_lead_and_links_both(self):
        self.lead.stage_id = self.qualified
        action = self.lead.with_user(self.officer).action_mfi_onboard()
        self.assertEqual(action["res_model"], "res.partner")
        defaults = self.env["res.partner"].with_context(action["context"]).default_get(
            ["name", "mfi_first_name", "mfi_middle_name", "mfi_last_name", "phone", "email", "mfi_town",
             "mfi_lead_id", "is_mfi_client"])
        self.assertEqual((defaults["mfi_first_name"], defaults["mfi_middle_name"], defaults["mfi_last_name"]),
                         ("Neema", "Achieng", "Odhiambo"))
        self.assertEqual((defaults["phone"], defaults["email"], defaults["mfi_town"]),
                         ("0722 111 222", "neema@example.com", "Kisumu"))
        self.assertEqual(defaults["mfi_lead_id"], self.lead.id)
        # The next of kin's lines are not filled with the client's phone.
        self.assertNotIn("default_phone", action["context"])

        client = self._onboard()
        self.assertTrue(client.is_mfi_client)
        self.assertEqual(client.name, "Neema Achieng Odhiambo")
        self.assertEqual(client.mfi_lead_id, self.lead)
        self.assertEqual(self.lead.partner_id, client)
        self.assertTrue(self.lead.mfi_is_client)
        # Pressed again, it opens the client.
        again = self.lead.with_user(self.officer).action_mfi_onboard()
        self.assertEqual(again["res_id"], client.id)

    def test_lead_ref_goes_to_the_lending_service(self):
        self.lead.stage_id = self.qualified
        client = self._onboard()
        self.assertEqual(self.lead.mfi_lead_ref, f"odoo-lead-{self.lead.id}")
        self.assertEqual(create_body(client)["leadRef"], f"odoo-lead-{self.lead.id}")
        self.assertNotIn("leadRef", create_body(self.client))

    def test_loan_application_from_the_opportunity(self):
        with self.assertRaisesRegex(UserError, "Onboard"):
            self.lead.with_user(self.officer).action_mfi_new_loan()
        self.lead.stage_id = self.qualified
        client = self._onboard()
        action = self.lead.with_user(self.officer).action_mfi_new_loan()
        self.assertEqual(action["context"]["default_principal"], 20000)
        loan = self._new_loan(client=client, by=self.officer)
        loan.lead_id = self.lead
        self.assertEqual(self.lead.mfi_loan_count, 1)
        self.assertEqual(self.lead.with_user(self.officer).action_mfi_view_loans()["domain"],
                         [("lead_id", "=", self.lead.id)])

    def test_smart_buttons_follow_onboarding(self):
        lead = self.lead.with_user(self.officer)
        self.assertEqual(lead.mfi_onboarding_status, "Not started")
        self.assertEqual(lead.mfi_loan_count, 0)
        with self.assertRaisesRegex(UserError, "Qualified"):
            lead.action_mfi_open_onboarding()  # not started: it is Onboard client
        contact = self.env["res.partner"].create({"name": "Baraka (contact)"})
        other = self.env["crm.lead"].create({"name": "Another enquiry", "type": "opportunity",
                                             "partner_id": contact.id})
        self.assertEqual(other.with_user(self.officer).action_mfi_open_contact()["res_id"], contact.id)
        self.lead.stage_id = self.qualified
        client = self._onboard()
        self.assertEqual(lead.mfi_onboarding_status, "Started in Odoo")
        self.assertEqual(lead.action_mfi_open_onboarding()["res_id"], client.id)  # its steps, on the client
        self.assertEqual(lead.action_mfi_open_contact()["views"][0][1], "form")  # the client form
        client.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = "0b7e5a52-6f0c-4d8e-9c1a-3f2b7d9e4a11"
        self.assertEqual(lead.mfi_onboarding_status, "In lending service")
        self.assertEqual(lead.action_mfi_open_onboarding()["tag"], "mfi_loan.lending_onboarding")

    def test_a_returning_client_is_not_onboarded_twice(self):
        self.lead.write({"stage_id": self.qualified.id, "phone": "+254 712 345 678"})  # self.client's phone
        action = self.lead.with_user(self.officer).action_mfi_onboard()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(self.lead.partner_id, self.client)
        self.assertTrue(self.lead.mfi_is_client)
        self.assertEqual(action["params"]["next"]["res_id"], self.client.id)

    def test_the_steps_find_a_client_by_id(self):
        Partner = self.env["res.partner"].with_user(self.officer)
        self.assertEqual(Partner.mfi_client_with_id("12345678")["id"], self.client.id)
        self.assertIs(Partner.mfi_client_with_id("99999999"), False)  # what the browser gets
        with self.assertRaises(AccessError):
            Partner.with_user(self.auditor).mfi_client_with_id("12345678")

    def test_only_onboarding_roles_onboard(self):
        self.lead.stage_id = self.qualified
        salesman = self.env["res.users"].create({
            "name": "Sales only", "login": "sales_only",
            "group_ids": [Command.set([self.env.ref("sales_team.group_sale_salesman").id])]})
        with self.assertRaises(AccessError):
            self.lead.with_user(salesman).action_mfi_onboard()


@tagged("post_install", "-at_install")
class TestOnboardFirst(LendingSetup):
    """Draft 10: a client can borrow once ACTIVE (opened in Kapu Core)."""

    def test_a_loan_application_waits_for_an_active_client(self):
        self.officer.write({"group_ids": [Command.link(self.env.ref("sales_team.group_sale_salesman").id)]})
        self.amani.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = LENDING_ID
        lead = self.env["crm.lead"].create({"name": "Amani", "type": "opportunity", "partner_id": self.amani.id})
        self.assertTrue(lead.mfi_onboarding_done)
        self.stub()  # the stub's client is a DRAFT
        with self.assertRaisesRegex(UserError, "not Active yet"):
            lead.with_user(self.officer).action_mfi_new_loan()
        self.stub(getClient="active")
        self.assertEqual(lead.with_user(self.officer).action_mfi_new_loan()["res_model"], "mfi.loan")

    def test_the_list_says_when_the_core_could_not_be_read(self):
        self.stub(listClients="coreUnavailable")
        page = self.env["res.partner"].mfi_lending_list()["page"]
        self.assertTrue(page["coreUnavailable"])
        self.assertEqual(page["items"][0]["state"], "ACTIVE")

    def test_the_client_form_shows_its_status_and_only_active_clients_apply(self):
        self.amani.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = LENDING_ID
        self.stub(getClient="verifying")
        self.amani.invalidate_recordset(["mfi_lending_status"])
        self.assertEqual(self.amani.mfi_lending_status, "VERIFYING")
        with self.assertRaisesRegex(UserError, "Checks running"):
            self.amani.with_user(self.officer).action_new_mfi_loan()
        self.stub(getClient="active")
        self.amani.invalidate_recordset(["mfi_lending_status"])
        self.assertEqual(self.amani.mfi_lending_status, "ACTIVE")
        self.assertEqual(self.amani.with_user(self.officer).action_new_mfi_loan()["res_model"], "mfi.loan")

    def test_check_status_on_demand_and_by_the_scheduled_job(self):
        self.amani.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = LENDING_ID
        self.stub(getClient="verifying")
        self.amani.with_user(self.officer).action_mfi_lending_check_status()
        self.assertEqual(self.amani.mfi_lending_seen_state, "VERIFYING")
        self.stub(getClient="active")
        self.env["res.partner"]._cron_mfi_lending_check_status()  # static mode: the job runs
        self.assertEqual(self.amani.mfi_lending_seen_state, "ACTIVE")
        self.assertTrue(self.amani.message_ids.filtered(lambda m: "Verified by the lending service" in (m.body or "")))
        self.assertNotIn(self.amani, self.env["res.partner"].search(self.env["res.partner"]._mfi_lending_open_domain()))
