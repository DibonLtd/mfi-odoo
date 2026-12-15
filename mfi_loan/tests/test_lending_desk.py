"""Products and applications over the lending service (contract draft.9), against the stub."""

import base64
import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from odoo.addons.mfi_lending_api.services import LendingClient
from odoo.addons.mfi_lending_api.services.config import PREFIX
from odoo.addons.mfi_lending_api.services.errors import LendingRefusal

from .test_lending import PDF, LendingSetup

VERSION = "9a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c41"
PRODUCT = "7d2f1c3a-1b2c-4d5e-8f9a-0b1c2d3e4f50"
APP = "2e4f6a8b-0c1d-4e2f-9a3b-4c5d6e7f8a90"
GUARANTOR = "4d5e6f7a-8b9c-4d0e-9f1a-2b3c4d5e6f7a"
ITEM = "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c"
FILE = base64.b64encode(bytes(PDF)).decode()


@tagged("post_install", "-at_install")
class TestLendingProducts(LendingSetup):

    def desk(self, user, command, **params):
        return self.env["mfi.lending.desk"].with_user(user).products(command, params)

    def test_products_and_versions_are_read_live(self):
        self.stub()
        page = self.desk(self.cm1, "list")
        self.assertTrue(page["ok"])
        self.assertTrue(page["page"]["items"])
        product = self.desk(self.cm1, "product", product_id=PRODUCT)
        self.assertTrue(product["product"]["versions"])
        version = self.desk(self.cm1, "version", version_id=VERSION)
        self.assertIn("actions", version["version"])

    def test_draft_validate_preview_submit(self):
        transport = self.stub()
        draft = self.desk(self.cm1, "new_version", product_id=PRODUCT, copy_of=VERSION)
        self.assertEqual(draft["version"]["state"], "DRAFT")
        updated = self.desk(self.cm1, "update_terms", version_id=VERSION,
                            terms={"interestRate": {"percent": "0.9", "per": "DAY"}})
        self.assertTrue(updated["ok"])
        patch_call = [c for c in transport.calls if c["method"] == "PATCH"][-1]
        self.assertEqual(patch_call["headers"]["Content-Type"], "application/merge-patch+json")
        self.assertTrue(patch_call["headers"]["If-Match"])  # read fresh first
        findings = self.desk(self.cm1, "validate", version_id=VERSION)
        self.assertIn("findings", findings["validation"])
        preview = self.desk(self.cm1, "preview", version_id=VERSION)
        self.assertTrue(preview["preview"]["samples"])
        self.assertIn("kid", preview["preview"])
        submitted = self.desk(self.cm1, "submit", version_id=VERSION)
        self.assertEqual(submitted["version"]["state"], "SUBMITTED")
        log = self.env["mfi.lending.command"].sudo().search([("operation", "=", "submitProductVersion")])
        self.assertTrue(log.idempotency_key)

    def test_refusals_carry_their_details(self):
        self.stub(previewProductVersion="version_has_errors")
        result = self.desk(self.cm1, "preview", version_id=VERSION)
        self.assertEqual(result["error"]["code"], "version_has_errors")
        self.assertTrue(result["error"]["findings"])
        self.stub(submitProductVersion="preview_required")
        self.assertEqual(self.desk(self.cm1, "submit", version_id=VERSION)["error"]["code"], "preview_required")

    def test_cbk_letter_then_effective_date(self):
        self.stub()
        letter = self.desk(self.ceo, "upload_cbk_letter", version_id=VERSION, data=FILE,
                           content_type="application/pdf")
        self.assertTrue(letter["documentId"])
        recorded = self.desk(self.ceo, "record_cbk_approval", version_id=VERSION, reference="CBK/DFS/2026/41",
                             dated="2026-12-01", document_id=letter["documentId"], effective_from="2027-01-01")
        self.assertTrue(recorded["ok"])
        scheduled = self.desk(self.ceo, "schedule", version_id=VERSION, effective_from="2027-01-01")
        self.assertTrue(scheduled["ok"])
        self.stub(scheduleProductVersion="cbk_letter_required")
        refused = self.desk(self.ceo, "schedule", version_id=VERSION, effective_from="2027-01-01")
        self.assertEqual(refused["error"]["code"], "cbk_letter_required")

    def test_who_may_do_what(self):
        self.stub()
        self.assertTrue(self.desk(self.auditor, "list")["ok"])  # product.read
        self.assertFalse(self.desk(self.officer, "new_version", product_name="Kilimo")["ok"])  # product.draft
        self.assertFalse(self.desk(self.cm1, "schedule", version_id=VERSION, effective_from="2027-01-01")["ok"])

    def test_not_built_yet(self):
        """The lending service doesn't serve products yet: 404 on its own list."""
        def not_served(*args, **kwargs):
            raise LendingRefusal(404, {"code": "not_found"})
        with patch.object(LendingClient, "list_products", not_served):
            result = self.desk(self.cm1, "list")
        self.assertTrue(result["notBuilt"])
        self.assertIn("not available in the lending service yet", result["error"]["message"])


