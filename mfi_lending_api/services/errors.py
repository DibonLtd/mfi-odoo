"""What the lending service answers when it does not do what was asked.

Two kinds, kept apart because Odoo reacts to them differently:

* ``LendingRefusal``: the service answered and said no, with a reason (an
  RFC 9457 problem). Branch on ``code``; never on ``detail``, which is for
  developers. Show ``message(env)`` to the person, highlight ``field``.
* ``LendingUnavailable``: no usable answer (network, timeout, 5xx, a body that
  is not a problem). The same command may be retried with the same key.

Neither carries personal data: ``detail`` from the service holds none, and we
add none (DECISIONS D-012).
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)

# The API's RefusalCode values (kapu-lending.v1.yaml), with what to tell staff.
REFUSAL_MESSAGES = {
    "sso_required": _lt("Sign in with SSO to use the lending service: log out, then use the SSO button on the login page."),
    "unauthenticated": _lt("The lending service did not accept your sign-in. Sign in again; if it persists, ask an administrator to check the connection."),
    "not_permitted": _lt("Your role in the lending service does not allow this."),
    "not_found": _lt("The lending service has no such record."),
    "invalid_field": _lt("The lending service refused a field as invalid."),
    "missing_field": _lt("The lending service needs a field that is missing."),
    "idempotency_key_required": _lt("The request was sent without its safety key. This is a fault in Odoo: report it with the reference."),
    "invalid_cursor": _lt("The list moved on. Start again from the first page."),
    "consent_required": _lt("The client's consent to checks is required."),
    "kra_pin_missing": _lt("A KRA PIN certificate needs the client's KRA PIN keyed in first."),
    "idempotency_key_reused": _lt("This action was already sent with different details. Start it again."),
    "client_already_exists": _lt("The lending service already has a client with this ID number or from this lead."),
    "wrong_state": _lt("The client's state in the lending service does not allow this now. Refresh to see what can be done."),
    "phone_not_confirmed": _lt("Confirm the client's phone before submitting."),
    "documents_missing": _lt("Required documents are not yet stored."),
    "request_in_progress": _lt("The same request is still being processed. Try again in a moment."),
    "code_incorrect": _lt("The code is incorrect. Ask the client to read it again."),
    "code_expired": _lt("The code has expired. Send a new one."),
    "stale_version": _lt("Someone changed this client since you opened it. It has been refreshed: check the changes and try again."),
    "if_match_required": _lt("The request was sent without its version. This is a fault in Odoo: report it with the reference."),
    # Phone codes, contract draft.7 (identity sends and checks them).
    "code_too_soon": _lt("Wait a moment before sending another code."),
    "too_many_codes": _lt("No more codes can be sent to this client today. Try again on the next working day."),
    "outside_working_hours": _lt("Codes are sent and checked from 08:00 to 20:00, Monday to Saturday, not on public holidays."),
    "dependency_unavailable": _lt("A service the lending service relies on (identity, messaging, approvals or Kapu Core) did not answer. Nothing was done: try again shortly."),
    # Products and applications, contract draft.9
    "client_not_active": _lt("The client is not active in the lending service yet: finish onboarding first."),
    "application_already_open": _lt("This client already has an application open. Continue that one."),
    "amount_out_of_range": _lt("The amount is outside what is allowed."),
    "term_not_allowed": _lt("This product does not offer that term or repayment frequency."),
    "product_not_active": _lt("That product is not active."),
    "guarantor_not_eligible": _lt("This person cannot guarantee the loan."),
    "phone_bound_to_borrower": _lt("That phone number is the borrower's: a guarantor needs their own phone."),
    "application_incomplete": _lt("The application is not complete yet."),
    "security_insufficient": _lt("The security (guarantors and collateral) does not cover the loan."),
    "version_has_errors": _lt("The terms have errors: fix them, then try again."),
    "preview_required": _lt("Preview the terms as they stand before submitting."),
    "cbk_letter_required": _lt("A price or credit term changed: record CBK's letter instead of scheduling."),
    "terms_code_mismatch": _lt("The terms code on the copy does not match the offer: print the documents again."),
    "signer_missing": _lt("A required signer is missing on this document."),
    "offer_lapsed": _lt("The offer has lapsed: the application must be decided again."),
    # Contract draft.21
    "core_refused": _lt("Kapu Core refused the loan: nothing was booked. See the detail, correct it and submit again."),
    "kid_not_acknowledged": _lt("The client must acknowledge the key information document (KID) before signing."),
    "approval_chain_unfillable": _lt("Today's role holders can't complete this product's approval chain."),
    "approval_mandate_missing": _lt("No approval rules (mandate) are in force for this product."),
    # The approval engine (kapu-approval.v1)
    "not_eligible": _lt("You may not decide this step."),
    "step_up_required": _lt("This step moves money: sign in again with your one-time code, then decide again."),
    "not_originator": _lt("Only whoever submitted the request may do this."),
    "request_already_open": _lt("A request for this is already open."),
    "unfillable": _lt("Today's role holders can't complete the approval chain."),
    "no_mandate": _lt("No approval rules (mandate) are in force for this."),
    "no_tier": _lt("No approval tier covers this amount."),
    "unknown_flag": _lt("The request names a flag the approval rules don't know."),
    "invalid_mandate": _lt("The approval rules (mandate) are not valid."),
    "not_implemented": _lt("The lending service does not offer this yet."),
    "request_not_supported": _lt("The lending service did not accept how Odoo sent this request. This is a fault in Odoo: report it with the reference."),
    "internal_error": _lt("The lending service failed while doing this. Nothing was done twice: try again shortly, and report it with the reference if it persists."),
}
UNKNOWN_REFUSAL = _lt("The lending service refused the request.")
UNAVAILABLE = _lt("The lending service could not be reached. Nothing was lost: try again shortly.")
REFERENCE = _lt("Reference: %s")

# The request fields the service may name, in staff's words.
FIELD_LABELS = {
    "names": _lt("Names (first, middle and last)"),  # contract draft.7: identity compares the full name
    "firstName": _lt("First name"),
    "middleName": _lt("Middle name"),
    "lastName": _lt("Last name"),
    "idType": _lt("ID type"),
    "idNumber": _lt("ID number"),
    "dateOfBirth": _lt("Date of birth"),
    "kraPin": _lt("KRA PIN"),
    "phone": _lt("Phone"),
    "email": _lt("Email"),
    "consentToChecks": _lt("Consent to checks"),
    "leadRef": _lt("Lead"),
    "code": _lt("Code"),
    "address": _lt("Address"),
    "nextOfKin": _lt("Next of kin"),
    "business": _lt("Business"),
    "documentType": _lt("Document type"),
    "contentType": _lt("File type"),
    "cursor": _lt("Page"),
}


def money_text(money):
    """{"amount": "10000.00", "currency": "KES"} as "KES 10,000.00" (contract: money is a string)."""
    try:
        return f"{money.get('currency', 'KES')} {float(money['amount']):,.2f}"
    except (TypeError, ValueError, KeyError):
        return str(money)


def retry_when(env, retry_at):
    """The service's retryAt (UTC, ISO 8601) in the person's own time zone, or None."""
    if not retry_at:
        return None
    try:
        moment = datetime.fromisoformat(str(retry_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    zone = ZoneInfo(env.user.tz) if env.user.tz else timezone.utc
    return moment.astimezone(zone).strftime("%a %d %b, %H:%M")


def field_label(env, field):
    label = FIELD_LABELS.get(field)
    return env._(label) if label else field


class LendingError(Exception):
    """Base for every answer that is not what was asked for."""

    def message(self, env):
        raise NotImplementedError


class LendingRefusal(LendingError):
    """The service said no, with a reason."""

    def __init__(self, status, problem):
        problem = problem or {}
        self.status = status
        self.sign_in_expired = False
        self.code = problem.get("code") or "unknown"
        self.field = problem.get("field")
        self.trace_id = problem.get("traceId")
        self.detail = problem.get("detail")  # for developers and logs; never shown as the reason
        self.existing_client_id = problem.get("existingClientId")
        self.missing_documents = problem.get("missingDocuments") or []
        self.retry_after_seconds = problem.get("retryAfterSeconds")
        self.retry_at = problem.get("retryAt")  # draft.7: when to try again (UTC)
        # draft.9
        self.existing_application_id = problem.get("existingApplicationId")
        self.limit = problem.get("limit") or None  # {kind, amount: Money}
        self.missing_items = problem.get("missingItems") or []
        self.findings = problem.get("findings") or []
        self.reason = problem.get("reason")
        super().__init__(f"{status} {self.code}")

    def message(self, env):
        text = env._(REFUSAL_MESSAGES.get(self.code, UNKNOWN_REFUSAL))
        if self.detail and (self.code in ("not_eligible", "core_refused", "dependency_unavailable") or self.code not in REFUSAL_MESSAGES):
            # The approval engine gives the rule that bars the person here, by design; and for a
            # reason Odoo doesn't know yet, the service's own explanation is better than none.
            text = f"{text} {self.detail}"
        if self.field:
            text = f"{text} ({field_label(env, self.field)})"
        if self.missing_documents:
            text = f"{text}: {', '.join(self.missing_documents)}"
        if self.limit and (self.limit.get("amount") or {}).get("amount"):
            kind = {"PRODUCT_MIN": env._("the product's minimum"), "PRODUCT_MAX": env._("the product's maximum"),
                    "TIER": env._("the client's tier limit"), "CLIENT": env._("the client's limit"),
                    "SECURITY": env._("what the security covers")}.get(self.limit.get("kind"), env._("the limit"))
            text = f"{text} {env._('Limit: %(kind)s, %(amount)s.', kind=kind, amount=money_text(self.limit['amount']))}"
        if self.missing_items:
            text = f"{text} {env._('Still to do: %s.', ', '.join(self.missing_items))}"
        if self.reason:
            text = f"{text} " + {"ACTIVE_BORROWER": env._("They have a loan of their own running."),
                                 "GUARANTEES_AT_LIMIT": env._("They already guarantee as much as allowed.")
                                 }.get(self.reason, self.reason)
        if self.findings:
            text = f"{text} " + "; ".join(f"{f.get('field')}: {f.get('message') or f.get('code')}" for f in self.findings[:5])
        when = retry_when(env, self.retry_at)
        if when:
            text = f"{text} {env._('Possible again from %s.') % when}"
        if self.trace_id:
            text = f"{text} {env._(REFERENCE) % self.trace_id}"
        return text

    def as_dict(self, env):
        return {
            "kind": "refusal",
            "status": self.status,
            "code": self.code,
            "field": self.field,
            "traceId": self.trace_id,
            "message": self.message(env),
            "existingClientId": self.existing_client_id,
            "missingDocuments": self.missing_documents,
            "retryAfterSeconds": self.retry_after_seconds,
            "retryAt": self.retry_at,
            "existingApplicationId": self.existing_application_id,
            "limit": self.limit,
            "missingItems": self.missing_items,
            "findings": self.findings,
            "reason": self.reason,
        }


class LendingUnavailable(LendingError):
    """No usable answer: try again later, with the same key."""

    def __init__(self, reason, status=None, trace_id=None, code=None):
        self.reason = reason  # technical, for logs only
        self.status = status
        self.trace_id = trace_id
        self.code = code or "unavailable"  # the service's own code when it sent one (internal_error)
        super().__init__(reason)

    def message(self, env):
        text = env._(REFUSAL_MESSAGES.get(self.code, UNAVAILABLE))
        if self.trace_id:
            text = f"{text} {env._(REFERENCE) % self.trace_id}"
        return text

    def as_dict(self, env):
        return {"kind": "unavailable", "status": self.status, "code": self.code,
                "traceId": self.trace_id, "message": self.message(env)}


class LendingNotConfigured(LendingError):
    """The connection is switched off or incomplete: a set-up problem, not the service's."""

    def __init__(self, what):
        self.what = what
        self.code = "not_configured"
        self.status = None
        self.trace_id = None
        super().__init__(what)

    def message(self, env):
        return env._("The lending service connection is not set up: %s. Ask an administrator (Settings, Kapu lending).") % self.what

    def as_dict(self, env):
        return {"kind": "not_configured", "status": None, "code": self.code,
                "traceId": None, "message": self.message(env)}
