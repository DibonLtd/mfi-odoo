"""The Kapu lending staff API, slice 1 (Requirements/kapu-lending.v1.yaml).

One method per operation. Writes take the ``Idempotency-Key`` from the caller
(the command log keeps it, so a retry sends the same key: DECISIONS D-006);
PATCH and submit take the ``ETag`` of a fresh read (D-007). Answers come back
as ``LendingResponse``; refusals and outages as the exceptions in ``errors``.

Logging carries the method, the path template, the status, the time and the
trace id: never a body, a name or a number (D-012).
"""

import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlparse

import requests

from .auth import token_provider
from .config import LendingConfig
from .errors import LendingNotConfigured, LendingRefusal, LendingUnavailable

_logger = logging.getLogger(__name__)

JSON = "application/json"
MERGE_PATCH = "application/merge-patch+json"
PROBLEM = "application/problem+json"
UPLOAD_CONTENT_TYPES = ("image/jpeg", "image/png", "application/pdf")


@dataclass
class TransportResponse:
    status: int
    headers: dict
    content: bytes


_connections = threading.local()


def _http():
    """One keep-alive connection pool per Odoo worker thread: each call then skips a new TLS
    handshake (a document upload makes three calls in a row)."""
    pool = getattr(_connections, "session", None)
    if pool is None:
        pool = _connections.session = requests.Session()
    return pool


def requests_transport(method, url, headers, body, timeout):
    """The real network. Tests swap ``LendingClient.transport`` for a fake."""
    try:
        response = _http().request(method, url, headers=headers, data=body, timeout=timeout,
                                    allow_redirects=False)
    except requests.Timeout:
        raise LendingUnavailable("timeout") from None
    except requests.RequestException as error:
        raise LendingUnavailable(type(error).__name__) from None
    return TransportResponse(response.status_code, dict(response.headers), response.content)


@dataclass
class LendingResponse:
    status: int
    data: dict = field(default_factory=dict)
    etag: str | None = None
    headers: dict = field(default_factory=dict)