@tagged("post_install", "-at_install")
class TestLendingApplications(LendingSetup):

    def desk(self, command, user=None, **params):
        return self.env["mfi.lending.desk"].with_user(user or self.officer).applications(command, params)

    def loan(self, **extra):
        return dict({"amount": 10000, "term_length": 30, "term_unit": "DAY", "frequency": "DAILY"}, **extra)

    def test_live_quote(self):
        transport = self.stub()
        result = self.desk("quote", product_id=PRODUCT, **self.loan())
        self.assertTrue(result["quote"]["instalments"])
        self.assertTrue(result["quote"]["apr"])
        call = transport.calls[-1]
        self.assertTrue(call["headers"]["Idempotency-Key"])  # changes nothing, but the live service asks a key on every POST
        self.assertIn(b'"amount":"10000.00"', call["body"])  # money is a string, two decimals
        self.stub(quote="amount_out_of_range")
        refused = self.desk("quote", product_id=PRODUCT, **self.loan(amount=999999))
        self.assertEqual(refused["error"]["code"], "amount_out_of_range")
        self.assertIn("Limit", refused["error"]["message"])

    def test_loan_terms_and_quote_come_from_the_loan_type(self):
        """A loan type active in the lending service offers its version's terms; the loan's figures
        are the service's quote (its rate and fees), not Odoo's own pricing."""
        self.stub()
        loan_type = self.env["mfi.product"].create({
            "name": "Biashara", "mfi_lending_product_id": PRODUCT, "mfi_lending_version_state": "ACTIVE",
            "mfi_lending_version_id": "a9c4e2f1-3b7d-4e8a-9c6f-1d2e3f4a5b6c"})
        loan_type.with_user(self.officer)._sync_terms()
        self.assertTrue(loan_type.mfi_term_ids)
        term = loan_type.mfi_term_ids[0]
        with Form(self.env["mfi.loan"].with_user(self.officer)) as form:
            form.partner_id = self.amani
            form.product_id = loan_type
            form.mfi_term_id = term
            form.principal = 10000
            self.assertTrue(form.mfi_quote_total)
            self.assertTrue(form.mfi_quote_apr)
        self.assertEqual(form.record._mfi_loan_terms()["term_length"], term.length)

    def test_create_needs_a_client_in_the_lending_service(self):
        self.stub()
        result = self.desk("create", partnerId=self.amani.id, product_id=PRODUCT, purpose="Stock", **self.loan())
        self.assertFalse(result["ok"])  # not in the lending service yet
        self.amani.mfi_lending_push()
        created = self.desk("create", partnerId=self.amani.id, product_id=PRODUCT, purpose="Stock", **self.loan())
        self.assertEqual(created["application"]["state"], "DRAFT")
        self.stub(createApplication="application_already_open")
        again = self.desk("create", partnerId=self.amani.id, product_id=PRODUCT, purpose="Stock", **self.loan())
        self.assertTrue(again["error"]["existingApplicationId"])

    def test_guarantor_with_consent_code(self):
        self.stub()
        added = self.desk("add_guarantor", application_id=APP, values={
            "firstName": "Baraka", "lastName": "Mwangi", "idType": "national_id", "idNumber": "23456789",
            "dateOfBirth": "1985-03-02", "phone": "+254711222333", "relationship": "Brother",
            "consentToChecks": True})
        self.assertTrue(added["guarantor"]["id"])
        self.assertTrue(self.desk("send_consent_code", application_id=APP, guarantor_id=GUARANTOR)["ok"])
        confirmed = self.desk("confirm_consent", application_id=APP, guarantor_id=GUARANTOR, code="123456")
        self.assertTrue(confirmed["ok"])
        self.stub(addGuarantor="guarantor_not_eligible")
        refused = self.desk("add_guarantor", application_id=APP, values={"firstName": "X"})
        self.assertEqual(refused["error"]["code"], "guarantor_not_eligible")
        self.assertTrue(refused["error"]["reason"])

    def test_add_guarantor_popup_verifies_then_asks_consent(self):
        self.stub()
        loan_type = self.env["mfi.product"].create({"name": "Biashara G", "mfi_lending_product_id": PRODUCT,
                                                    "mfi_lending_version_state": "ACTIVE"})
        loan = self.env["mfi.loan"].create({"partner_id": self.amani.id, "product_id": loan_type.id,
                                            "principal": 10000})
        loan.sudo().mfi_lending_application_id = APP
        wizard = self.env["mfi.lending.guarantor.add"].create({
            "loan_id": loan.id, "first_name": "Baraka", "last_name": "Mwangi", "id_number": "34567891",
            "date_of_birth": "1985-03-02", "phone": "0711 222 333", "relationship": "Brother"})
        with self.assertRaises(UserError):
            wizard.action_verify()  # agreeing to the checks comes first
        wizard.consent_to_checks = True
        action = wizard.action_verify()
        guarantor = loan.guarantor_line_ids
        self.assertEqual(len(guarantor), 1)
        self.assertTrue(guarantor.lending_guarantor_id)
        if guarantor.status == "verified":
            self.assertEqual(action["res_model"], "mfi.lending.consent")  # the code box opens
            self.assertEqual(guarantor.consent_state, "CODE_SENT")
        else:
            self.assertTrue(wizard.result)

    def test_an_application_already_open_is_linked_not_refused(self):
        self.stub(createApplication="application_already_open")
        loan_type = self.env["mfi.product"].create({"name": "Biashara O", "mfi_lending_product_id": PRODUCT,
                                                    "mfi_lending_version_state": "ACTIVE"})
        term = self.env["mfi.product.term"].create({"product_id": loan_type.id, "length": 30, "unit": "DAY",
                                                   "frequency": "DAILY"})
        self.amani.sudo().mfi_lending_client_id = self.amani.mfi_lending_client_id or "c-amani"
        loan = self.env["mfi.loan"].create({"partner_id": self.amani.id, "product_id": loan_type.id,
                                            "principal": 10000, "mfi_purpose": "Stock", "mfi_term_id": term.id})
        loan.action_mfi_lending_create()
        self.assertTrue(loan.mfi_lending_application_id)  # the open one, linked
        other = loan.copy({"mfi_purpose": "Stock"})
        with self.assertRaises(UserError):
            other.action_mfi_lending_create()  # held by the first loan: continue that one

    def test_collateral_documents_submit_withdraw(self):
        self.stub()
        item = self.desk("add_collateral", application_id=APP, values={
            "type": "CHATTELS", "description": "Fridge", "quantity": 1, "estimatedValue": 30000})
        self.assertTrue(item["item"]["id"])
        doc = self.desk("upload_document", application_id=APP, document_type="COLLATERAL_PHOTO", data=FILE,
                        content_type="application/pdf", collateral_item_id=ITEM)
        self.assertTrue(doc["document"]["documentId"])
        self.stub(submitApplication="application_incomplete")
        refused = self.desk("submit", application_id=APP)
        self.assertTrue(refused["error"]["missingItems"])
        self.stub()
        self.assertEqual(self.desk("submit", application_id=APP)["application"]["state"], "IN_APPROVAL")
        self.assertFalse(self.desk("withdraw", application_id=APP, reason="")["ok"])  # a reason is needed
        self.assertTrue(self.desk("withdraw", application_id=APP, reason="Client changed their mind")["ok"])

    def test_offer_and_signed_copy(self):
        self.stub()
        offer = self.desk("offer", application_id=APP)
        self.assertTrue(offer["offer"]["termsCode"])
        self.assertTrue(offer["offer"]["documents"])
        values = {"kind": "LOAN_AGREEMENT", "termsCode": offer["offer"]["termsCode"], "signedOn": "2026-12-05",
                  "signers": [{"role": "BORROWER", "name": "Amani Otieno"}]}
        unattested = self.desk("record_signed_document", application_id=APP, values=values, data=FILE,
                               content_type="application/pdf")
        self.assertFalse(unattested["ok"])  # the officer must attest the signatures
        recorded = self.desk("record_signed_document", application_id=APP, values=dict(values, officerAttests=True),
                             data=FILE, content_type="application/pdf")
        self.assertTrue(recorded["document"]["documentId"])
        self.stub(recordSignedDocument="terms_code_mismatch")
        mismatch = self.desk("record_signed_document", application_id=APP, values=dict(values, officerAttests=True),
                             data=FILE, content_type="application/pdf")
        self.assertEqual(mismatch["error"]["code"], "terms_code_mismatch")

    def test_who_may_do_what(self):
        self.stub()
        self.assertTrue(self.desk("list", user=self.auditor)["ok"])  # application.read
        self.assertFalse(self.desk("submit", user=self.auditor, application_id=APP)["ok"])  # application.submit
        self.assertFalse(self.desk("add_guarantor", user=self.finance, application_id=APP, values={})["ok"])


