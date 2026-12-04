"""Applications to review, actions done, and each lead generator's turnaround."""

from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import MfiCase
from .test_apply import FORM


@tagged("post_install", "-at_install")
class TestCrmPipeline(MfiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer.write({"group_ids": [(4, cls.env.ref("sales_team.group_sale_salesman").id)]})

    def invite(self):
        wizard = self.env["mfi.apply.invite"].with_user(self.officer).create(
            {"name": "Neema Odhiambo", "phone": "0722 111 222", "channel": "sms"})
        wizard.action_send()
        return self.env["crm.lead"].search([("contact_name", "=", "Neema Odhiambo")], order="id desc", limit=1)

    def test_lead_source_and_generator_on_every_lead(self):
        lead = self.invite()
        self.assertEqual(lead.mfi_lead_generator_id, self.officer)
        self.assertEqual(lead.source_id.name, "Application link")
        walk_in = self.env["crm.lead"].with_user(self.officer).create({"name": "Walk-in", "type": "opportunity"})
        self.assertEqual(walk_in.mfi_lead_generator_id, self.officer)  # whoever created it

    def test_from_link_to_review_to_onboarded(self):
        lead = self.invite()
        self.assertEqual(lead.mfi_application_state, "link_sent")
        Lead = self.env["crm.lead"]
        self.assertNotIn(lead, Lead.search([("mfi_application_state", "=", "to_review")]))
        values = {k: v for k, v in FORM.items()}
        values["mfi_applicant_consent"] = True
        lead.sudo().mfi_apply_sent_at = fields.Datetime.now() - timedelta(hours=5)
        lead._mfi_apply_submit(values)
        self.assertEqual(lead.mfi_application_state, "to_review")
        self.assertIn(lead, Lead.search([("mfi_application_state", "=", "to_review")]))  # the review list
        self.assertAlmostEqual(lead.mfi_hours_to_fill, 5.0, delta=0.2)
        review = lead.activity_ids.filtered(lambda a: a.summary == "Review the customer's application")
        self.assertEqual(review.user_id, self.officer)
        # Onboarded: status, timestamp, and the review to-do marked done (shown in the chatter)
        client = self._new_client("Neema Achieng Odhiambo", "34567890", "0722 111 222")
        lead.sudo().partner_id = client
        self.assertEqual(lead.mfi_application_state, "onboarded")
        self.assertTrue(lead.mfi_onboarded_at)
        self.assertEqual(lead.mfi_onboarded_count, 1)
        self.assertFalse(lead.activity_ids.filtered(lambda a: a.summary == "Review the customer's application"))
        self.assertTrue(lead.message_ids.filtered(lambda m: "Onboarded as client" in (m.body or "")))

    def test_details_filled_by_staff_also_count_as_ready(self):
        lead = self.env["crm.lead"].create({"name": "Walk-in", "type": "opportunity"})
        self.assertEqual(lead.mfi_application_state, "new")
        lead.write({"mfi_first_name": "Baraka", "mfi_last_name": "Mwangi", "mfi_id_number": "23456789",
                    "mfi_date_of_birth": "1990-01-01"})
        self.assertEqual(lead.mfi_application_state, "to_review")

    def test_report_measures_per_lead_generator(self):
        lead = self.invite()
        lead.sudo().partner_id = self._new_client("Neema Achieng Odhiambo", "34567890", "0722 111 222")
        groups = self.env["crm.lead"]._read_group(
            [("id", "=", lead.id)], ["mfi_lead_generator_id"],
            ["mfi_onboarded_count:sum", "mfi_hours_lead_to_client:avg"])
        self.assertEqual(groups[0][0], self.officer)
        self.assertEqual(groups[0][1], 1)
