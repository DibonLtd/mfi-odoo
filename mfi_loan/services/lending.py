"""Onboarding a client through the Kapu lending service (slice 1).

The mapping from Odoo's client to the API, the checks made before anything is
sent, the push (create, contact details, documents: DECISIONS D-003, D-009),
and the commands the onboarding screen sends. Nothing here decides a client's
state: the service does, and the screen shows only the ``actions`` it returns
(D-008). Reads are never stored (D-007).

Every public function returns a result dict instead of raising, so a partly
done push keeps what it did (the client's id) and the screen can name the
field at fault: ``{"ok": True, ...}`` or ``{"ok": False, "error": {...}}``.
"""

import base64
import logging
import re

from odoo import fields
from odoo.tools.translate import LazyTranslate
from odoo.exceptions import UserError, ValidationError
from odoo.tools import BinaryBytes

from odoo.addons.mfi_lending_api.services import LendingClient, LendingError, LendingRefusal

from odoo.addons.mfi_lending_api.services.config import PREFIX

from ..models import rules
from ..models.crm_lead import lead_ref
from . import identity_table

_logger = logging.getLogger(__name__)
_lt = LazyTranslate(__name__)

# Odoo's client document kinds and the API's document types (D-014: the
# catalogue is not fixed yet; change it here only).
DOCUMENT_TYPES = {
    "national_id": "ID_DOCUMENT",
    "passport_photo": "CLIENT_PHOTO",
    "kra_certificate": "KRA_PIN_CERTIFICATE",
}
KIND_OF_TYPE = {api: kind for kind, api in DOCUMENT_TYPES.items()}
DOCUMENT_TYPE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,49}$")  # the service's catalogue names
ID_TYPES = {"national_id": "NATIONAL_ID", "alien_id": "ALIEN_ID", "passport": "PASSPORT"}
# What a draft's correction may change (contract draft.3, plan A1): API field -> Odoo field.
IDENTITY_FIELDS = {
    "firstName": "mfi_first_name",
    "middleName": "mfi_middle_name",
    "lastName": "mfi_last_name",
    "idType": "mfi_id_type",
    "idNumber": "mfi_id_number",
    "dateOfBirth": "mfi_date_of_birth",
    "kraPin": "mfi_kra_pin",
}
KRA_PIN_RE = re.compile(r"^[A-Z][0-9]{9}[A-Z]$")  # the contract's pattern
UPLOAD_CONTENT_TYPES = ("image/jpeg", "image/png", "application/pdf")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # proposed; the vault's own limit applies (vault §4)


# ----------------------------------------------------------------------
# Mapping
# ----------------------------------------------------------------------

def e164(phone):
    msisdn = rules.kenyan_msisdn(phone)
    return f"+{msisdn}" if msisdn else None


def create_body(partner):
    """CreateClient from the local record. Only what the API takes; ``leadRef``
    only for a client onboarded from a CRM opportunity."""
    body = {
        "type": "INDIVIDUAL",
        "firstName": (partner.mfi_first_name or "").strip(),
        "middleName": (partner.mfi_middle_name or "").strip() or None,
        "lastName": (partner.mfi_last_name or "").strip(),
        "idType": ID_TYPES[partner.mfi_id_type],
        "idNumber": (partner.mfi_id_number or "").strip(),
        "dateOfBirth": fields.Date.to_string(partner.mfi_date_of_birth),
        "kraPin": (partner.mfi_kra_pin or "").strip().upper() or None,
        "phone": e164(partner.phone),
        "consentToChecks": bool(partner.mfi_consent_to_checks),
    }
    lead = partner.sudo().mfi_lead_id
    if lead:
        body["leadRef"] = lead_ref(lead)
    return body


def contact_patch(partner):
    """The contact details the update (merge patch) carries; empty parts are left out."""
    patch = {}
    if partner.email:
        patch["email"] = partner.email.strip()
    address = {k: v for k, v in {
        "county": partner.mfi_county, "town": partner.mfi_town,
        "street": partner.mfi_street, "landmark": partner.mfi_landmark,
    }.items() if v}
    if address:
        patch["address"] = address
    kin = partner.mfi_next_of_kin_ids.filtered("is_primary")[:1] or partner.mfi_next_of_kin_ids[:1]
    if kin:
        patch["nextOfKin"] = {k: v for k, v in {
            "name": kin.full_name, "relationship": kin.relationship, "phone": e164(kin.phone) or kin.phone,
        }.items() if v}
    if partner.mfi_business_type or partner.mfi_business_location:
        business = {"type": partner.mfi_business_type} if partner.mfi_business_type else {}
        if partner.mfi_business_location:
            business["location"] = {"town": partner.mfi_business_location}
        patch["business"] = business
    return patch


