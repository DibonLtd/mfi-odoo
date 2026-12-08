"""The application link: staff send it, the customer fills it in, onboarding starts from it."""

from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import MfiCase

FORM = {
    "mfi_first_name": "Neema", "mfi_middle_name": "Achieng", "mfi_last_name": "Odhiambo",
    "mfi_id_type": "national_id", "mfi_id_number": "34567890", "mfi_date_of_birth": "1992-05-14",
    "mfi_kra_pin": "a123456789b", "phone": "0722 111 222", "email_from": "neema@example.com",
    "mfi_county": "Kisumu", "city": "Kisumu", "mfi_business_type": "Fish trader",
    "mfi_business_location": "Kibuye market", "expected_revenue": "25000", "mfi_loan_purpose": "Stock",
    "mfi_kin_name": "Otieno Odhiambo", "mfi_kin_relationship": "Brother", "mfi_kin_phone": "0711 222 333",
    "mfi_applicant_consent": "1",
}


@tagged("post_install", "-at_install")
class TestApplicationLink(HttpCase, MfiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer.write({"group_ids": [(4, cls.env.ref("sales_team.group_sale_salesman").id)]})

    def send(self, channel="sms", **values):
        wizard = self.env["mfi.apply.invite"].with_user(self.officer).create(dict(
            {"name": "Neema Odhiambo", "phone": "0722 111 222", "email": "neema@example.com",
             "amount": 20000, "channel": channel}, **values))
        action = wizard.action_send()
        lead = self.env["crm.lead"].search([("contact_name", "=", "Neema Odhiambo")], order="id desc", limit=1)
        return lead, lead.sudo().mfi_apply_token, action

    def submit(self, token, **changes):
        page = self.url_open(f"/mfi/apply/{token}")
        csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        return self.url_open(f"/mfi/apply/{token}", data=dict(FORM, csrf_token=csrf, **changes))

    def test_the_link_creates_the_senders_opportunity(self):
        lead, token, _action = self.send()
        self.assertEqual(lead.user_id, self.officer)  # the sender's opportunity
        self.assertEqual(lead.source_id, self.env.ref("mfi_loan.utm_source_application_link"))
        self.assertEqual(lead.type, "opportunity")
        self.assertTrue(token)
        self.assertIn(f"/mfi/apply/{token}", lead.message_ids[0].body)  # in the chatter, to share another way
        sms = self.env["sms.sms"].search([("body", "ilike", token)])
        self.assertEqual(sms.number, "+254722111222")

    def test_channels(self):
        self.assertEqual(self.env["mfi.apply.invite"].default_get(["channel"])["channel"], "email")
        lead, token, _action = self.send("email")
        self.assertTrue(self.env["mail.mail"].search([("body_html", "ilike", token)]) or
                        self.env["mail.message"].search([("body", "ilike", token)]))
        lead, token, action = self.send("whatsapp")
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertTrue(action["url"].startswith("https://wa.me/254722111222?text="))
        self.assertIn(token, action["url"])
        from odoo.exceptions import UserError  # noqa: PLC0415
        with self.assertRaises(UserError):
            self.send("email", email=False)  # email chosen, no address
        # From an opportunity: the same form, filled from it, choosing the channel
        opened = lead.with_user(self.officer).action_mfi_send_application_link()
        self.assertEqual(opened["res_model"], "mfi.apply.invite")
        self.assertEqual(opened["context"]["default_lead_id"], lead.id)

    def test_the_customer_fills_it_in_and_onboarding_starts_from_it(self):
        lead, token, _action = self.send()
        page = self.url_open(f"/mfi/apply/{token}")
        self.assertIn('value="Neema"', page.text)  # what staff typed is already there
        done = self.submit(token)
        self.assertIn("Thank you", done.text)
        lead = lead.sudo()
        self.assertEqual((lead.mfi_first_name, lead.mfi_last_name, lead.mfi_id_number),
                         ("Neema", "Odhiambo", "34567890"))
        self.assertEqual(lead.mfi_kra_pin, "A123456789B")
        self.assertEqual(lead.expected_revenue, 25000)
        self.assertTrue(lead.mfi_applicant_consent_at and lead.mfi_apply_done_at)
        self.assertFalse(lead.mfi_apply_token)  # once only
        self.assertIn("no longer works", self.url_open(f"/mfi/apply/{token}").text)
        # Next in the pipeline: onboarding, not a loan application
        self.assertTrue(lead.stage_id.mfi_onboarding)
        self.assertEqual(lead.mfi_application_state, "to_review")
        self.assertFalse(lead.mfi_is_client)
        # Onboard client opens the onboarding steps, filled from what the customer entered
        action = lead.with_user(self.officer).action_mfi_onboard()
        self.assertEqual(action["views"][0][0], self.env.ref("mfi_loan.mfi_client_view_form").id)
        defaults = self.env["res.partner"].with_user(self.officer).with_context(action["context"]).default_get(
            ["mfi_first_name", "mfi_middle_name", "mfi_id_number", "mfi_date_of_birth", "mfi_business_type",
             "mfi_next_of_kin_ids", "is_mfi_client", "mfi_consent_to_checks"])
        self.assertEqual((defaults["mfi_first_name"], defaults["mfi_middle_name"]), ("Neema", "Achieng"))
        self.assertEqual(defaults["mfi_id_number"], "34567890")
        self.assertEqual(defaults["mfi_business_type"], "Fish trader")
        self.assertEqual(defaults["mfi_next_of_kin_ids"][0][2]["full_name"], "Otieno Odhiambo")
        self.assertFalse(defaults.get("mfi_consent_to_checks"))  # recorded by the officer, with the client

    def test_mistakes_are_shown_and_nothing_is_saved(self):
        lead, token, _action = self.send()
        page = self.submit(token, mfi_date_of_birth="2015-01-01", phone="12345", mfi_applicant_consent="")
        self.assertIn("18 or older", page.text)
        self.assertIn("Kenyan mobile number", page.text)
        self.assertIn("Agree to the checks", page.text)
        self.assertFalse(lead.sudo().mfi_apply_done_at)
        self.assertEqual(lead.sudo().mfi_apply_token, token)  # still usable

    def test_an_expired_or_unknown_link(self):
        lead, token, _action = self.send()
        lead.sudo().mfi_apply_expires = fields.Datetime.now() - timedelta(minutes=1)
        self.assertIn("no longer works", self.url_open(f"/mfi/apply/{token}").text)
        self.assertIn("no longer works", self.url_open("/mfi/apply/not-a-real-link-0000000000").text)

    def test_an_existing_client_is_linked_not_onboarded_again(self):
        lead, token, _action = self.send()
        self.submit(token, mfi_id_number="12345678")  # self.client's ID
        lead = lead.sudo()
        self.assertEqual(lead.partner_id, self.client)
        self.assertTrue(lead.message_ids.filtered(lambda m: "not onboarded again" in (m.body or "")))
        self.assertFalse(lead.activity_ids.filtered(lambda a: a.summary == "Review the customer's application"))
        self.assertEqual(self.env["res.partner"].search_count([("mfi_id_number", "=", "12345678")]), 1)
        # Onboard client goes on from where the client's onboarding stands
        action = lead.with_user(self.officer).action_mfi_onboard()
        self.assertEqual(action["res_id"], self.client.id)

    def test_loan_applications_wait_for_onboarding_in_the_lending_service(self):
        from odoo.exceptions import UserError  # noqa: PLC0415
        from odoo.addons.mfi_lending_api.services.config import PREFIX  # noqa: PLC0415
        self.env["ir.config_parameter"].sudo().set_bool(PREFIX + "enabled", True)
        lead, token, _action = self.send()
        self.submit(token)
        lead = lead.sudo()
        Partner = self.env["res.partner"].with_user(self.officer).with_context(
            lead.with_user(self.officer).action_mfi_onboard()["context"])
        client = Partner.create({"mfi_id_number": "34567890", "mfi_id_type": "national_id"})
        self.assertEqual(lead.partner_id, client)
        self.assertEqual(lead.mfi_application_state, "onboarding")  # a client, steps not finished
        self.assertFalse(lead.mfi_onboarding_done)
        self.assertFalse(lead.mfi_onboarded_at)
        with self.assertRaisesRegex(UserError, "Finish onboarding"):
            lead.with_user(self.officer).action_mfi_new_loan()
        self.assertEqual(lead.with_user(self.officer).action_mfi_open_onboarding()["res_id"], client.id)
        client.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = "0b7e5a52-6f0c-4d8e-9c1a-3f2b7d9e4a11"
        self.assertTrue(lead.mfi_onboarding_done)
        self.assertEqual(lead.mfi_application_state, "onboarded")
        self.assertTrue(lead.mfi_onboarded_at)
        self.assertEqual(lead.with_user(self.officer).action_mfi_new_loan()["res_model"], "mfi.loan")
        # The client's smart buttons: its opportunity, onboarding, applications
        self.assertEqual(client.mfi_opportunity_count, 1)
        self.assertEqual(client.with_user(self.officer).action_mfi_view_opportunities()["res_id"], lead.id)

    def test_odd_input_is_a_message_not_a_crash(self):
        from unittest.mock import patch  # noqa: PLC0415
        from ..models.crm_lead_apply import check_application  # noqa: PLC0415
        values = dict(FORM, mfi_applicant_consent=True)
        for amount in ("nan", "inf", "1e308", "-5"):
            self.assertIn("expected_revenue", check_application(self.env, dict(values, expected_revenue=amount)))
        self.assertIn("mfi_date_of_birth", check_application(self.env, dict(values, mfi_date_of_birth="31/02/1990")))
        with patch("odoo.fields.Date.context_today", return_value=fields.Date.to_date("2028-02-29")):
            self.assertFalse(check_application(self.env, values))  # 29 February: no crash

    def test_the_link_never_changes_a_contacts_phone(self):
        contact = self.env["res.partner"].create({"name": "Neema Odhiambo", "phone": "0700 000 001"})
        lead, token, _action = self.send()
        lead.sudo().partner_id = contact
        self.submit(token)
        self.assertEqual(contact.phone, "0700 000 001")
        self.assertTrue(lead.sudo().message_ids.filtered(lambda m: "were kept" in (m.body or "")))
