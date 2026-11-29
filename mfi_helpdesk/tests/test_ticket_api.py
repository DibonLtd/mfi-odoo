"""The lending service opens Helpdesk tickets through the API."""

import json

from odoo import Command
from odoo.tests import HttpCase, tagged

from ..controllers.main import PATH, SCOPE


@tagged("post_install", "-at_install")
class TestTicketApi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.team = cls.env["helpdesk.team"].create({"name": "Client care"})
        cls.env["ir.config_parameter"].sudo().set_str("mfi_helpdesk.team_id", str(cls.team.id))
        cls.robot = cls.env["res.users"].create({
            "name": "Lending service (API)", "login": "lending_api",
            "group_ids": [Command.set([cls.env.ref("base.group_portal").id,
                                       cls.env.ref("mfi_helpdesk.group_lending_api").id])],
        })
        cls.key = cls.env["res.users.apikeys"].with_user(cls.robot).sudo()._generate(SCOPE, "lending", None)
        cls.client = cls.env["res.partner"].create({
            "name": "Amani Otieno", "is_mfi_client": True, "mfi_id_number": "23456789",
            "phone": "0712345678", "email": "amani@example.com",
        })
        cls.client.sudo().with_context(mfi_lending_sync=True).mfi_lending_client_id = "c-1"

    def post(self, body, key=None, idempotency_key=None):
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key or self.key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data = body if isinstance(body, (str, bytes)) else json.dumps(body)
        return self.url_open(PATH, data=data, headers=headers)

    def test_ticket_for_a_known_client(self):
        response = self.post({"subject": "Payment not showing", "description": "Paid KES 1,000 <b>Tuesday</b>.",
                              "type": "COMPLAINT", "priority": "HIGH", "clientId": "c-1", "reference": "CASE-9"})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        ticket = self.env["helpdesk.ticket"].browse(body["id"])
        self.assertEqual(ticket.name, "Payment not showing")
        self.assertEqual(ticket.team_id, self.team)
        self.assertEqual(ticket.partner_id, self.client)
        self.assertEqual(ticket.priority, "2")
        self.assertEqual(ticket.tag_ids.name, "Complaint")
        self.assertEqual(ticket.mfi_source_ref, "CASE-9")
        self.assertIn("&lt;b&gt;", ticket.description)  # plain text, escaped
        self.assertEqual(ticket.create_uid, self.robot)
        self.assertTrue(body["clientLinked"])
        self.assertEqual(body["number"], ticket.ticket_ref)

    def test_ticket_for_a_client_odoo_does_not_have(self):
        response = self.post({"subject": "Query", "clientId": "c-unknown",
                              "contact": {"name": "Baraka", "phone": "0711000000", "email": "b@example.com"}})
        self.assertEqual(response.status_code, 201, response.text)
        ticket = self.env["helpdesk.ticket"].browse(response.json()["id"])
        # Helpdesk makes a contact from the email, as for any ticket; it is not a client.
        self.assertFalse(ticket.partner_id.is_mfi_client)
        self.assertEqual((ticket.partner_name, ticket.partner_phone, ticket.partner_email),
                         ("Baraka", "0711000000", "b@example.com"))
        self.assertEqual(ticket.mfi_lending_client_id, "c-unknown")
        self.assertFalse(response.json()["clientLinked"])

    def test_same_idempotency_key_opens_one_ticket(self):
        first = self.post({"subject": "Once"}, idempotency_key="k-1")
        again = self.post({"subject": "Once"}, idempotency_key="k-1")
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(self.env["helpdesk.ticket"].search_count([("mfi_idempotency_key", "=", "k-1")]), 1)

    def test_refusals_name_the_field(self):
        for body, code, field in (
            ({}, "missing_field", "subject"),
            ({"subject": "x" * 201}, "invalid_field", "subject"),
            ({"subject": "Hi", "priority": "SOON"}, "invalid_field", "priority"),
            ({"subject": "Hi", "loanId": "1"}, "unknown_field", "loanId"),
            ({"subject": "Hi", "contact": {"phone": 712}}, "invalid_field", "contact.phone"),
            ("not json", "invalid_body", None),
            ([], "invalid_body", None),
        ):
            response = self.post(body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.headers["Content-Type"], "application/problem+json")
            self.assertEqual((response.json()["code"], response.json()["field"]), (code, field), body)

    def test_needs_a_valid_key_of_the_integration_group(self):
        self.assertEqual(self.post({"subject": "Hi"}, key="wrong").status_code, 401)
        other = self.env["res.users"].create({
            "name": "Someone", "login": "someone",
            "group_ids": [Command.set([self.env.ref("base.group_portal").id])]})
        other_key = self.env["res.users.apikeys"].with_user(other).sudo()._generate(SCOPE, "x", None)
        response = self.post({"subject": "Hi"}, key=other_key)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "not_permitted")