def local_problems(partner):
    """What stops a push before anything is sent (TASKLIST LA-23)."""
    _ = partner.env._
    problems = []
    if not partner.is_mfi_client:
        problems.append(_("Not a microfinance client."))
    if partner.mfi_client_type == "business":
        problems.append(_("Business clients cannot be onboarded in the lending service yet."))
    if partner.mfi_blacklisted:
        problems.append(_("The client is blacklisted."))
    if not partner.mfi_consent_to_checks:
        problems.append(_("The client's consent to checks is not recorded."))
    if not (partner.mfi_first_name and partner.mfi_last_name):
        problems.append(_("First and last name are required."))
    if not partner.mfi_id_type:
        problems.append(_("The ID type is required."))
    if not partner.mfi_date_of_birth:
        problems.append(_("The date of birth is required."))
    if not e164(partner.phone):
        problems.append(_("The phone number is not a Kenyan mobile number."))
    return problems


def _document_payload(document):
    """(content, content type) of a local document, or (None, reason)."""
    if not document.file:
        return None, document.env._("No file.")
    content = bytes(document.file)
    mimetype = document.file.mimetype
    if mimetype not in UPLOAD_CONTENT_TYPES:
        return None, document.env._("%(file)s is not a JPEG, PNG or PDF.", file=document.file_name or document.kind)
    if len(content) > MAX_UPLOAD_BYTES:
        return None, document.env._("%(file)s is larger than 10 MB.", file=document.file_name or document.kind)
    return (content, mimetype), None


# ----------------------------------------------------------------------
# Results
# ----------------------------------------------------------------------

# The service lists a step in `actions` before it has built it: its call answers
# 404 not_found while the client itself exists (lending-main, slice 1 part 1).
STEP_NOT_BUILT = _lt("This step is not available in the lending service yet. Nothing was lost: it can be done once the service offers it.")


def _step_not_built(error):
    return error.code == "not_found" and error.status == 404


def failure(env, error):
    return {"ok": False, "error": error.as_dict(env)}


def local_failure(message):
    return {"ok": False, "error": {"kind": "local", "code": "local", "message": message,
                                   "field": None, "traceId": None, "status": None}}