@tagged("post_install", "-at_install")
class TestLendingInOdooModels(LendingSetup):
    """Loan types and loan applications are Odoo's own records, linked to the lending service (D-030)."""

    def test_load_products_into_loan_types(self):
        self.stub()
        self.env["mfi.product"].with_user(self.cm1).action_mfi_lending_load()
        linked = self.env["mfi.product"].search([("mfi_lending_product_id", "=", PRODUCT)])
        self.assertTrue(linked)
        self.assertTrue(linked.mfi_lending_version)
        self.assertGreater(linked.max_amount, 0)
        self.env["mfi.product"].with_user(self.cm1).search([]).action_mfi_lending_load()  # as the header button: again
        self.assertEqual(self.env["mfi.product"].search_count([("mfi_lending_product_id", "=", PRODUCT)]), 1)

    def test_loan_type_starts_a_lending_product(self):
        transport = self.stub()
        loan_type = self.env["mfi.product"].create({"name": "Kilimo", "daily_rate": 0.009})
        action = loan_type.with_user(self.cm1).action_mfi_lending_create()
        self.assertEqual(action["tag"], "mfi_loan.lending_product")
        self.assertTrue(loan_type.mfi_lending_product_id)
        body = [c for c in transport.calls if c["url"].endswith("/v1/product-versions")][0]["body"]
        self.assertIn(b'"productName":"Kilimo"', body)
        self.assertIn(b'"per":"DAY"', body)

    def _linked_loan(self):
        self.env["mfi.product"].with_user(self.cm1).action_mfi_lending_load()
        loan_type = self.env["mfi.product"].search([("mfi_lending_product_id", "=", PRODUCT)])
        self.amani.mfi_lending_push()
        return self.env["mfi.loan"].with_user(self.officer).create({
            "partner_id": self.amani.id, "product_id": loan_type.id, "principal": 10000, "term": "one_month",
            "mfi_term_id": loan_type.mfi_term_ids[:1].id, "mfi_purpose": "Stock",
            "guarantor_line_ids": [(0, 0, {"first_name": "Baraka", "last_name": "Mwangi", "id_number": "23456789",
                                           "date_of_birth": "1985-03-02", "phone": "+254711222333",
                                           "relationship": "Brother", "consent_to_checks": True})],
            "chattel_ids": [(0, 0, {"kind": "CHATTELS", "description": "Fridge", "quantity": 1, "value": 30000})],
            "document_ids": [(0, 0, {"kind": "mpesa_statement", "file": PDF, "file_name": "statement.pdf"})],
        })

    def test_decision_posted_as_the_approver(self):
        """Approved by someone else: the chatter names them, not whoever pressed Refresh."""
        self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_create()
        loan.sudo().with_context(mfi_lending_sync=True).mfi_lending_state = "IN_APPROVAL"
        approver = self.env["res.users"].create({"name": "Rehema Approver", "login": "rehema-approver",
                                                 "oauth_uid": "kc-rehema"})
        loan.with_user(self.officer)._mfi_note_application({
            "state": "APPROVED",
            "decision": {"outcome": "APPROVED", "comment": None, "approvers": [
                {"subject": "kc-rehema", "name": "Rehema A."},
                {"subject": "kc-unknown", "name": "Outside Approver"}]}})
        self.assertEqual(loan.mfi_lending_state, "APPROVED")
        notes = loan.message_ids.filtered(lambda m: "by " in (m.body or "") and "Approved" in (m.body or ""))
        self.assertEqual(notes.author_id & approver.partner_id, approver.partner_id)
        self.assertTrue(any("Outside Approver" in m.body for m in notes))
        self.assertNotIn(self.officer.partner_id, notes.author_id)

    def test_only_documents_the_service_takes_are_sent(self):
        """The service refuses a type that is not on the loan type's checklist (invalid Document type):
        an Odoo-only document stays in Odoo."""
        self.stub()
        loan = self._linked_loan()
        loan.document_ids = [(0, 0, {"kind": "signed_form", "file": PDF, "file_name": "form.pdf"}),
                             (0, 0, {"kind": "national_id", "file": PDF, "file_name": "id.pdf"})]
        loan.action_mfi_lending_create()
        self.assertIn("MPESA_STATEMENT", loan.mfi_lending_documents.split(","))
        loan.action_mfi_lending_send_documents()
        sent = loan.document_ids.filtered("lending_document_id")
        self.assertEqual(sent.mapped("kind"), ["mpesa_statement"])  # ID_DOCUMENT isn't on this checklist
        from ..models.mfi_loan_lending import _document_type  # noqa: PLC0415
        self.assertEqual([_document_type(k) for k in ("national_id", "passport_photo", "kra_certificate")],
                         ["ID_DOCUMENT", "CLIENT_PHOTO", "KRA_PIN_CERTIFICATE"])

    def test_loan_application_through_the_lending_service(self):
        self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_quote()
        self.assertTrue(loan.mfi_quote_apr)
        self.assertGreater(loan.mfi_quote_total, 0)
        loan.action_mfi_lending_create()
        self.assertTrue(loan.mfi_lending_application_id)
        self.assertEqual(loan.mfi_lending_state, "DRAFT")
        self.assertTrue(loan.guarantor_line_ids.lending_guarantor_id)  # pushed on create
        self.assertTrue(loan.chattel_ids.lending_item_id)
        # A guarantor added later goes at once; consent by code
        loan.write({"guarantor_line_ids": [(0, 0, {"first_name": "Zawadi", "last_name": "Kamau", "id_number": "34567891",
                                                   "date_of_birth": "1990-01-01", "phone": "+254722333444"})]})
        self.assertTrue(all(loan.guarantor_line_ids.mapped("lending_guarantor_id")))
        wizard_action = loan.guarantor_line_ids[0].action_send_consent_code()
        consent = self.env["mfi.lending.consent"].with_user(self.officer).with_context(wizard_action["context"]).create(
            {"code": "123456"})
        consent.action_confirm()
        # Documents go to the lending service; submit
        loan.action_mfi_lending_send_documents()
        self.assertTrue(loan.document_ids.filtered("file")[:1].lending_document_id)
        loan.action_mfi_lending_submit()
        self.assertEqual(loan.mfi_lending_state, "IN_APPROVAL")
        self.assertTrue(loan.message_ids.filtered(lambda m: "Submitted for approval" in (m.body or "")))

    def test_agreement_printed_from_the_offer(self):
        """After approval the agreement is printed from the offer: its terms code and reference on it,
        the approved schedule, no ID numbers."""
        self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_create()
        action = loan.with_user(self.officer).action_mfi_offer_agreement()
        self.assertEqual(action["report_name"], "mfi_loan.report_mfi_offer_agreement")
        offer = json.loads(loan.mfi_offer_json)
        html = self.env["ir.actions.report"]._render_qweb_html(
            "mfi_loan.report_mfi_offer_agreement", loan.ids)[0].decode()
        self.assertIn(offer["termsCode"], html)
        self.assertIn(offer["reference"], html)
        self.assertIn("Repayment schedule", html)  # the loan agreement
        kinds = [d["kind"] for d in offer["documents"]]
        if "KID_ACKNOWLEDGEMENT" in kinds:
            self.assertIn("Key information document", html)
            self.assertTrue(offer.get("kid"))  # read from the product version
        if "CHATTELS_MORTGAGE" in kinds:
            self.assertIn("Chattels mortgage", html)
        self.assertEqual(html.count("<h2>Guarantee</h2>"), kinds.count("GUARANTEE"))
        self.assertNotIn(self.amani.mfi_id_number or "no-id", html)

    def test_offer_signed_copy_and_withdraw(self):
        self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_create()
        wizard = self.env["mfi.lending.signed.copy"].with_user(self.officer).with_context(default_loan_id=loan.id).create(
            {"kind": "LOAN_AGREEMENT", "scan": PDF, "scan_name": "agreement.pdf", "officer_attests": True})
        self.assertTrue(wizard.terms_code)  # from the offer
        self.assertEqual(wizard.borrower_name, self.amani.name)
        wizard.action_record()
        self.assertTrue(loan.message_ids.filtered(lambda m: "Signed copy recorded" in (m.body or "")))
        withdraw = self.env["mfi.lending.withdraw"].with_user(self.officer).create(
            {"loan_id": loan.id, "reason": "Client changed their mind"})
        withdraw.action_withdraw()
        self.assertEqual(loan.mfi_lending_state, "WITHDRAWN")

    def test_guarantor_correction_reaches_the_lending_service(self):
        transport = self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_create()
        guarantor = loan.guarantor_line_ids
        guarantor.phone = "+254799000111"
        patches = [c for c in transport.calls if c["method"] == "PATCH" and "/guarantors/" in c["url"]]
        self.assertTrue(patches)
        self.assertIn(b"+254799000111", patches[-1]["body"])

    def test_refresh_job_only_with_a_service_account(self):
        transport = self.stub()
        loan = self._linked_loan()
        loan.action_mfi_lending_create()
        params = self.env["ir.config_parameter"].sudo()
        params.set_str("mfi_lending_api.auth_mode", "token_exchange")
        before = len(transport.calls)
        self.env["mfi.loan"]._cron_mfi_lending_refresh()
        self.assertEqual(len(transport.calls), before)  # no person to act as: nothing sent
        params.set_str("mfi_lending_api.auth_mode", "static")
        self.env["mfi.loan"]._cron_mfi_lending_refresh()
        self.assertGreater(len(transport.calls), before)


