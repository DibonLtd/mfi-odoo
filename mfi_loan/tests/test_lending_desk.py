"""Products and applications over the lending service (contract draft.9), against the stub."""

import base64
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.mfi_lending_api.services import LendingClient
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
        self.assertNotIn("Idempotency-Key", call["headers"])  # a quote changes nothing
        self.assertIn(b'"amount":"10000.00"', call["body"])  # money is a string, two decimals
        self.stub(quote="amount_out_of_range")
        refused = self.desk("quote", product_id=PRODUCT, **self.loan(amount=999999))
        self.assertEqual(refused["error"]["code"], "amount_out_of_range")
        self.assertIn("Limit", refused["error"]["message"])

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
