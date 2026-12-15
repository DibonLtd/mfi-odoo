"""The New application screen over the lending service (contract draft.9).

The officer types the loan and sees its cost live (a quote changes nothing), opens a
draft application for an active client, names guarantors (anyone, checked against
the register at once; consent by a code to the guarantor's own phone), adds
collateral and its evidence, and submits: the completeness gate, then approval in
the approval engine (never decided by the officer who recorded it). Once approved,
the offer lists the documents to print with a terms code on every page; they are
signed on paper and each signed copy is recorded and its scan sent. SIGNED once all
are in. The service decides every state; Odoo shows the ``actions`` a read offers.
"""

from odoo.addons.mfi_lending_api.services import LendingError

from ..models import rules
from .lending_desk import LendingDesk, money


def _e164(phone):
    """A Kenyan number as E.164 (+2547…), as the contract asks; anything else as typed."""
    msisdn = rules.kenyan_msisdn(phone)
    return f"+{msisdn}" if msisdn else phone

ID_TYPES = {"national_id": "NATIONAL_ID", "alien_id": "ALIEN_ID", "passport": "PASSPORT"}


def loan_terms(amount, term_length, term_unit, frequency):
    return {"amount": money(amount), "term": {"length": int(term_length), "unit": term_unit},
            "repaymentFrequency": frequency}