@tagged("post_install", "-at_install")
class TestOfferedLoanTypes(TransactionCase):

    def test_only_active_versions_are_offered(self):
        Product = self.env["mfi.product"]
        live = Product.create({"name": "Live", "mfi_lending_version_state": "ACTIVE"})
        draft = Product.create({"name": "Drafting", "mfi_lending_version_state": "DRAFT"})
        params = self.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "enabled", False)
        self.assertTrue(draft.mfi_offered)  # lending service off: every active loan type
        params.set_bool(PREFIX + "enabled", True)
        offered = Product.search([("mfi_offered", "=", True)])
        self.assertIn(live, offered)
        self.assertNotIn(draft, offered)
        self.assertIn(draft, Product.search([("mfi_offered", "=", False)]))

    def test_status_shows_how_far_a_loan_type_got(self):
        Product = self.env["mfi.product"]
        cases = {
            ("p1", "ACTIVE", "v2 DRAFT"): "ACTIVE",
            ("p2", False, "v1 SUBMITTED"): "SUBMITTED",
            ("p3", False, "v1 APPROVED"): "APPROVED",
            ("p4", False, "v1 DRAFT"): "DRAFT",
            (False, False, False): "none",
        }
        for (product, state, in_progress), expected in cases.items():
            loan_type = Product.create({"name": f"T {expected} {product}", "mfi_lending_product_id": product,
                                        "mfi_lending_version_state": state, "mfi_lending_in_progress": in_progress})
            self.assertEqual(loan_type.mfi_lending_status, expected, (product, state, in_progress))