class LendingClient:
    transport = staticmethod(requests_transport)

    def __init__(self, env, session=None, cfg=None):
        self.env = env
        self.cfg = (cfg or LendingConfig.load(env)).check()
        self.tokens = token_provider(self.cfg, session)

    @classmethod
    def for_request(cls, env):
        """A client acting as the person of the current HTTP request, if any."""
        from odoo.http import request  # noqa: PLC0415

        session = request.session if request else None
        return cls(env, session=session)

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    def _headers(self, *, idempotency_key=None, if_match=None, content_type=None, trace_id=None):
        headers = {
            "Authorization": f"Bearer {self.tokens.token()}",
            "Accept": f"{JSON}, {PROBLEM}",
        }
        if trace_id:
            # W3C trace context: the service then uses our trace id as its traceId (draft.3), so
            # Odoo's log line and the service's problem name the same call.
            headers["traceparent"] = f"00-{trace_id}-{secrets.token_hex(8)}-01"
        if content_type:
            headers["Content-Type"] = content_type
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        if if_match:
            headers["If-Match"] = if_match
        if self.cfg.is_stub and self.cfg.stub_example:
            headers["X-Stub-Example"] = self.cfg.stub_example
        return headers

    def _call(self, method, template, path, **kwargs):
        try:
            return self._send(method, template, path, **kwargs)
        except LendingRefusal as error:
            if getattr(error, "sign_in_expired", False):
                # Only when signing in again fixes it. A fresh token refused (by the exchange or by
                # the lending service) is a set-up problem: signing out would only loop.
                self._sign_out()
            raise

    def _sign_out(self):
        """The person's Keycloak sign-in has ended: tell the web client, which signs them out and
        shows the sign-in page instead of an error."""
        if self.cfg.auth_mode != "token_exchange":
            return  # a service account or static token: an administrator's problem, not the person's
        from odoo.http import request  # noqa: PLC0415
        from odoo.http.session import SessionExpiredException  # noqa: PLC0415

        if not request or getattr(request, "session", None) is None or not request.session.uid:
            return
        # The page then goes through Sign out (auth_keycloak_users), which ends the Keycloak
        # session too: otherwise Keycloak would sign the person straight back in.
        _logger.info("lending sign-in expired: signing out uid %s", request.session.uid)
        raise SessionExpiredException("Your sign-in has expired. Sign in again.")

    def _send(self, method, template, path, *, body=None, content_type=JSON, query=None,
              idempotency_key=None, if_match=None):
        if method == "POST" and not idempotency_key:
            # validate, preview and quote change nothing and the contract asks no key, but the live
            # service refuses a POST without one (idempotency_key_required): a fresh key is harmless.
            idempotency_key = secrets.token_hex(16)
        url = self.cfg.base_url + path
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v not in (None, "")})
        payload = None
        if body is not None:
            payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        trace_id = secrets.token_hex(16)
        headers = self._headers(idempotency_key=idempotency_key, if_match=if_match,
                                content_type=content_type if body is not None else None, trace_id=trace_id)
        started = time.monotonic()
        try:
            raw = self.transport(method, url, headers, payload,
                                 (self.cfg.connect_timeout, self.cfg.read_timeout))
        except LendingUnavailable as error:
            error.trace_id = error.trace_id or trace_id
            _logger.warning("lending %s %s unavailable (%s) in %dms trace=%s", method, template, error.reason,
                            (time.monotonic() - started) * 1000, trace_id)
            raise
        data = self._decode(raw)
        trace = (data.get("traceId") if isinstance(data, dict) else None) or trace_id
        _logger.info("lending %s %s -> %s in %dms%s", method, template, raw.status,
                     (time.monotonic() - started) * 1000, f" trace={trace}" if trace else "")
        if raw.status >= 500:
            # internal_error and the like: retry later with the same Idempotency-Key (draft.3).
            code = data.get("code") if isinstance(data, dict) else None
            raise LendingUnavailable(f"{raw.status} from the service", raw.status, trace, code)
        if raw.status >= 400:
            if not isinstance(data, dict) or "code" not in data:
                raise LendingUnavailable(f"{raw.status} without a problem body", raw.status, trace)
            raise LendingRefusal(raw.status, data)
        headers = {k.lower(): v for k, v in raw.headers.items()}
        return LendingResponse(raw.status, data if isinstance(data, dict) else {}, headers.get("etag"), headers)

    @staticmethod
    def _decode(raw):
        if not raw.content:
            return {}
        try:
            return json.loads(raw.content)
        except ValueError:
            if raw.status < 400:
                raise LendingUnavailable(f"{raw.status} with a body that is not JSON", raw.status) from None
            return None

    # ------------------------------------------------------------------
    # Clients
    # ------------------------------------------------------------------

    def list_clients(self, *, limit=50, cursor=None, state=None, lead_ref=None):
        return self._call("GET", "/v1/clients", "/v1/clients",
                          query={"limit": limit, "cursor": cursor, "state": state, "leadRef": lead_ref})

    def create_client(self, body, *, idempotency_key):
        return self._call("POST", "/v1/clients", "/v1/clients", body=body, idempotency_key=idempotency_key)

    def get_client(self, client_id):
        return self._call("GET", "/v1/clients/{id}", f"/v1/clients/{_id(client_id)}")

    def update_client(self, client_id, patch, *, if_match):
        return self._call("PATCH", "/v1/clients/{id}", f"/v1/clients/{_id(client_id)}", body=patch,
                          content_type=MERGE_PATCH, if_match=if_match)

    def submit_client(self, client_id, *, idempotency_key, if_match):
        return self._call("POST", "/v1/clients/{id}/submit", f"/v1/clients/{_id(client_id)}/submit",
                          idempotency_key=idempotency_key, if_match=if_match)

    def get_verifications(self, client_id):
        return self._call("GET", "/v1/clients/{id}/verifications",
                          f"/v1/clients/{_id(client_id)}/verifications")

    # ------------------------------------------------------------------
    # Phone verification
    # ------------------------------------------------------------------

    def send_phone_code(self, client_id, *, idempotency_key):
        return self._call("POST", "/v1/clients/{id}/phone-verification",
                          f"/v1/clients/{_id(client_id)}/phone-verification", idempotency_key=idempotency_key)

    def confirm_phone_code(self, client_id, code, *, idempotency_key):
        return self._call("POST", "/v1/clients/{id}/phone-verification/confirm",
                          f"/v1/clients/{_id(client_id)}/phone-verification/confirm",
                          body={"code": code}, idempotency_key=idempotency_key)

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------

    def list_documents(self, client_id):
        return self._call("GET", "/v1/clients/{id}/documents", f"/v1/clients/{_id(client_id)}/documents")

    def request_document_upload(self, client_id, document_type, content_type, size_bytes, *, idempotency_key):
        return self._call("POST", "/v1/clients/{id}/documents", f"/v1/clients/{_id(client_id)}/documents",
                          body={"documentType": document_type, "contentType": content_type,
                                "sizeBytes": size_bytes},
                          idempotency_key=idempotency_key)

    def complete_document_upload(self, client_id, document_id, *, idempotency_key):
        return self._call("POST", "/v1/clients/{id}/documents/{documentId}/complete",
                          f"/v1/clients/{_id(client_id)}/documents/{_id(document_id)}/complete",
                          idempotency_key=idempotency_key)

    def send_upload_link(self, client_id, document_types, channel, *, idempotency_key):
        return self._call("POST", "/v1/clients/{id}/upload-links", f"/v1/clients/{_id(client_id)}/upload-links",
                          body={"documentTypes": list(document_types), "channel": channel},
                          idempotency_key=idempotency_key)

    # ------------------------------------------------------------------
    # Products (contract draft.9): the institution's products and their versions
    # ------------------------------------------------------------------

    def list_products(self, *, limit=50, cursor=None):
        return self._call("GET", "/v1/products", "/v1/products", query={"limit": limit, "cursor": cursor})

    def get_product(self, product_id):
        return self._call("GET", "/v1/products/{id}", f"/v1/products/{_id(product_id)}")

    def create_product_version(self, body, *, idempotency_key):
        """A draft: a new product (productName) or a new version (productId), usually copyOf the current one."""
        return self._call("POST", "/v1/product-versions", "/v1/product-versions", body=body,
                          idempotency_key=idempotency_key)

    def get_product_version(self, version_id):
        return self._call("GET", "/v1/product-versions/{id}", f"/v1/product-versions/{_id(version_id)}")

    def update_product_version(self, version_id, patch, *, if_match):
        return self._call("PATCH", "/v1/product-versions/{id}", f"/v1/product-versions/{_id(version_id)}",
                          body=patch, content_type=MERGE_PATCH, if_match=if_match)

    def discard_product_version(self, version_id, *, if_match):
        return self._call("DELETE", "/v1/product-versions/{id}", f"/v1/product-versions/{_id(version_id)}",
                          if_match=if_match)

    def validate_product_version(self, version_id):
        return self._call("POST", "/v1/product-versions/{id}/validate",
                          f"/v1/product-versions/{_id(version_id)}/validate")

    def preview_product_version(self, version_id, samples=None):
        """The loan calculator on the draft's terms; ``samples`` ([LoanTerms]) or the service's own."""
        return self._call("POST", "/v1/product-versions/{id}/preview",
                          f"/v1/product-versions/{_id(version_id)}/preview", body={"samples": samples or []})

    def submit_product_version(self, version_id, *, idempotency_key, if_match):
        return self._call("POST", "/v1/product-versions/{id}/submit", f"/v1/product-versions/{_id(version_id)}/submit",
                          idempotency_key=idempotency_key, if_match=if_match)

    def request_product_document_upload(self, version_id, content_type, size_bytes, *, idempotency_key,
                                        document_type="CBK_APPROVAL_LETTER"):
        return self._call("POST", "/v1/product-versions/{id}/documents",
                          f"/v1/product-versions/{_id(version_id)}/documents",
                          body={"documentType": document_type, "contentType": content_type, "sizeBytes": size_bytes},
                          idempotency_key=idempotency_key)

    def complete_product_document_upload(self, version_id, document_id, *, idempotency_key):
        return self._call("POST", "/v1/product-versions/{id}/documents/{documentId}/complete",
                          f"/v1/product-versions/{_id(version_id)}/documents/{_id(document_id)}/complete",
                          idempotency_key=idempotency_key)

    def record_cbk_approval(self, version_id, body, *, idempotency_key):
        """CBK's letter: reference, dated, documentId, effectiveFrom."""
        return self._call("POST", "/v1/product-versions/{id}/cbk-approval",
                          f"/v1/product-versions/{_id(version_id)}/cbk-approval", body=body,
                          idempotency_key=idempotency_key)

    def schedule_product_version(self, version_id, effective_from, *, idempotency_key):
        return self._call("POST", "/v1/product-versions/{id}/schedule",
                          f"/v1/product-versions/{_id(version_id)}/schedule", body={"effectiveFrom": effective_from},
                          idempotency_key=idempotency_key)

    def get_product_kid(self, version_id):
        return self._call("GET", "/v1/product-versions/{id}/kid", f"/v1/product-versions/{_id(version_id)}/kid")

    # ------------------------------------------------------------------
    # Applications (contract draft.9)
    # ------------------------------------------------------------------

    def quote(self, body):
        """The cost of a loan as the officer types: changes nothing, so no Idempotency-Key."""
        return self._call("POST", "/v1/quotes", "/v1/quotes", body=body)

    def list_applications(self, *, limit=50, cursor=None, state=None, client_id=None, created_by=None):
        return self._call("GET", "/v1/applications", "/v1/applications", query={
            "limit": limit, "cursor": cursor, "state": state, "clientId": client_id, "createdBy": created_by})

    def create_application(self, body, *, idempotency_key):
        return self._call("POST", "/v1/applications", "/v1/applications", body=body, idempotency_key=idempotency_key)

    def get_application(self, application_id):
        return self._call("GET", "/v1/applications/{id}", f"/v1/applications/{_id(application_id)}")

    def update_application(self, application_id, patch, *, if_match):
        return self._call("PATCH", "/v1/applications/{id}", f"/v1/applications/{_id(application_id)}", body=patch,
                          content_type=MERGE_PATCH, if_match=if_match)

    def get_application_quote(self, application_id):
        return self._call("GET", "/v1/applications/{id}/quote", f"/v1/applications/{_id(application_id)}/quote")

    def add_guarantor(self, application_id, body, *, idempotency_key):
        return self._call("POST", "/v1/applications/{id}/guarantors", f"/v1/applications/{_id(application_id)}/guarantors",
                          body=body, idempotency_key=idempotency_key)

    def _guarantor_path(self, application_id, guarantor_id, tail=""):
        return (f"/v1/applications/{{id}}/guarantors/{{guarantorId}}{tail}",
                f"/v1/applications/{_id(application_id)}/guarantors/{_id(guarantor_id)}{tail}")

    def get_guarantor(self, application_id, guarantor_id):
        return self._call("GET", *self._guarantor_path(application_id, guarantor_id))

    def update_guarantor(self, application_id, guarantor_id, patch):
        return self._call("PATCH", *self._guarantor_path(application_id, guarantor_id), body=patch,
                          content_type=MERGE_PATCH)

    def remove_guarantor(self, application_id, guarantor_id):
        return self._call("DELETE", *self._guarantor_path(application_id, guarantor_id))

    def send_guarantor_consent_code(self, application_id, guarantor_id, *, idempotency_key, loan_explained=True):
        """Draft 19: the officer's word that they explained the loan first (the SMS names no one)."""
        return self._call("POST", *self._guarantor_path(application_id, guarantor_id, "/consent-code"),
                          body={"loanExplained": bool(loan_explained)}, idempotency_key=idempotency_key)

    def confirm_guarantor_consent(self, application_id, guarantor_id, code, *, idempotency_key):
        return self._call("POST", *self._guarantor_path(application_id, guarantor_id, "/consent-code/confirm"),
                          body={"code": code}, idempotency_key=idempotency_key)

    def add_collateral_item(self, application_id, body, *, idempotency_key):
        return self._call("POST", "/v1/applications/{id}/collateral", f"/v1/applications/{_id(application_id)}/collateral",
                          body=body, idempotency_key=idempotency_key)

    def update_collateral_item(self, application_id, item_id, patch):
        return self._call("PATCH", "/v1/applications/{id}/collateral/{itemId}",
                          f"/v1/applications/{_id(application_id)}/collateral/{_id(item_id)}", body=patch,
                          content_type=MERGE_PATCH)

    def remove_collateral_item(self, application_id, item_id):
        return self._call("DELETE", "/v1/applications/{id}/collateral/{itemId}",
                          f"/v1/applications/{_id(application_id)}/collateral/{_id(item_id)}")

    def list_application_documents(self, application_id):
        return self._call("GET", "/v1/applications/{id}/documents", f"/v1/applications/{_id(application_id)}/documents")

    def request_application_document_upload(self, application_id, document_type, content_type, size_bytes, *,
                                            idempotency_key, collateral_item_id=None):
        body = {"documentType": document_type, "contentType": content_type, "sizeBytes": size_bytes}
        if collateral_item_id:
            body["collateralItemId"] = collateral_item_id
        return self._call("POST", "/v1/applications/{id}/documents", f"/v1/applications/{_id(application_id)}/documents",
                          body=body, idempotency_key=idempotency_key)

    def complete_application_document_upload(self, application_id, document_id, *, idempotency_key):
        return self._call("POST", "/v1/applications/{id}/documents/{documentId}/complete",
                          f"/v1/applications/{_id(application_id)}/documents/{_id(document_id)}/complete",
                          idempotency_key=idempotency_key)

    def submit_application(self, application_id, *, idempotency_key, if_match):
        return self._call("POST", "/v1/applications/{id}/submit", f"/v1/applications/{_id(application_id)}/submit",
                          idempotency_key=idempotency_key, if_match=if_match)

    def withdraw_application(self, application_id, reason, *, idempotency_key):
        return self._call("POST", "/v1/applications/{id}/withdraw", f"/v1/applications/{_id(application_id)}/withdraw",
                          body={"reason": reason}, idempotency_key=idempotency_key)

    def get_offer(self, application_id):
        return self._call("GET", "/v1/applications/{id}/offer", f"/v1/applications/{_id(application_id)}/offer")

    def record_signed_document(self, application_id, body, *, idempotency_key):
        """One signed copy (kind, termsCode as printed, signedOn, signers, officerAttests, contentType):
        answers with its upload address."""
        return self._call("POST", "/v1/applications/{id}/offer/signed-documents",
                          f"/v1/applications/{_id(application_id)}/offer/signed-documents", body=body,
                          idempotency_key=idempotency_key)

    def put_upload(self, upload_url, content, content_type):
        """Send the file to the address the service gave. Only to an allowed host,
        never with our token (the address carries its own authority)."""
        if content_type not in UPLOAD_CONTENT_TYPES:
            raise ValueError(f"content type {content_type} is not accepted")
        parsed = urlparse(upload_url)
        host = (parsed.hostname or "").lower()
        if self.cfg.documents_local:
            # No vault host configured (the vault isn't built yet): the service is still asked for
            # the address and told the upload is complete; the file stays in Odoo (mfi_loan keeps it).
            # Filling in "Document upload hosts" sends files to the vault from then on.
            _logger.info("lending PUT upload skipped: no vault host configured, document kept in Odoo")
            return
        if self.cfg.is_stub and self.cfg.skip_upload_transfer:
            _logger.info("lending PUT upload skipped (stub, skip transfer)")
            return
        if parsed.scheme != "https" or host not in self.cfg.upload_hosts:
            # A set-up problem, not an outage: name the host (never the path or its token) so an
            # administrator can add it to "Document upload hosts" if it is the vault's.
            _logger.warning("lending PUT upload refused: host %s (%s) is not in Document upload hosts",
                            host or "?", parsed.scheme or "?")
            if parsed.scheme != "https":
                raise LendingNotConfigured(f"the upload address for {host or '?'} is not https")
            raise LendingNotConfigured(f"the upload host {host or '?'} is not in Document upload hosts")
        started = time.monotonic()
        raw = self.transport("PUT", upload_url, {"Content-Type": content_type}, content,
                             (self.cfg.connect_timeout, max(self.cfg.read_timeout, 60)))
        _logger.info("lending PUT upload -> %s in %dms", raw.status, (time.monotonic() - started) * 1000)
        if raw.status >= 300:
            raise LendingUnavailable(f"upload answered {raw.status}", raw.status)


def _id(value):
    """Path ids are UUIDs: refuse anything else rather than build a strange path."""
    text = str(value or "")
    if not text or any(c not in "0123456789abcdefABCDEF-" for c in text) or len(text) > 64:
        raise ValueError("not a lending service id")
    return text
