"""Onboarding through the Kapu lending service, against the stub's own answers."""

import base64
import json
import unittest
from datetime import date
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import BinaryBytes

from odoo.addons.mfi_lending_api.services import LendingClient
from odoo.addons.mfi_lending_api.services.config import PREFIX
from odoo.addons.mfi_lending_api.services.errors import LendingUnavailable
from odoo.addons.mfi_lending_api.tests.common import STUB_URL, StubTransport

from ..services import identity_table
from ..services.lending import contact_patch, create_body, local_problems
from .common import MfiCase

PDF = BinaryBytes(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF")
PNG = BinaryBytes(base64.b64decode(  # a real 1x1 PNG
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="))
LENDING_ID = "0b7e5a52-6f0c-4d8e-9c1a-3f2b7d9e4a11"
STORED_ID = "5a6b7c8d-9e0f-4a1b-8c2d-3e4f5a6b7c8d"  # what the stub's upload answers, STORED in its list


class LendingSetup(MfiCase):
    """Roles, the connection to the stub, and a client ready to onboard. No tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The command log writes on its own cursor: keep it inside the test's
        # transaction (HttpCase has done so already).
        if not cls._registry_patched:
            cls.enterClassContext(cls.registry_test_mode())
        params = cls.env["ir.config_parameter"].sudo()
        params.set_bool(PREFIX + "enabled", True)
        params.set_str(PREFIX + "base_url", STUB_URL)
        params.set_str(PREFIX + "auth_mode", "static")
        params.set_str(PREFIX + "upload_hosts", "vault.example.invalid")
        cls.amani = cls._ready_client()

    @classmethod
    def _ready_client(cls, id_number="23456789", **extra):
        partner = cls.env["res.partner"].create({
            "is_mfi_client": True,
            "mfi_client_type": "individual",
            "mfi_first_name": "Amani",
            "mfi_middle_name": "Wanjiru",
            "mfi_last_name": "Otieno",
            "mfi_id_type": "national_id",
            "mfi_id_number": id_number,
            "mfi_date_of_birth": date(1990, 4, 12),
            "mfi_kra_pin": "a123456789z",
            "phone": "0712 345 678",
            "email": f"{id_number}@example.com",
            "mfi_consent_to_checks": True,
            "mfi_county": "Nairobi",
            "mfi_town": "Kasarani",
            "mfi_business_type": "Mama mboga",
            "mfi_business_location": "Githurai market",
            "mfi_next_of_kin_ids": [
                (0, 0, {"full_name": "Other Kin", "relationship": "Cousin", "phone": "0700000001"}),
                (0, 0, {"full_name": "Baraka Otieno", "relationship": "Brother", "phone": "0711000002",
                        "is_primary": True}),
            ],
            "mfi_document_ids": [
                (0, 0, {"kind": "national_id", "file": PDF, "file_name": "id.pdf"}),
                (0, 0, {"kind": "passport_photo", "file": PNG, "file_name": "photo.png"}),
                (0, 0, {"kind": "other", "file": PDF, "file_name": "tenancy.pdf"}),
            ],
            **extra,
        })
        return partner

    def stub(self, **examples):
        transport = StubTransport(examples)
        patcher = patch.object(LendingClient, "transport", staticmethod(transport))
        patcher.start()
        self.addCleanup(patcher.stop)
        return transport

    def raises(self, exception):
        """Without Odoo's savepoint, whose rollback would also undo the command log in tests."""
        return unittest.TestCase.assertRaises(self, exception)


@tagged("post_install", "-at_install")
class TestLendingOnboarding(LendingSetup):

    # ------------------------------------------------------------------
    # Mapping and local checks
    # ------------------------------------------------------------------

    def test_name_is_composed(self):
        self.assertEqual(self.amani.name, "Amani Wanjiru Otieno")
        self.assertEqual(self.amani.mfi_consent_by, self.env.user)
        self.assertTrue(self.amani.mfi_consent_at)

    def test_create_body(self):
        self.assertEqual(create_body(self.amani), {
            "type": "INDIVIDUAL", "firstName": "Amani", "middleName": "Wanjiru", "lastName": "Otieno",
            "idType": "NATIONAL_ID", "idNumber": "23456789", "dateOfBirth": "1990-04-12",
            "kraPin": "A123456789Z", "phone": "+254712345678", "consentToChecks": True,
        })

    def test_contact_patch(self):
        self.assertEqual(contact_patch(self.amani), {
            "email": "23456789@example.com",
            "address": {"county": "Nairobi", "town": "Kasarani"},
            "nextOfKin": {"name": "Baraka Otieno", "relationship": "Brother", "phone": "+254711000002"},
            "business": {"type": "Mama mboga", "location": {"town": "Githurai market"}},
        })

    def test_local_problems(self):
        self.assertEqual(local_problems(self.amani), [])
        self.assertTrue(local_problems(self.client))  # an old client: no consent, names or birth date
        business = self._new_client("Hardware Ltd", "PVT-1234", "0712000000", mfi_client_type="business",
                                    mfi_contact_name="Ali")
        self.assertIn("Business clients", " ".join(local_problems(business)))

    # ------------------------------------------------------------------
    # The push
    # ------------------------------------------------------------------

    def test_push(self):
        transport = self.stub()
        result = self.amani.with_user(self.officer).mfi_lending_push()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["steps"], ["created", "contact", "documents"])
        self.assertEqual(self.amani.mfi_lending_client_id, LENDING_ID)
        self.assertEqual(self.amani.mfi_lending_sync, "in_backend")
        self.assertEqual(self.amani.mfi_lending_pushed_by, self.officer)
        calls = [(c["method"], c["url"].removeprefix(STUB_URL)) for c in transport.calls]
        self.assertEqual(calls[:3], [("POST", "/v1/clients"), ("GET", f"/v1/clients/{LENDING_ID}"),
                                     ("PATCH", f"/v1/clients/{LENDING_ID}")])
        # The ID and the photo go; a kind the service does not take stays local.
        uploads = [c for c in transport.calls if c["url"].endswith("/documents")]
        self.assertEqual(sorted(json.loads(c["body"])["documentType"] for c in uploads),
                         ["CLIENT_PHOTO", "ID_DOCUMENT"])
        self.assertEqual(len([c for c in transport.calls if c["method"] == "PUT"]), 2)
        self.assertEqual(len([c for c in transport.calls if c["url"].endswith("/complete")]), 2)
        actions = self.env["mfi.audit.log"].search([("res_id", "=", self.amani.id),
                                                    ("res_model", "=", "res.partner")]).mapped("action")
        self.assertIn("client.pushed", actions)

    def test_push_again_continues_without_creating_twice(self):
        self.stub()
        self.amani.mfi_lending_push()
        transport = self.stub()
        result = self.amani.mfi_lending_push()
        self.assertTrue(result["ok"])
        self.assertNotIn(("POST", f"{STUB_URL}/v1/clients"), [(c["method"], c["url"]) for c in transport.calls])
        self.assertFalse([c for c in transport.calls if c["method"] == "PUT"])  # documents already sent

    def test_push_refused_locally_makes_no_call(self):
        transport = self.stub()
        result = self.client.mfi_lending_push()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["kind"], "local")
        self.assertIn("consent", result["error"]["message"])
        self.assertFalse(transport.calls)

    def test_push_refused_by_the_service(self):
        self.stub(createClient="invalid_field")
        result = self.amani.mfi_lending_push()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "invalid_field")
        self.assertEqual(result["error"]["field"], "phone")
        self.assertTrue(result["error"]["traceId"])
        self.assertEqual(self.amani.mfi_lending_sync, "push_failed")
        self.assertFalse(self.amani.mfi_lending_client_id)

    def test_push_when_the_service_is_down(self):
        def down(*args):
            raise LendingUnavailable("timeout")

        with patch.object(LendingClient, "transport", staticmethod(down)):
            result = self.amani.mfi_lending_push()
        self.assertEqual(result["error"]["kind"], "unavailable")
        command = self.env["mfi.lending.command"].search([("res_id", "=", self.amani.id)], limit=1)
        self.assertEqual(command.state, "unavailable")
        transport = self.stub()
        self.assertTrue(self.amani.mfi_lending_push()["ok"])
        self.assertEqual(transport.calls[0]["headers"]["Idempotency-Key"], command.idempotency_key)

    def test_already_in_the_service_is_linked(self):
        self.stub(createClient="client_already_exists")
        self.assertTrue(self.amani.mfi_lending_push()["ok"])
        self.assertEqual(self.amani.mfi_lending_client_id, LENDING_ID)
        twin = self._ready_client(id_number="34567890")
        result = twin.mfi_lending_push()
        self.assertFalse(result["ok"])
        self.assertIn(self.amani.mfi_client_no, result["error"]["message"])
        self.assertFalse(twin.mfi_lending_client_id)

    def test_bulk_push_reports_each_client(self):
        self.stub()
        business = self._new_client("Hardware Ltd", "PVT-1234", "0712000000", mfi_client_type="business",
                                    mfi_contact_name="Ali")
        results = [p.with_user(self.officer).mfi_lending_push() for p in self.amani | self.client | business]
        self.assertEqual([r["ok"] for r in results], [True, False, False])
        self.assertTrue(all(r["error"]["message"] for r in results[1:]))
        action = self.env["res.partner"].with_user(self.officer).with_context(
            active_ids=(self.amani | self.client).ids).action_mfi_lending_push_selected()
        self.assertEqual(action["tag"], "mfi_loan.lending_push")
        self.assertEqual(action["params"]["ids"], (self.amani | self.client).ids)

    def test_only_onboarding_roles_push(self):
        self.stub()
        for user in (self.finance, self.auditor, self.collections, self.ceo):
            with self.subTest(user=user.login):
                result = self.amani.with_user(user).mfi_lending_push()
                self.assertFalse(result["ok"])
                with self.assertRaises(AccessError):
                    self.amani.with_user(user).action_mfi_lending_push()
        self.assertFalse(self.amani.mfi_lending_client_id)

    def test_details_locked_after_the_push(self):
        self.stub()
        self.amani.mfi_lending_push()
        with self.assertRaisesRegex(UserError, "onboarding screen"):
            self.amani.write({"phone": "0799999999"})
        with self.assertRaisesRegex(UserError, "onboarding screen"):
            self.amani.write({"mfi_first_name": "Amina"})
        self.amani.write({"phone": self.amani.phone, "mfi_business_type": "Kiosk"})  # unchanged, or not locked
        self.amani.write({"mfi_blacklisted": True, "mfi_blacklist_reason": "Fraud"})

    def test_no_personal_data_in_the_command_log(self):
        self.stub()
        self.amani.mfi_lending_push()
        rows = self.env["mfi.lending.command"].search([("res_id", "=", self.amani.id)])
        self.assertTrue(rows)
        text = " ".join(str(v) for row in rows.read() for v in row.values())
        for value in ("Amani", "Otieno", "23456789", "712345678", "A123456789Z", "1990"):
            self.assertNotIn(value, text)

    # ------------------------------------------------------------------
    # The onboarding screen
    # ------------------------------------------------------------------

    def _pushed(self):
        self.stub()
        self.amani.mfi_lending_push()
        return self.amani.with_user(self.officer)

    def test_read_is_live_and_purges_stored_files(self):
        client = self._pushed()
        result = client.mfi_lending_read()
        self.assertTrue(result["ok"])
        self.assertEqual(result["client"]["idNumber"], "•••••670")  # masked by the service
        self.assertIn("send_phone_code", result["client"]["actions"])
        self.assertTrue(result["partner"]["canAct"])
        stored = self.amani.mfi_document_ids.filtered("lending_stored")
        self.assertTrue(stored)
        self.assertFalse(any(d.file for d in stored))
        self.assertTrue(self.amani.mfi_documents_complete)  # still counts for local loans
        other = self.amani.mfi_document_ids.filtered(lambda d: d.kind == "other")
        self.assertTrue(other.file)

    def test_read_shows_held_without_reasons(self):
        client = self._pushed()
        self.stub(getClient="held", getVerifications="held")
        result = client.mfi_lending_read()
        self.assertEqual(result["client"]["state"], "HELD")
        self.assertEqual(result["verifications"]["checks"], [])
        self.assertEqual(result["verifications"]["nextStep"], "NONE")

    def test_read_needs_a_microfinance_role(self):
        self._pushed()
        stranger = self.env["res.users"].create({"name": "Stranger", "login": "stranger",
                                                  "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        with self.assertRaises(AccessError):
            self.amani.with_user(stranger).mfi_lending_read()

    def test_phone(self):
        client = self._pushed()
        self.assertTrue(client.mfi_lending_command("send_phone_code")["sent"]["sentTo"])
        self.stub(confirmPhoneCode="code_incorrect")
        result = client.mfi_lending_command("confirm_phone", {"code": "000000"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["field"], "code")
        self.stub()
        self.assertTrue(client.mfi_lending_command("confirm_phone", {"code": "123456"})["confirmed"]["phoneConfirmed"])
        self.stub(sendPhoneCode="code_too_soon")
        self.assertEqual(client.mfi_lending_command("send_phone_code")["error"]["retryAfterSeconds"], 60)

    # The service lists steps before it has built them (lending-main answers 404
    # not_found under a client that exists): Odoo keeps going and says so.

    def test_push_when_uploads_are_not_built(self):
        self.stub(requestDocumentUpload="not_found")
        result = self.amani.mfi_lending_push()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["steps"], ["created", "contact"])
        self.assertIn("not available in the lending service yet", " ".join(result["skipped"]))
        self.assertEqual(self.amani.mfi_lending_sync, "in_backend")
        held = self.amani.mfi_document_ids.filtered(lambda d: d.kind in ("national_id", "passport_photo"))
        self.assertTrue(all(d.file for d in held))  # kept until the service stores them

    def test_read_when_documents_are_not_built(self):
        client = self._pushed()
        self.stub(listDocuments="not_found")
        result = client.mfi_lending_read()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["documents"], {"items": [], "unavailable": True})
        self.assertEqual(result["client"]["state"], "DRAFT")

    def test_step_not_built_is_not_a_missing_client(self):
        client = self._pushed()
        self.stub(sendPhoneCode="not_found")
        result = client.mfi_lending_command("send_phone_code")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["kind"], "local")
        self.assertIn("not available in the lending service yet", result["error"]["message"])
        self.stub(sendPhoneCode="not_found", getClient="not_found")
        result = client.mfi_lending_command("send_phone_code")
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertIn("no such record", result["error"]["message"])

    def test_update_contact_changes_the_local_copy(self):
        client = self._pushed()
        transport = self.stub()
        result = client.mfi_lending_command("update_contact", {"values": {"phone": "0722 111 222",
                                                                          "address": {"county": "Kiambu"}}})
        self.assertTrue(result["ok"], result)
        patch_call = [c for c in transport.calls if c["method"] == "PATCH"][0]
        body = json.loads(patch_call["body"])
        self.assertEqual(body["phone"], "+254722111222")
        self.assertEqual(body["address"], {"county": "Kiambu", "town": None, "street": None, "landmark": None})
        self.assertEqual(patch_call["headers"]["If-Match"], '"1"')
        self.assertEqual(self.amani.phone, "0722 111 222")
        self.assertEqual(self.amani.mfi_county, "Kiambu")

    def test_edited_details_go_to_the_service(self):
        client = self._pushed()
        transport = self.stub()
        client.write({"email": "amani.new@example.com", "mfi_county": "Kiambu", "mfi_business_type": "Kiosk"})
        body = json.loads([c for c in transport.calls if c["method"] == "PATCH"][0]["body"])
        self.assertEqual(body["email"], "amani.new@example.com")
        self.assertEqual(body["address"]["county"], "Kiambu")
        self.assertEqual(body["business"]["type"], "Kiosk")
        self.assertEqual(self.amani.mfi_county, "Kiambu")

    def test_details_refused_once_submitted(self):
        client = self._pushed()
        self.stub(getClient="held")
        with self.assertRaisesRegex(UserError, "submitted"):
            client.write({"mfi_county": "Kiambu"})
        self.assertNotEqual(self.amani.mfi_county, "Kiambu")

    def test_correction_of_identity_details(self):
        """Contract draft.3 (plan A1): a draft returned for correction is fixed with PATCH."""
        client = self._pushed()
        transport = self.stub()
        result = client.mfi_lending_command("update_contact", {"values": {
            "middleName": "Wanjiku", "dateOfBirth": "1990-04-21", "idNumber": "23456780", "kraPin": "a123456789b"}})
        self.assertTrue(result["ok"], result)
        self.assertNotIn("warning", result)
        body = json.loads([c for c in transport.calls if c["method"] == "PATCH"][0]["body"])
        self.assertEqual(body, {"middleName": "Wanjiku", "dateOfBirth": "1990-04-21",
                                "idNumber": "23456780", "kraPin": "A123456789B"})
        self.assertEqual(self.amani.mfi_middle_name, "Wanjiku")
        self.assertEqual(self.amani.name, "Amani Wanjiku Otieno")  # composed again
        self.assertEqual(str(self.amani.mfi_date_of_birth), "1990-04-21")
        self.assertEqual(self.amani.mfi_id_number, "23456780")

    def test_correction_checked_before_sending(self):
        client = self._pushed()
        transport = self.stub()
        future = client.mfi_lending_command("update_contact", {"values": {"dateOfBirth": "2999-01-01"}})
        self.assertEqual((future["error"]["code"], future["error"]["field"]), ("invalid_field", "dateOfBirth"))
        bad_pin = client.mfi_lending_command("update_contact", {"values": {"kraPin": "123"}})
        self.assertEqual(bad_pin["error"]["field"], "kraPin")
        self.assertFalse(transport.calls)  # nothing sent
        self.stub(updateClient="client_already_exists")
        duplicate = client.mfi_lending_command("update_contact", {"values": {"idNumber": "12345678"}})
        self.assertEqual(duplicate["error"]["code"], "client_already_exists")
        self.assertEqual(self.amani.mfi_id_number, "23456789")  # unchanged

    def test_accepted_correction_odoo_refuses_is_a_warning(self):
        """The service accepted it; Odoo's own rules refuse the local copy: warn, don't undo."""
        client = self._pushed()
        self.stub()
        result = client.mfi_lending_command("update_contact", {"values": {"idNumber": self.client.mfi_id_number}})
        self.assertTrue(result["ok"])
        self.assertIn("not updated", result["warning"])
        self.assertEqual(self.amani.mfi_id_number, "23456789")

    def test_update_contact_stale_version_rereads(self):
        client = self._pushed()
        self.stub(updateClient="stale_version")
        result = client.mfi_lending_command("update_contact", {"values": {"email": "new@example.com"}})
        self.assertEqual(result["error"]["code"], "stale_version")
        self.assertEqual(result["client"]["id"], LENDING_ID)
        self.assertNotEqual(self.amani.email, "new@example.com")

    def test_upload_from_the_screen_is_not_stored(self):
        client = self._pushed()
        documents = self.amani.mfi_document_ids
        transport = self.stub()
        result = client.mfi_lending_command("upload_file", {
            "documentType": "KRA_PIN_CERTIFICATE", "contentType": "application/pdf",
            "data": base64.b64encode(bytes(PDF)).decode()})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["document"]["state"], "RECEIVED")
        # Odoo keeps a reference only: no file.
        reference = self.amani.mfi_document_ids - documents
        self.assertEqual(reference.kind, "kra_certificate")
        self.assertEqual(reference.lending_document_id, result["document"]["documentId"])
        self.assertTrue(reference.lending_stored)
        self.assertFalse(reference.file)
        self.assertEqual([c["method"] for c in transport.calls], ["POST", "PUT", "POST"])
        refused = client.mfi_lending_command("upload_file", {
            "documentType": "KRA_PIN_CERTIFICATE", "contentType": "text/html", "data": "PGgxPg=="})
        self.assertEqual(refused["error"]["kind"], "local")

    def test_documents_kept_in_odoo_until_the_vault_exists(self):
        """Demo setting: no file goes to the upload address, the service is told each upload
        is complete, and the file stays in Odoo (never purged once the service says STORED)."""
        self.env["ir.config_parameter"].sudo().set_bool(PREFIX + "documents_local", True)
        client = self._pushed()
        transport = self.stub()
        result = client.mfi_lending_command("upload_file", {
            "documentType": "KRA_PIN_CERTIFICATE", "contentType": "application/pdf",
            "data": base64.b64encode(bytes(PDF)).decode()})
        self.assertTrue(result["ok"])
        self.assertEqual([c["method"] for c in transport.calls], ["POST", "POST"])  # request, complete: no PUT
        kept = self.amani.mfi_document_ids.filtered(lambda d: d.kind == "kra_certificate")
        self.assertEqual(bytes(kept.file), bytes(PDF))
        held = self.amani.mfi_document_ids.filtered(lambda d: d.kind == "national_id")
        self.assertTrue(held.file)
        client.mfi_lending_read()  # the stub lists STORED documents
        self.assertTrue(held.file)  # not purged: the file never left Odoo
        self.assertEqual(bytes(kept.file), bytes(PDF))

    def test_submit(self):
        client = self._pushed()
        self.stub(submitClient="documents_missing")
        result = client.mfi_lending_command("submit")
        self.assertEqual(result["error"]["missingDocuments"], ["CLIENT_PHOTO"])
        self.stub()
        result = client.mfi_lending_command("submit")
        self.assertEqual(result["client"]["state"], "VERIFYING")
        self.stub(getVerifications="correction")
        verifications = client.mfi_lending_command("verifications")["verifications"]
        self.assertEqual(verifications["nextStep"], "CORRECT_FIELD")

    # ------------------------------------------------------------------
    # ID verification from the staging test people table
    # ------------------------------------------------------------------

    def test_identity_table_outcomes(self):
        cases = {
            # (id type, number, first, middle, last, born): (outcome, field)
            ("national_id", "12345670", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("PASSED", None),
            ("national_id", "12345670", "Amani", False, "Otieno", date(1990, 1, 15)): ("PASSED", None),
            ("passport", "AK2234561", "Grace", "Akinyi", "Mutua", date(1985, 6, 30)): ("PASSED", None),
            ("national_id", "12345670", "Amani", "Wanjiru", "Otieno", date(1990, 1, 16)): ("CORRECTION_NEEDED", "dateOfBirth"),
            ("national_id", "12345674", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("CORRECTION_NEEDED", "names"),
            ("national_id", "12345675", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("CORRECTION_NEEDED", "dateOfBirth"),
            ("national_id", "12345676", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("CORRECTION_NEEDED", "idNumber"),
            ("national_id", "12345677", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("CORRECTION_NEEDED", "idNumber"),
            ("national_id", "12345678", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("RUNNING", None),
            ("national_id", "12345679", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("REGISTER_UNAVAILABLE", None),
            ("alien_id", "92345670", "Amani", "Wanjiru", "Otieno", date(1990, 1, 15)): ("CORRECTION_NEEDED", "idNumber"),
            ("national_id", "32345672", "Joseph", "Chebet", "Kiprotich", date(1978, 11, 2)): ("CORRECTION_NEEDED", "names"),
        }
        for (id_type, number, first, middle, last, born), expected in cases.items():
            partner = self.env["res.partner"].new({
                "mfi_id_type": id_type, "mfi_id_number": number, "mfi_first_name": first,
                "mfi_middle_name": middle, "mfi_last_name": last, "mfi_date_of_birth": born,
            })
            with self.subTest(number=number, first=first):
                self.assertEqual(identity_table.check(partner)[:2], expected)

    def test_identity_from_table_on_the_screen(self):
        client = self._pushed()
        self.env["ir.config_parameter"].sudo().set_str(PREFIX + "identity_source", "table")
        transport = self.stub()
        result = client.mfi_lending_read()  # Amani, born 12 Apr 1990, ID ends in 9: register down
        self.assertEqual(result["verifications"]["checks"][0]["outcome"], "REGISTER_UNAVAILABLE")
        self.amani.sudo().with_context(mfi_lending_sync=True).write({"mfi_id_number": "12345670"})
        verifications = client.mfi_lending_command("verifications")["verifications"]
        self.assertEqual((verifications["checks"][0]["outcome"], verifications["checks"][0]["field"]),
                         ("CORRECTION_NEEDED", "dateOfBirth"))
        self.assertEqual(verifications["nextStep"], "CORRECT_FIELD")
        refused = client.mfi_lending_command("submit")
        self.assertEqual(refused["error"]["kind"], "local")
        self.assertIn("date of birth", refused["error"]["message"])
        self.amani.sudo().with_context(mfi_lending_sync=True).write({"mfi_date_of_birth": date(1990, 1, 15)})
        self.assertEqual(client.mfi_lending_command("submit")["client"]["state"], "VERIFYING")
        self.assertFalse([c for c in transport.calls if "verifications" in c["url"]])

    # ------------------------------------------------------------------
    # Verified identities, keyed in by hand
    # ------------------------------------------------------------------

    def _list(self, **values):
        return self.env["mfi.verified.identity"].create(dict({
            "id_type": "national_id", "id_number": "23456789", "first_name": "Amani", "middle_name": "Wanjiru",
            "last_name": "Otieno", "date_of_birth": date(1990, 4, 12)}, **values))

    def test_listed_id_fills_in_the_client(self):
        self._list(id_number=" 3456 7891 ", first_name="Grace", middle_name="Akinyi", last_name="Mutua",
                   date_of_birth=date(1985, 6, 30))
        Partner = self.env["res.partner"].with_user(self.officer)
        new = Partner.new({"is_mfi_client": True, "mfi_client_type": "individual", "mfi_id_type": "national_id",
                           "mfi_id_number": "34567891"})
        new._onchange_mfi_verified_identity()
        self.assertEqual((new.mfi_first_name, new.mfi_middle_name, new.mfi_last_name, new.mfi_date_of_birth),
                         ("Grace", "Akinyi", "Mutua", date(1985, 6, 30)))
        other = Partner.new({"is_mfi_client": True, "mfi_id_type": "passport", "mfi_id_number": "34567891"})
        other._onchange_mfi_verified_identity()
        self.assertFalse(other.mfi_first_name)

    def test_listed_id_checked_before_submit(self):
        self._list(date_of_birth=date(1990, 4, 13))
        client = self._pushed()
        self.stub()
        checks = client.mfi_lending_read()["verifications"]["checks"]
        self.assertEqual((checks[0]["outcome"], checks[0]["field"]), ("CORRECTION_NEEDED", "dateOfBirth"))
        refused = client.mfi_lending_command("submit")
        self.assertIn("date of birth", refused["error"]["message"])
        self.env["mfi.verified.identity"].search([]).date_of_birth = date(1990, 4, 12)
        self.assertEqual(client.mfi_lending_read()["verifications"]["checks"][0]["outcome"], "PASSED")
        self.assertEqual(client.mfi_lending_command("submit")["client"]["state"], "VERIFYING")

    def test_screen_commands_need_an_onboarding_role(self):
        client = self._pushed()
        result = self.amani.with_user(self.auditor).mfi_lending_command("send_phone_code")
        self.assertFalse(result["ok"])
        with self.assertRaises(UserError):
            client.mfi_lending_command("delete_everything")

    def test_live_list_links_odoo_clients(self):
        self._pushed()
        result = self.env["res.partner"].with_user(self.officer).mfi_lending_list(state="DRAFT")
        items = result["page"]["items"]
        self.assertEqual(items[0]["odoo"]["id"], self.amani.id)
        self.assertIsNone(items[1]["odoo"])