@tagged("post_install", "-at_install")
class TestMenuGuide(TransactionCase):

    def test_every_menu_is_listed_with_who_sees_it(self):
        rows = {r["path"]: r for r in self.env["mfi.dashboard"]._mfi_menu_guide()}
        disburse = rows["My tasks › Loans to disburse"]
        self.assertTrue(disburse["help"])
        self.assertIn(self.env.ref("mfi_loan.group_mfi_finance").name, disburse["roles"])
        self.assertEqual(rows["Loans › All loans"]["roles"], ["All staff"])
        self.assertIn("Recovery › Collections › Late loans", rows)
        self.assertTrue(all(r["help"] for r in rows.values()), [p for p, r in rows.items() if not r["help"]])

    def test_opening_a_product_refreshes_its_state(self):
        loan_type = self.env["mfi.product"].create({
            "name": "Trade", "mfi_lending_product_id": "p-trade", "mfi_lending_in_progress": "v1 SUBMITTED"})
        self.assertEqual(loan_type.mfi_lending_status, "SUBMITTED")
        product = {"id": "p-trade", "name": "Trade",
                   "currentVersion": {"id": "v-1", "version": 1, "state": "ACTIVE"},
                   "versions": [{"id": "v-1", "version": 1, "state": "ACTIVE"}]}
        from odoo.addons.mfi_loan.services.lending_products import Products
        with patch.object(Products, "product", lambda self, product_id: {"ok": True, "product": product}):
            self.env["mfi.lending.desk"].products("product", {"product_id": "p-trade"})
        self.assertEqual(loan_type.mfi_lending_status, "ACTIVE")
        self.assertFalse(loan_type.mfi_lending_in_progress)