class Applications(LendingDesk):

    @staticmethod
    def probe(client):
        client.list_applications(limit=1)

    # Reads -------------------------------------------------------------

    def list(self, cursor=None, state=None, client_id=None, mine=False):
        def run():
            created_by = "me" if mine else None  # the contract's own value for "opened by me"
            return {"page": self.client.list_applications(cursor=cursor, state=state, client_id=client_id,
                                                          created_by=created_by).data}
        return self._do("application.read", run)

    def get(self, application_id):
        """The application with its documents, as one read for the screen."""
        def run():
            application = self.client.get_application(application_id).data
            try:
                documents = self.client.list_application_documents(application_id).data
            except LendingError:  # documents are a part the service may answer later; the rest still shows
                documents = {"items": [], "unavailable": True}
            return {"application": application, "documents": documents}
        return self._do("application.read", run)

    def quote(self, product_id, amount, term_length, term_unit, frequency, client_id=None):
        """The cost as the officer types: no Idempotency-Key, nothing logged, nothing changed."""
        def run():
            body = dict(loan_terms(amount, term_length, term_unit, frequency), productId=product_id)
            if client_id:
                body["clientId"] = client_id
            return {"quote": self.client.quote(body).data}
        return self._do("application.read", run)

    def application_quote(self, application_id):
        return self._do("application.read",
                        lambda: {"quote": self.client.get_application_quote(application_id).data})

    def offer(self, application_id):
        return self._do("application.read", lambda: {"offer": self.client.get_offer(application_id).data})

    # The draft -----------------------------------------------------------

    def create(self, partner, product_id, amount, term_length, term_unit, frequency, purpose):
        """A draft application for an Odoo client that is in the lending service."""
        def run():
            client_id = partner.sudo().mfi_lending_client_id
            if not client_id:
                return {"local": self.env._("Create the client in the lending service first (onboarding).")}
            body = dict(loan_terms(amount, term_length, term_unit, frequency), clientId=client_id,
                        productId=product_id, purpose=(purpose or "").strip())
            response = self._run("createApplication", body,
                                 lambda key: self.client.create_application(body, idempotency_key=key))
            rules.audit(self.env, "application.created", partner, {"lending_id": response.data.get("id")})
            return {"application": response.data}
        return self._local(self._do("application.create", run))

    def update(self, application_id, values):
        """Change a draft's loan terms or purpose (merge patch, fresh ETag)."""
        def run():
            patch = {}
            if {"amount", "termLength", "termUnit", "frequency"} & values.keys():
                patch.update(loan_terms(values["amount"], values["termLength"], values["termUnit"],
                                        values["frequency"]))
            if "purpose" in values:
                patch["purpose"] = (values["purpose"] or "").strip()
            current = self.client.get_application(application_id)
            return {"application": self.client.update_application(application_id, patch, if_match=current.etag).data}
        return self._do("application.update", run)

    # Guarantors ----------------------------------------------------------

    def add_guarantor(self, application_id, values):
        def run():
            body = {"firstName": values.get("firstName"), "middleName": values.get("middleName") or None,
                    "lastName": values.get("lastName"), "idType": ID_TYPES.get(values.get("idType"), "NATIONAL_ID"),
                    "idNumber": values.get("idNumber"), "dateOfBirth": values.get("dateOfBirth"),
                    "phone": _e164(values.get("phone")), "relationship": values.get("relationship"),
                    "consentToChecks": bool(values.get("consentToChecks"))}
            response = self._run("addGuarantor", body,
                                 lambda key: self.client.add_guarantor(application_id, body, idempotency_key=key),
                                 lending_ref=application_id)
            return {"guarantor": response.data}
        return self._do("application.update", run)

    def update_guarantor(self, application_id, guarantor_id, patch):
        if patch.get("phone"):
            patch = dict(patch, phone=_e164(patch["phone"]))
        return self._do("application.update", lambda: {
            "guarantor": self.client.update_guarantor(application_id, guarantor_id, patch).data})

    def remove_guarantor(self, application_id, guarantor_id):
        def run():
            self.client.remove_guarantor(application_id, guarantor_id)
            return {"removed": True}
        return self._do("application.update", run)

    def send_consent_code(self, application_id, guarantor_id):
        def run():
            response = self._run("sendGuarantorConsentCode", {"guarantor": guarantor_id, "loanExplained": True},
                                 lambda key: self.client.send_guarantor_consent_code(application_id, guarantor_id,
                                                                                     idempotency_key=key),
                                 lending_ref=application_id)
            return {"sent": response.data}
        return self._do("application.update", run)

    def confirm_consent(self, application_id, guarantor_id, code):
        def run():
            code_ = (code or "").strip()
            response = self._run("confirmGuarantorConsent", {"guarantor": guarantor_id, "code": code_},
                                 lambda key: self.client.confirm_guarantor_consent(application_id, guarantor_id, code_,
                                                                                   idempotency_key=key),
                                 lending_ref=application_id)
            return {"guarantor": response.data}
        return self._do("application.update", run)

    # Collateral ----------------------------------------------------------

    def add_collateral(self, application_id, values):
        def run():
            body = {"type": values.get("type"), "description": values.get("description"),
                    "quantity": int(values.get("quantity") or 1), "estimatedValue": money(values.get("estimatedValue")),
                    "keptAt": values.get("keptAt") or None,
                    "owner": {"kind": values.get("ownerKind") or "BORROWER",
                              "guarantorId": values.get("guarantorId") or None}}
            response = self._run("addCollateralItem", body,
                                 lambda key: self.client.add_collateral_item(application_id, body, idempotency_key=key),
                                 lending_ref=application_id)
            return {"item": response.data}
        return self._do("application.update", run)

    def update_collateral(self, application_id, item_id, patch):
        if "estimatedValue" in patch and not isinstance(patch["estimatedValue"], dict):
            patch = dict(patch, estimatedValue=money(patch["estimatedValue"]))
        return self._do("application.update", lambda: {
            "item": self.client.update_collateral_item(application_id, item_id, patch).data})

    def remove_collateral(self, application_id, item_id):
        def run():
            self.client.remove_collateral_item(application_id, item_id)
            return {"removed": True}
        return self._do("application.update", run)

    # Documents -----------------------------------------------------------

    def upload_document(self, application_id, document_type, content, content_type, collateral_item_id=None):
        def run():
            problem = self._check_file(content, content_type)
            if problem:
                return {"local": problem}
            body = {"documentType": document_type, "contentType": content_type, "sizeBytes": len(content),
                    "collateralItemId": collateral_item_id or None}
            requested = self._run("requestApplicationDocumentUpload", body,
                                  lambda key: self.client.request_application_document_upload(
                                      application_id, document_type, content_type, len(content),
                                      idempotency_key=key, collateral_item_id=collateral_item_id),
                                  lending_ref=application_id)
            document_id = self._send_file(requested, content, content_type)
            completed = self._complete(application_id, document_id)
            return {"document": dict(completed or {}, documentId=document_id)}
        return self._local(self._do("application.update", run))

    def _complete(self, application_id, document_id):
        return self._run("completeApplicationDocumentUpload", {"document": document_id},
                         lambda key: self.client.complete_application_document_upload(
                             application_id, document_id, idempotency_key=key),
                         lending_ref=application_id).data

    # Decision ------------------------------------------------------------

    def submit(self, application_id):
        def run():
            current = self.client.get_application(application_id)
            response = self._run("submitApplication", {"version": current.etag},
                                 lambda key: self.client.submit_application(application_id, idempotency_key=key,
                                                                            if_match=current.etag),
                                 lending_ref=application_id)
            rules.audit(self.env, "application.submitted", None, {"lending_id": application_id})
            return {"application": response.data}
        return self._do("application.submit", run)

    def withdraw(self, application_id, reason):
        def run():
            reason_ = (reason or "").strip()
            if not reason_:
                return {"local": self.env._("Give the reason for withdrawing.")}
            response = self._run("withdrawApplication", {"reason": reason_},
                                 lambda key: self.client.withdraw_application(application_id, reason_,
                                                                              idempotency_key=key),
                                 lending_ref=application_id)
            rules.audit(self.env, "application.withdrawn", None, {"lending_id": application_id})
            return {"application": response.data}
        return self._local(self._do("application.update", run))

    # The offer: signed on paper, each copy recorded --------------------

    def record_signed_document(self, application_id, values, content, content_type):
        """One signed copy: who signed, when, the terms code printed on it, the officer's
        attestation; then its scan, sent and completed as an application document."""
        def run():
            problem = self._check_file(content, content_type)
            if problem:
                return {"local": problem}
            if not values.get("officerAttests"):
                return {"local": self.env._("Confirm that you saw the signatures on the copy.")}
            body = {"kind": values.get("kind"), "guarantorId": values.get("guarantorId") or None,
                    "termsCode": (values.get("termsCode") or "").strip(), "signedOn": values.get("signedOn"),
                    "signers": values.get("signers") or [], "officerAttests": True, "contentType": content_type}
            requested = self._run("recordSignedDocument", body,
                                  lambda key: self.client.record_signed_document(application_id, body,
                                                                                 idempotency_key=key),
                                  lending_ref=application_id)
            document_id = self._send_file(requested, content, content_type)
            completed = self._complete(application_id, document_id)
            rules.audit(self.env, "application.signed_copy_recorded", None,
                        {"lending_id": application_id, "kind": body["kind"]})
            return {"document": dict(completed or {}, documentId=document_id)}
        return self._local(self._do("application.update", run))

    @staticmethod
    def _local(result):
        """A check Odoo makes before calling (``{"local": message}``) as a failure."""
        if result.get("local"):
            return {"ok": False, "error": {"kind": "local", "code": "local", "message": result["local"],
                                           "field": None, "traceId": None, "status": None}}
        return result
