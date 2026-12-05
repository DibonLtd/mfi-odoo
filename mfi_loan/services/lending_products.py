"""The Products screen over the lending service (contract draft.9).

Products are the institution's own: its people draft a version, the service
validates it and previews it (the loan calculator and the KID), it goes for two
approvals in the approval engine (never the drafter's), then either CBK's letter is
recorded, or, when no price or credit term changed, it is scheduled. A version
becomes ACTIVE on its effective date. Odoo decides none of this: it shows each
version's ``actions`` and sends what the person chose.
"""

from ..models import rules
from .lending_desk import LendingDesk


class Products(LendingDesk):

    @staticmethod
    def probe(client):
        client.list_products(limit=1)

    # Reads -------------------------------------------------------------

    def list(self, cursor=None):
        return self._do("product.read", lambda: {"page": self.client.list_products(cursor=cursor).data})

    def product(self, product_id):
        return self._do("product.read", lambda: {"product": self.client.get_product(product_id).data})

    def version(self, version_id):
        return self._do("product.read", lambda: {"version": self.client.get_product_version(version_id).data})

    def kid(self, version_id):
        return self._do("product.read", lambda: {"kid": self.client.get_product_kid(version_id).data})

    # Drafting ----------------------------------------------------------

    def new_version(self, product_id=None, product_name=None, copy_of=None, terms=None):
        """A new product (product_name) or the next version of one (product_id), usually a copy."""
        def run():
            body = {"productId": product_id or None, "productName": (product_name or "").strip() or None,
                    "copyOf": copy_of or None, "terms": terms or {}}
            response = self._run("createProductVersion", body,
                                 lambda key: self.client.create_product_version(body, idempotency_key=key))
            rules.audit(self.env, "product.version_drafted", None,
                        {"product": product_id or body["productName"], "lending_id": response.data.get("id")})
            return {"version": response.data}
        return self._do("product.draft", run)

    def update_terms(self, version_id, terms):
        """A merge patch of the draft's terms: send only what changes."""
        def run():
            current = self.client.get_product_version(version_id)
            response = self.client.update_product_version(version_id, {"terms": terms}, if_match=current.etag)
            return {"version": response.data}
        return self._do("product.draft", run)

    def discard(self, version_id):
        def run():
            current = self.client.get_product_version(version_id)
            self.client.discard_product_version(version_id, if_match=current.etag)
            rules.audit(self.env, "product.version_discarded", None, {"lending_id": version_id})
            return {"discarded": True}
        return self._do("product.draft", run)

    def validate(self, version_id):
        return self._do("product.draft", lambda: {"validation": self.client.validate_product_version(version_id).data})

    def preview(self, version_id, samples=None):
        return self._do("product.draft",
                        lambda: {"preview": self.client.preview_product_version(version_id, samples).data})

    # Approval and activation -------------------------------------------

    def submit(self, version_id):
        def run():
            current = self.client.get_product_version(version_id)
            response = self._run("submitProductVersion", {"version": current.etag},
                                 lambda key: self.client.submit_product_version(version_id, idempotency_key=key,
                                                                                if_match=current.etag),
                                 lending_ref=version_id)
            rules.audit(self.env, "product.version_submitted", None, {"lending_id": version_id})
            return {"version": response.data}
        return self._do("product.submit", run)

    def upload_cbk_letter(self, version_id, content, content_type):
        """CBK's letter: an upload address, the file, then complete. Answers its documentId,
        for record_cbk_approval."""
        def run():
            problem = self._check_file(content, content_type)
            if problem:
                return {"skipped": problem}
            body = {"documentType": "CBK_APPROVAL_LETTER", "contentType": content_type, "sizeBytes": len(content)}
            requested = self._run("requestProductDocumentUpload", body,
                                  lambda key: self.client.request_product_document_upload(
                                      version_id, content_type, len(content), idempotency_key=key),
                                  lending_ref=version_id)
            document_id = self._send_file(requested, content, content_type)
            self._run("completeProductDocumentUpload", {"document": document_id},
                      lambda key: self.client.complete_product_document_upload(version_id, document_id,
                                                                               idempotency_key=key),
                      lending_ref=version_id)
            return {"documentId": document_id}
        result = self._do("product.cbk", run)
        if result.get("skipped"):
            return {"ok": False, "error": {"kind": "local", "code": "local", "message": result["skipped"]}}
        return result

    def record_cbk_approval(self, version_id, reference, dated, document_id, effective_from):
        def run():
            body = {"reference": reference, "dated": dated, "documentId": document_id,
                    "effectiveFrom": effective_from}
            response = self._run("recordCbkApproval", body,
                                 lambda key: self.client.record_cbk_approval(version_id, body, idempotency_key=key),
                                 lending_ref=version_id)
            rules.audit(self.env, "product.cbk_recorded", None, {"lending_id": version_id, "reference": reference})
            return {"version": response.data}
        return self._do("product.cbk", run)

    def schedule(self, version_id, effective_from):
        def run():
            response = self._run("scheduleProductVersion", {"effectiveFrom": effective_from},
                                 lambda key: self.client.schedule_product_version(version_id, effective_from,
                                                                                  idempotency_key=key),
                                 lending_ref=version_id)
            rules.audit(self.env, "product.version_scheduled", None,
                        {"lending_id": version_id, "from": effective_from})
            return {"version": response.data}
        return self._do("product.cbk", run)
