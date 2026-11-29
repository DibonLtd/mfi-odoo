"""POST /api/mfi/v1/tickets: the lending service opens a Helpdesk ticket.

Signed with an Odoo API key (``Authorization: Bearer <key>``) of a user in
the "lending service API" group; nothing else is open to that user. Errors are
problem details (RFC 9457), with a ``code`` and the ``field`` at fault, in the
lending service's own style. See docs/lending-api/HELPDESK-API.md.
"""

import json

from odoo import fields, http
from odoo.http import request
from odoo.tools.mail import plaintext2html

from ..models.res_config_settings import TEAM_PARAM

PATH = "/api/mfi/v1/tickets"
SCOPE = "mfi_helpdesk"
GROUP = "mfi_helpdesk.group_lending_api"
PRIORITIES = {"LOW": "0", "MEDIUM": "1", "HIGH": "2", "URGENT": "3"}
# The kind of ticket, as a Helpdesk tag (Odoo 20 has no ticket types).
KINDS = {"COMPLAINT": "Complaint", "QUERY": "Query", "REQUEST": "Request"}
# field: maximum length
TEXT_FIELDS = {"subject": 200, "description": 10000, "clientId": 100, "reference": 100}
CONTACT_FIELDS = {"name": 200, "phone": 32, "email": 200}
FIELDS = {*TEXT_FIELDS, "type", "priority", "contact"}


class Refusal(Exception):
    def __init__(self, status, code, detail, field=None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.field = status, code, detail, field


def _problem(refusal):
    body = {"type": f"urn:odoo-mfi:problem:{refusal.code}", "title": refusal.detail, "status": refusal.status,
            "detail": refusal.detail, "code": refusal.code, "field": refusal.field}
    return request.make_response(json.dumps(body), status=refusal.status,
                                 headers=[("Content-Type", "application/problem+json")])


def _text(body, name, limit, required=False):
    value = body.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise Refusal(400, "missing_field", f"{name} is required.", name)
        return None
    if not isinstance(value, str):
        raise Refusal(400, "invalid_field", f"{name} must be a string.", name)
    value = value.strip()
    if len(value) > limit:
        raise Refusal(400, "invalid_field", f"{name} is longer than {limit} characters.", name)
    return value


def _choice(body, name, choices):
    value = body.get(name)
    if value is None:
        return None
    if value not in choices:
        raise Refusal(400, "invalid_field", f"{name} must be one of {', '.join(choices)}.", name)
    return choices[value]


def ticket_values(env, body):
    """The new ticket from the request body, or Refusal."""
    if not isinstance(body, dict):
        raise Refusal(400, "invalid_body", "The body must be a JSON object.")
    unknown = sorted(set(body) - FIELDS)
    if unknown:
        raise Refusal(400, "unknown_field", f"Unknown field: {unknown[0]}.", unknown[0])
    values = {"name": _text(body, "subject", TEXT_FIELDS["subject"], required=True)}
    description = _text(body, "description", TEXT_FIELDS["description"])
    if description:
        values["description"] = plaintext2html(description)
    priority = _choice(body, "priority", PRIORITIES)
    if priority:
        values["priority"] = priority
    kind = _choice(body, "type", KINDS)
    if kind:
        Tag = env["helpdesk.tag"]
        tag = Tag.search([("name", "=ilike", kind)], limit=1) or Tag.create({"name": kind})
        values["tag_ids"] = [fields.Command.link(tag.id)]
    reference = _text(body, "reference", TEXT_FIELDS["reference"])
    if reference:
        values["mfi_source_ref"] = reference
    client_id = _text(body, "clientId", TEXT_FIELDS["clientId"])
    partner = env["res.partner"]
    if client_id:
        values["mfi_lending_client_id"] = client_id
        partner = partner.search([("mfi_lending_client_id", "=", client_id)], limit=1)
    contact = body.get("contact")
    if contact is not None:
        if not isinstance(contact, dict):
            raise Refusal(400, "invalid_field", "contact must be an object.", "contact")
        unknown = sorted(set(contact) - set(CONTACT_FIELDS))
        if unknown:
            raise Refusal(400, "unknown_field", f"Unknown field: contact.{unknown[0]}.", f"contact.{unknown[0]}")
        for name, limit in CONTACT_FIELDS.items():
            try:
                value = _text(contact, name, limit)
            except Refusal as refusal:
                refusal.field = f"contact.{name}"
                raise
            if value and not partner:
                values[f"partner_{name}"] = value
    if partner:
        values["partner_id"] = partner.id
    team = env["helpdesk.team"].browse(int(env["ir.config_parameter"].get_str(TEAM_PARAM) or 0)).exists()
    values["team_id"] = (team or env["helpdesk.team"].search([], limit=1)).id
    if not values["team_id"]:
        raise Refusal(503, "not_configured", "Odoo has no Helpdesk team to receive tickets.")
    return values


def ticket_json(ticket):
    return {
        "id": ticket.id,
        "number": ticket.ticket_ref,
        "subject": ticket.name,
        "stage": ticket.stage_id.name,
        "team": ticket.team_id.name,
        "clientId": ticket.mfi_lending_client_id or None,
        "clientLinked": bool(ticket.partner_id.is_mfi_client),
        "reference": ticket.mfi_source_ref or None,
        "createdAt": ticket.create_date.isoformat(timespec="seconds") + "Z",
    }


class TicketApi(http.Controller):

    @http.route(PATH, type="http", auth="bearer", bearer_scope=SCOPE, methods=["POST"], csrf=False)
    def create_ticket(self):
        try:
            return self._create_ticket()
        except Refusal as refusal:
            return _problem(refusal)

    def _create_ticket(self):
        if not request.env.user.has_group(GROUP):
            raise Refusal(403, "not_permitted", "This key may not open tickets.")
        # The integration user may do nothing else: the ticket is written as it, in sudo.
        env = request.env(su=True)
        key = (request.httprequest.headers.get("Idempotency-Key") or "").strip()
        if len(key) > 100:
            raise Refusal(400, "invalid_field", "Idempotency-Key is longer than 100 characters.", "Idempotency-Key")
        Ticket = env["helpdesk.ticket"].with_context(active_test=False)
        if key:
            existing = Ticket.search([("mfi_idempotency_key", "=", key)], limit=1)
            if existing:
                return request.make_json_response(ticket_json(existing), status=200)
        try:
            body = json.loads(request.httprequest.get_data() or b"null")
        except ValueError:
            raise Refusal(400, "invalid_body", "The body is not valid JSON.") from None
        values = ticket_values(env, body)
        if key:
            values["mfi_idempotency_key"] = key
        ticket = Ticket.create(values)
        return request.make_json_response(ticket_json(ticket), status=201)