class Onboarding:
    """One client's onboarding, as the signed-in person."""

    def __init__(self, partner):
        partner.ensure_one()
        self.partner = partner
        self.env = partner.env
        self.Command = self.env["mfi.lending.command"]
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = LendingClient.for_request(self.env)
        return self._client

    @property
    def client_id(self):
        return self.partner.sudo().mfi_lending_client_id

    def _run(self, operation, body, call, lending_ref=None):
        return self.Command._run(operation, self.partner, body, call, lending_ref=lending_ref or self.client_id)

    def _sudo_write(self, values):
        self.partner.sudo().with_context(mfi_lending_sync=True).write(values)

    # ------------------------------------------------------------------
    # The push (form button and bulk dialog)
    # ------------------------------------------------------------------

    def push(self):
        """Create the client in the lending service, send its contact details and
        the documents already held. Safe to run again: done steps are skipped."""
        partner = self.partner
        _ = self.env._
        if not rules.allowed(self.env, "lending.push"):
            return local_failure(_("You do not have permission to do this."))
        problems = local_problems(partner)
        if problems:
            rules.audit(self.env, "client.push_refused", partner, {"reasons": len(problems)})
            return local_failure(" ".join(problems))
        steps = []
        try:
            if not self.client_id:
                created = self._create()
                if not created["ok"]:
                    return created
                steps.append("created")
            current = self.client.get_client(self.client_id)
            if current.data.get("state") == "DRAFT":
                patch = contact_patch(partner)
                if patch:
                    self.client.update_client(self.client_id, patch, if_match=current.etag)
                    steps.append("contact")
                skipped = []
                if "request_document_upload" in (current.data.get("actions") or []):
                    uploaded, skipped = self._upload_held_documents()
                    if uploaded:
                        steps.append("documents")
            else:
                skipped = []
        except LendingError as error:
            # The client's id, if created, is kept: running the push again continues.
            self._sudo_write({"mfi_lending_sync": "in_backend" if self.client_id else "push_failed"})
            return dict(failure(self.env, error), steps=steps, clientId=self.client_id)
        self._sudo_write({"mfi_lending_sync": "in_backend"})
        return {"ok": True, "steps": steps, "clientId": self.client_id, "skipped": skipped}

    def _create(self):
        partner = self.partner
        body = create_body(partner)
        try:
            response = self._run("createClient", body,
                                 lambda key: self.client.create_client(body, idempotency_key=key))
            client_id = response.data["id"]
        except LendingRefusal as error:
            if error.code == "client_already_exists" and error.existing_client_id:
                return self._link_existing(error)
            self._sudo_write({"mfi_lending_sync": "push_failed"})
            rules.audit(self.env, "client.push_refused", partner, {"code": error.code, "trace": error.trace_id})
            return failure(self.env, error)
        except LendingError as error:
            self._sudo_write({"mfi_lending_sync": "push_failed"})
            return failure(self.env, error)
        self._sudo_write({
            "mfi_lending_client_id": client_id,
            "mfi_lending_sync": "in_backend",
            "mfi_lending_pushed_at": fields.Datetime.now(),
            "mfi_lending_pushed_by": self.env.uid,
        })
        rules.audit(self.env, "client.pushed", partner, {"lending_id": client_id})
        return {"ok": True}

    def _link_existing(self, error):
        """The service already has this person (same ID or lead): link to it, unless
        another Odoo client already holds that id."""
        other = self.env["res.partner"].sudo().search(
            [("mfi_lending_client_id", "=", error.existing_client_id), ("id", "!=", self.partner.id)], limit=1)
        if other:
            self._sudo_write({"mfi_lending_sync": "push_failed"})
            return local_failure(self.env._(
                "The lending service already has this client, linked to %(client)s in Odoo. "
                "Check for a duplicate client.", client=other.mfi_client_no or other.display_name))
        self._sudo_write({
            "mfi_lending_client_id": error.existing_client_id,
            "mfi_lending_sync": "in_backend",
            "mfi_lending_pushed_at": fields.Datetime.now(),
            "mfi_lending_pushed_by": self.env.uid,
        })
        rules.audit(self.env, "client.linked", self.partner,
                    {"lending_id": error.existing_client_id, "trace": error.trace_id})
        return {"ok": True}

    def _upload_held_documents(self):
        uploaded, skipped = 0, []
        documents = self.partner.sudo().mfi_document_ids.filtered(
            lambda d: d.kind in DOCUMENT_TYPES and not d.loan_id and d.file and not d.lending_document_id)
        for document in documents:
            payload, reason = _document_payload(document)
            if not payload:
                skipped.append(reason)
                continue
            content, content_type = payload
            try:
                self.upload(DOCUMENT_TYPES[document.kind], content, content_type, local_document=document)
            except LendingRefusal as error:
                if not _step_not_built(error):
                    raise
                # The service lists the action but has not built uploads yet: keep the files here.
                skipped.append(self.env._(STEP_NOT_BUILT))
                break
            uploaded += 1
        return uploaded, skipped

    # ------------------------------------------------------------------
    # Reads for the onboarding screen: live, never stored
    # ------------------------------------------------------------------

    def read(self):
        try:
            client = self.client.get_client(self.client_id)
        except LendingError as error:
            return failure(self.env, error)
        try:
            documents = self.client.list_documents(self.client_id).data
        except LendingRefusal as error:
            if not _step_not_built(error):
                return failure(self.env, error)
            documents = {"items": [], "unavailable": True}
        except LendingError as error:
            return failure(self.env, error)
        self._documents_seen(documents.get("items") or [])
        result = {"ok": True, "client": client.data, "documents": documents}
        state = client.data.get("state")
        if self.identity_from_table:
            # Checked here on every read, so a mismatch shows (and is corrected) before submit.
            if state not in ("LAPSED", "HELD"):
                result["verifications"] = identity_table.verifications(
                    self.partner, self.client_id, state, outcome=self.local_check()[:2])
        elif state not in ("DRAFT", "LAPSED"):
            result.update(self.verifications())
        elif state == "DRAFT" and self.listed_identity:
            # A listed person is checked against the list before submit.
            result["verifications"] = identity_table.verifications(
                self.partner, self.client_id, state, outcome=self.listed_identity._check(self.partner))
        return result

    @property
    def identity_from_table(self):
        """ID verification from the staging test people table, not the service (setting)."""
        source = self.env["ir.config_parameter"].sudo().get_str(PREFIX + "identity_source")
        return source == "table"

    @property
    def listed_identity(self):
        """The client's entry in the verified identities list, if any."""
        return self.env["mfi.verified.identity"]._find(self.partner.mfi_id_type, self.partner.mfi_id_number)

    def local_check(self):
        """(outcome, field, reason) from the list first, then the staging table if it is on;
        None when only the service checks."""
        entry = self.listed_identity
        if entry:
            outcome, field = entry._check(self.partner)
            return outcome, field, field
        if self.identity_from_table:
            return identity_table.check(self.partner)
        return None

    def table_refusal(self):
        """Why the list's or the table's check stops a submit, or None."""
        outcome, _field, reason = self.local_check() or (None, None, None)
        if outcome != "CORRECTION_NEEDED":
            return None
        _ = self.env._
        return {
            "idNumber": _("The ID number is not in the register."),
            "deceased": _("The register records this person as deceased."),
            "names": _("The names do not match the register."),
            "dateOfBirth": _("The date of birth does not match the register."),
        }[reason]

    def verifications(self):
        if self.identity_from_table:
            try:
                state = self.client.get_client(self.client_id).data.get("state")
            except LendingError as error:
                return failure(self.env, error)
            return {"ok": True, "verifications": identity_table.verifications(
                self.partner, self.client_id, state, outcome=self.local_check()[:2])}
        try:
            return {"ok": True, "verifications": self.client.get_verifications(self.client_id).data}
        except LendingRefusal as error:
            if _step_not_built(error):
                return {"ok": True, "verifications": None}
            return failure(self.env, error)
        except LendingError as error:
            return failure(self.env, error)

    @property
    def documents_local(self):
        """No vault host configured (Settings, Kapu lending, Document upload hosts): the vault
        isn't built yet, so uploaded documents stay in Odoo instead of going to it."""
        hosts = self.env["ir.config_parameter"].sudo().get_str("mfi_lending_api.upload_hosts") or ""
        return not hosts.strip()

    def _documents_seen(self, items):
        """A local file the service now has STORED is deleted here (D-004), unless the
        documents are kept in Odoo (no vault yet): then the file never left, and stays."""
        stored = {item["id"] for item in items if item.get("state") == "STORED"}
        if not stored or self.documents_local:
            return
        documents = self.partner.sudo().mfi_document_ids.filtered(
            lambda d: d.lending_document_id in stored and d.file)
        for document in documents:
            document.with_context(mfi_lending_sync=True).write({
                "file": False,
                "lending_stored": True,
                "note": self.env._("Stored in the lending service"),
            })
            rules.audit(self.env, "document.purged_local_copy", self.partner,
                        {"kind": document.kind, "lending_id": document.lending_document_id})

    # ------------------------------------------------------------------
    # Commands from the onboarding screen
    # ------------------------------------------------------------------

    def _command(self, fn, step=False):
        """``step``: a call on a step of an existing client (phone, documents, submit),
        which the service may not have built yet."""
        if not rules.allowed(self.env, "lending.push"):
            return local_failure(self.env._("You do not have permission to do this."))
        try:
            return dict(fn() or {}, ok=True)
        except LendingRefusal as error:
            if step and _step_not_built(error) and self._client_exists():
                return local_failure(self.env._(STEP_NOT_BUILT))
            result = failure(self.env, error)
            if error.code == "stale_version":
                fresh = self.read()  # D-007: show what changed
                if fresh.get("ok"):
                    result["client"] = fresh["client"]
            return result
        except LendingError as error:
            return failure(self.env, error)

    def _client_exists(self):
        """Tell a step the service has not built (404 on the step) from a client it
        no longer has (404 on the client too)."""
        try:
            self.client.get_client(self.client_id)
        except LendingError:
            return False
        return True

    def update_contact(self, values):
        """Change a draft's details (merge patch), then the temporary local copy (D-004).

        Contact details always; since contract draft.3 (plan A1) also the identity
        details, so a draft returned for correction is fixed here. Empty values are
        left unchanged: a required field can't be cleared."""
        def run():
            patch, local = {}, {}
            for api_key, field_name in IDENTITY_FIELDS.items():
                value = (values.get(api_key) or "").strip() if isinstance(values.get(api_key), str) else values.get(api_key)
                if not value:
                    continue
                if api_key == "idType":
                    if value not in ID_TYPES:
                        raise LendingRefusal(400, {"code": "invalid_field", "field": "idType"})
                    patch[api_key], local[field_name] = ID_TYPES[value], value
                elif api_key == "dateOfBirth":
                    born = fields.Date.to_date(value)
                    if not born or born >= fields.Date.context_today(self.partner):
                        raise LendingRefusal(400, {"code": "invalid_field", "field": "dateOfBirth"})
                    patch[api_key], local[field_name] = fields.Date.to_string(born), born
                elif api_key == "kraPin":
                    pin = value.upper()
                    if not KRA_PIN_RE.match(pin):
                        raise LendingRefusal(400, {"code": "invalid_field", "field": "kraPin"})
                    patch[api_key], local[field_name] = pin, pin
                else:
                    patch[api_key], local[field_name] = value, value
            if "phone" in values:
                phone = e164(values["phone"])
                if not phone:
                    raise LendingRefusal(400, {"code": "invalid_field", "field": "phone"})
                patch["phone"], local["phone"] = phone, values["phone"]
            if "email" in values:
                patch["email"] = values["email"] or None
                local["email"] = values["email"] or False
            if "address" in values:
                address = values["address"] or {}
                patch["address"] = {k: address.get(k) or None for k in ("county", "town", "street", "landmark")}
                local.update({f"mfi_{k}": address.get(k) or False for k in ("county", "town", "street", "landmark")})
            if not patch:
                return {}
            current = self.client.get_client(self.client_id)
            response = self.client.update_client(self.client_id, patch, if_match=current.etag)
            result = {"client": response.data}
            if local:
                # The service has accepted it: if Odoo's own rules refuse the local copy, say
                # so rather than undo an accepted change.
                try:
                    with self.env.cr.savepoint():
                        self._sudo_write(local)
                except (ValidationError, UserError) as error:
                    result["warning"] = self.env._(
                        "Saved in the lending service, but Odoo's copy was not updated: %s", error.args[0])
            rules.audit(self.env, "client.details_updated", self.partner,
                        {"fields": ", ".join(sorted(patch)), "lending_id": self.client_id})
            return result
        return self._command(run)

    def send_details(self):
        """The contact details, address, next of kin and business as they are in Odoo,
        as one merge patch (a draft only): the onboarding steps' Details, and any
        later edit of them (ResPartner.write)."""
        def run():
            current = self.client.get_client(self.client_id)
            if current.data.get("state") != "DRAFT":
                return {"notDraft": True}
            patch = contact_patch(self.partner)
            if not patch:
                return {}
            response = self.client.update_client(self.client_id, patch, if_match=current.etag)
            rules.audit(self.env, "client.details_updated", self.partner,
                        {"fields": ", ".join(sorted(patch)), "lending_id": self.client_id})
            return {"client": response.data}
        result = self._command(run)
        if result.get("notDraft"):
            return local_failure(self.env._(
                "The lending service takes no more changes to this client: it was submitted."))
        return result

    def send_phone_code(self):
        def run():
            client_id = self.client_id
            response = self._run("sendPhoneCode", {"at": fields.Datetime.now().isoformat()},
                                 lambda key: self.client.send_phone_code(client_id, idempotency_key=key))
            return {"sent": response.data}
        return self._command(run, step=True)

    def confirm_phone(self, code):
        def run():
            client_id = self.client_id
            code_ = (code or "").strip()
            response = self._run("confirmPhoneCode", {"code": code_},
                                 lambda key: self.client.confirm_phone_code(client_id, code_, idempotency_key=key))
            rules.audit(self.env, "client.phone_confirmed", self.partner, {"lending_id": client_id})
            return {"confirmed": response.data}
        return self._command(run, step=True)

    def upload(self, document_type, content, content_type, local_document=None):
        """Request an upload address, send the file there, say it is sent. The file
        is never stored in Odoo on the way (it may already be, as a held document)."""
        client_id = self.client_id
        checksum = BinaryBytes(content).checksum
        body = {"documentType": document_type, "contentType": content_type, "sizeBytes": len(content)}
        requested = self._run("requestDocumentUpload", dict(body, file=checksum),
                              lambda key: self.client.request_document_upload(
                                  client_id, document_type, content_type, len(content), idempotency_key=key))
        document_id = requested.data["documentId"]
        if local_document:
            local_document.with_context(mfi_lending_sync=True).sudo().lending_document_id = document_id
        self.client.put_upload(requested.data["uploadUrl"], content, content_type)
        completed = self._run("completeDocumentUpload", {"document": document_id},
                              lambda key: self.client.complete_document_upload(
                                  client_id, document_id, idempotency_key=key))
        rules.audit(self.env, "document.sent_to_lending", self.partner,
                    {"type": document_type, "lending_id": document_id})
        return dict(completed.data or {}, documentId=document_id)

    def upload_file(self, document_type, content, content_type):
        def run():
            _ = self.env._
            if not DOCUMENT_TYPE_RE.match(document_type or ""):
                return {"skipped": _("Unknown document type.")}
            if content_type not in UPLOAD_CONTENT_TYPES:
                return {"skipped": _("Only JPEG, PNG or PDF files are accepted.")}
            if len(content) > MAX_UPLOAD_BYTES:
                return {"skipped": _("The file is larger than 10 MB.")}
            document = self.upload(document_type, content, content_type)
            self._note_sent(document_type, document["documentId"], content if self.documents_local else None)
            return {"document": document}
        result = self._command(run, step=True)
        if result.get("skipped"):
            return local_failure(result["skipped"])
        return result

    def _note_sent(self, document_type, document_id, content=None):
        """A file sent straight to the service leaves a note in Odoo, never the file,
        so Odoo's own checks (documents complete) count it. With the documents kept in
        Odoo (no vault yet), ``content`` is the file itself, kept on the note."""
        kind = KIND_OF_TYPE.get(document_type)
        if kind:
            values = {"partner_id": self.partner.id, "kind": kind, "lending_document_id": document_id,
                      "lending_stored": True, "note": self.env._("Sent to the lending service")}
            if content is not None:
                extension = {"ID_DOCUMENT": "id", "CLIENT_PHOTO": "photo", "KRA_PIN_CERTIFICATE": "kra-pin"}
                values.update(file=BinaryBytes(content), file_name=f"{extension.get(document_type, 'document')}-{document_id[:8]}",
                              note=self.env._("Kept in Odoo: no vault configured yet"))
            self.env["mfi.client.document"].sudo().with_context(mfi_lending_sync=True).create(values)

    def send_upload_link(self, document_types, channel):
        def run():
            client_id = self.client_id
            types = sorted(document_types or [])
            response = self._run("sendUploadLink", {"documentTypes": types, "channel": channel,
                                                   "at": fields.Datetime.now().isoformat()},
                                 lambda key: self.client.send_upload_link(client_id, types, channel,
                                                                          idempotency_key=key))
            return {"sent": response.data}
        return self._command(run, step=True)

    def submit(self):
        if rules.allowed(self.env, "lending.push"):
            refusal = self.table_refusal()
            if refusal:
                # The service would block the case for good: correct the client first.
                return local_failure(self.env._("Not submitted. %(reason)s Correct it, then submit again.",
                                                reason=refusal))

        def run():
            client_id = self.client_id
            current = self.client.get_client(client_id)
            response = self._run("submitClient", {"version": current.etag},
                                 lambda key: self.client.submit_client(client_id, idempotency_key=key,
                                                                       if_match=current.etag))
            rules.audit(self.env, "client.submitted", self.partner, {"lending_id": client_id})
            return {"client": response.data}
        return self._command(run, step=True)


def decode_upload(data):
    """A file from the browser (base64), as bytes."""
    return base64.b64decode(data or b"", validate=True)