@tagged("post_install", "-at_install")
class TestOneGuarantee(TransactionCase):

    def test_a_person_guarantees_one_borrower_at_a_time(self):
        from odoo.exceptions import ValidationError
        Partner = self.env["res.partner"]
        product = self.env.ref("mfi_loan.product_chattels")
        first = Partner.create({"name": "First Borrower"})
        second = Partner.create({"name": "Second Borrower"})
        loan = self.env["mfi.loan"].create({"partner_id": first.id, "product_id": product.id, "principal": 5000,
                                            "guarantor_name": "Zawadi", "guarantor_id_number": "2345 6789"})
        with self.assertRaises(ValidationError):
            self.env["mfi.loan"].create({"partner_id": second.id, "product_id": product.id, "principal": 5000,
                                         "guarantor_name": "Zawadi", "guarantor_id_number": "23456789"})
        with self.assertRaises(ValidationError):
            self.env["mfi.loan.guarantor"].create({
                "loan_id": self.env["mfi.loan"].create({"partner_id": second.id, "product_id": product.id,
                                                        "principal": 5000}).id,
                "first_name": "Zawadi", "last_name": "M", "id_number": "23456789",
                "date_of_birth": "1990-01-01", "phone": "0712345678"})
        # The same borrower's next loan may keep the guarantor; a closed loan frees them.
        self.env["mfi.loan"].create({"partner_id": first.id, "product_id": product.id, "principal": 5000,
                                     "guarantor_name": "Zawadi", "guarantor_id_number": "23456789"})
        loan.sudo().write({"state": "rejected"})


@tagged("post_install", "-at_install")
class TestPostedFromTheQuote(TransactionCase):
    """LA-94: a loan type in the lending service posts the quote's figures at disbursement."""

    def test_disbursement_posts_the_quote(self):
        import json
        loan_type = self.env["mfi.product"].create({"name": "Biashara Q", "mfi_lending_product_id": "p-q",
                                                    "mfi_lending_version_state": "ACTIVE"})
        borrower = self.env["res.partner"].create({"name": "Quoted Borrower"})
        quote = {
            "fetchedAt": "2026-12-15T08:00:00Z",
            "loan": {"repaymentFrequency": "WEEKLY"},
            "instalmentCount": 2,
            "instalments": [
                {"dueDate": "2026-12-22", "total": {"amount": "5150.00"}},
                {"dueDate": "2026-12-29", "total": {"amount": "5150.00"}},
            ],
            "charges": [
                {"name": "application", "label": "Application fee", "amount": {"amount": "500.00"},
                 "exciseDuty": {"amount": "100.00"}, "taken": "DEDUCTED_AT_DISBURSEMENT"},
                {"name": "insurance", "label": "Insurance", "amount": {"amount": "100.00"},
                 "exciseDuty": {"amount": "0.00"}, "taken": "IN_SCHEDULE"},
            ],
            "totals": {"interest": {"amount": "200.00"}, "totalRepayable": {"amount": "10300.00"}},
        }
        loan = self.env["mfi.loan"].create({"partner_id": borrower.id, "product_id": loan_type.id,
                                            "principal": 10000, "mfi_quote_json": json.dumps(quote)})
        self.assertEqual((loan.interest, loan.mfi_schedule_count, loan.mfi_schedule_every, loan.term_days),
                         (200.0, 2, 7, 14))
        self.assertEqual(loan.net_disbursement, 9400.0)  # 10,000 - (500 + 100 excise)
        loan.sudo().write({"state": "approved"})
        loan.sudo()._mfi_post_loan("bank", "REF123", fields.Date.from_string("2026-12-15"))
        accounting = loan.company_id._mfi_accounting()
        excise = loan.move_ids.line_ids.filtered(lambda l: l.account_id == accounting.excise)
        self.assertEqual(sum(excise.mapped("credit")), 100.0)
        invoice = loan.invoice_id
        self.assertEqual(invoice.amount_total, 10300.0)  # principal + interest + fee in the instalments
        self.assertEqual(sorted(invoice.line_ids.filtered("date_maturity").mapped("date_maturity"))[-1],
                         fields.Date.from_string("2026-12-29"))
        payout = loan.move_ids.filtered(lambda m: m.mfi_kind == "disbursement")
        self.assertTrue(payout)


@tagged("post_install", "-at_install")
class TestLoanTypesCron(TransactionCase):

    def test_cron_picks_up_the_newly_active_version(self):
        from odoo.addons.mfi_loan.services.lending_products import Products
        params = self.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "enabled", True)
        params.set_str(PREFIX + "auth_mode", "static")
        loan_type = self.env["mfi.product"].create({
            "name": "Versioned", "mfi_lending_product_id": "p-v", "mfi_lending_version": 1,
            "mfi_lending_version_state": "ACTIVE", "mfi_lending_in_progress": "v2 APPROVED"})
        self.assertEqual(loan_type.mfi_active_version, "v1")
        product = {"id": "p-v", "name": "Versioned",
                   "currentVersion": {"id": "v-2", "version": 2, "state": "ACTIVE"},
                   "versions": [{"id": "v-2", "version": 2, "state": "ACTIVE"},
                                {"id": "v-1", "version": 1, "state": "SUPERSEDED"}]}
        with patch.object(Products, "product", lambda self, product_id: {"ok": True, "product": product}), \
                patch.object(Products, "version", lambda self, version_id: {"ok": False}):
            self.env["mfi.product"]._cron_mfi_lending_refresh_products()
        self.assertEqual(loan_type.mfi_active_version, "v2")
        self.assertFalse(loan_type.mfi_lending_in_progress)
        params.set_str(PREFIX + "auth_mode", "token_exchange")  # no person: the job does nothing
        loan_type.mfi_lending_version = 9
        self.env["mfi.product"]._cron_mfi_lending_refresh_products()
        self.assertEqual(loan_type.mfi_lending_version, 9)
