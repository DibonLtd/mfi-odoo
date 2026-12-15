"""A loan application decided in the lending service (contract draft.9, D-030).

Odoo's own loan application (mfi.loan) is the face of the lending service's
application, linked by its id, so the chatter, activities, the CRM opportunity,
documents, lists and reports keep working. The lending service decides every state
and action; Odoo keeps a copy of what its lists and reports need (state, quote,
guarantors, collateral), refreshed whenever the loan is opened from the service and
on a schedule, as clients keep a temporary copy (D-004).

- Guarantors are child records (mfi.loan.guarantor): the contract allows several.
- Collateral reuses the loan's chattel lines (mfi.loan.chattel), now any collateral type.
- Documents reuse the loan's documents (mfi.client.document); signed copies go
  through the offer instead.
- The local approval chain and pricing stay for loans decided in Odoo; a linked loan
  shows the lending service's quote and state instead.
"""

import json
from datetime import date as Date

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..services.lending import DOCUMENT_TYPES
from ..services.lending_applications import Applications
from ..services.lending_products import Products
from .rules import TERMS

APPLICATION_STATES = [
    ("DRAFT", "Draft"), ("IN_APPROVAL", "In approval"), ("APPROVED", "Approved"), ("DECLINED", "Declined"),
    ("SIGNED", "Signed"), ("DISBURSED", "Disbursed"), ("WITHDRAWN", "Withdrawn"), ("LAPSED", "Lapsed"),
]
COLLATERAL_TYPES = [
    ("CHATTELS", "Chattels"), ("VEHICLE", "Vehicle"), ("LAND", "Land"), ("DEPOSITS", "Deposits"),
    ("GOODS_FINANCED", "Goods financed"), ("RECEIVABLES", "Receivables"), ("SALARY", "Salary"),
]
ID_TYPES = [("national_id", "National ID"), ("alien_id", "Alien ID"), ("passport", "Passport")]
PERSONAL_GROUPS = ("mfi_loan.group_mfi_loan_officer,mfi_loan.group_mfi_credit_manager,"
                   "mfi_loan.group_mfi_head_office,mfi_loan.group_mfi_admin")


def _amount(money):
    try:
        return float((money or {}).get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0


# Evidence the lending service takes for a pledged item whatever the checklist says.
COLLATERAL_EVIDENCE = {"COLLATERAL_PHOTO", "LOGBOOK", "VALUATION_REPORT", "TITLE_DEED"}


def _document_type(kind):
    """The lending service's name for an Odoo document kind (National ID is ID_DOCUMENT...)."""
    return DOCUMENT_TYPES.get(kind) or kind.upper()


def _raise(result):
    """A service result that failed, as Odoo's own error message."""
    if not result.get("ok"):
        raise UserError((result.get("error") or {}).get("message") or "The lending service refused.")
    return result


class MfiLoan(models.Model):
    _inherit = "mfi.loan"

    mfi_lending_application_id = fields.Char("Lending service application", readonly=True, copy=False, index=True)
    mfi_lending_state = fields.Selection(APPLICATION_STATES, "In the lending service", readonly=True, copy=False,
                                         tracking=True, index=True)
    mfi_lending_actions = fields.Char(readonly=True, copy=False, help="What the lending service offers now.")
    mfi_offer_json = fields.Text("Offer (as printed)", readonly=True, copy=False,
                                 help="The offer the agreement was last printed from.")
    mfi_lending_missing = fields.Char("Still needed", readonly=True, copy=False,
                                      help="The checklist items the lending service still needs.")
    mfi_lending_documents = fields.Char(
        "Documents asked", readonly=True, copy=False,
        help="The document types on the application's checklist, comma separated: with collateral "
             "evidence, the only ones the lending service takes.")
    mfi_lending_offer_expires = fields.Datetime("Offer valid until", readonly=True, copy=False)
    mfi_lending_synced_at = fields.Datetime("Read from the lending service", readonly=True, copy=False)
    mfi_approval_request_id = fields.Char("Approval request", readonly=True, copy=False, index=True,
                                          help="The approval engine's request deciding this application (My tasks).")
    mfi_purpose = fields.Char("Purpose", tracking=True, help="What the loan is for.")
    # The lending service's quote (its own calculator), kept for the form and reports
    mfi_term_id = fields.Many2one(
        "mfi.product.term", "Term", tracking=True, domain="[('product_id', '=', product_id)]",
        help="One of the terms the loan type offers in the lending service, with its repayment frequency.")
    mfi_quote_json = fields.Text("Quote (as received)", readonly=True, copy=False,
                                 help="The lending service's quote the loan's figures and its accounting come from.")
    mfi_schedule_count = fields.Integer("Instalments (schedule)", readonly=True, copy=False)
    mfi_schedule_every = fields.Integer("Days between instalments", readonly=True, copy=False)
    mfi_schedule_first = fields.Integer("Days to the first instalment", readonly=True, copy=False)
    mfi_quote_interest = fields.Monetary("Interest", readonly=True, copy=False)
    mfi_quote_charges = fields.Monetary("Fees", readonly=True, copy=False, help="Every fee, as the loan type sets them.")
    mfi_quote_excise = fields.Monetary("Excise duty", readonly=True, copy=False)
    mfi_quote_fees = fields.Text("Fees in the quote", readonly=True, copy=False)
    mfi_quote_instalment = fields.Monetary("Instalment", readonly=True, copy=False)
    mfi_quote_count = fields.Integer("Instalments", readonly=True, copy=False)
    mfi_quote_total = fields.Monetary("Total repayable (quote)", readonly=True, copy=False)
    mfi_quote_net = fields.Monetary("Net payout", readonly=True, copy=False)
    mfi_quote_apr = fields.Char("APR", readonly=True, copy=False)
    mfi_quote_at = fields.Datetime("Quoted on", readonly=True, copy=False)
    guarantor_line_ids = fields.One2many("mfi.loan.guarantor", "loan_id", "Guarantors", copy=False)
    # For the form: what the lending service offers now, and whether the loan can go there
    mfi_lending_product_linked = fields.Boolean(compute="_compute_mfi_lending_flags")
    mfi_lending_client_ready = fields.Boolean(compute="_compute_mfi_lending_flags")
    mfi_lending_can_submit = fields.Boolean(compute="_compute_mfi_lending_flags")
    mfi_lending_can_withdraw = fields.Boolean(compute="_compute_mfi_lending_flags")
    mfi_lending_can_sign = fields.Boolean(compute="_compute_mfi_lending_flags")
    mfi_lending_can_update = fields.Boolean(compute="_compute_mfi_lending_flags")

    @api.depends("product_id.mfi_lending_product_id", "partner_id.mfi_lending_client_id", "mfi_lending_actions")
    def _compute_mfi_lending_flags(self):
        for loan in self:
            actions = set((loan.mfi_lending_actions or "").split(","))
            loan.mfi_lending_product_linked = bool(loan.product_id.mfi_lending_product_id)
            loan.mfi_lending_client_ready = bool(loan.partner_id.sudo().mfi_lending_client_id)
            loan.mfi_lending_can_submit = "submit" in actions
            loan.mfi_lending_can_withdraw = "withdraw" in actions
            loan.mfi_lending_can_sign = "record_signed_document" in actions
            loan.mfi_lending_can_update = "update" in actions or not loan.mfi_lending_application_id

    # ------------------------------------------------------------------

    def _mfi_desk(self):
        return Applications(self.env)

    def _mfi_loan_terms(self):
        """The loan as the contract's loan terms: the term chosen from the loan type's offer, else
        Odoo's own term as daily instalments over its days."""
        self.ensure_one()
        if self.mfi_term_id:
            return {"amount": self.principal, "term_length": self.mfi_term_id.length,
                    "term_unit": self.mfi_term_id.unit, "frequency": self.mfi_term_id.frequency}
        return {"amount": self.principal, "term_length": TERMS.get(self.term, 30), "term_unit": "DAY",
                "frequency": "DAILY"}

    @api.onchange("product_id")
    def _onchange_mfi_term_product(self):
        if self.mfi_term_id and self.mfi_term_id.product_id != self.product_id:
            self.mfi_term_id = False
        if not self.mfi_term_id and len(self.product_id.mfi_term_ids) == 1:
            self.mfi_term_id = self.product_id.mfi_term_ids

    @api.onchange("product_id", "principal", "mfi_term_id", "partner_id")
    def _onchange_mfi_lending_quote(self):
        """The cost from the lending service as the officer types: its calculator, the loan type's
        rate and fees. Nothing is changed in the service."""
        if self.mfi_lending_application_id or not self.product_id.mfi_lending_product_id \
                or not self.mfi_term_id or self.principal <= 0:
            return None
        result = self._mfi_desk().quote(self.product_id.mfi_lending_product_id, client_id=(
            self.partner_id.sudo().mfi_lending_client_id or None), **self._mfi_loan_terms())
        if not result.get("ok"):
            self.update(self._mfi_quote_values({}))
            return {"warning": {"title": self.env._("No quote"), "message": result["error"]["message"]}}
        self.update(self._mfi_quote_values(result["quote"]))
        return None

    def _mfi_lending_product(self):
        product_id = self.product_id.mfi_lending_product_id
        if not product_id:
            raise UserError(self.env._(
                "The loan type %s is not linked to a lending service product: link it on the loan type first.",
                self.product_id.name))
        return product_id

    def _mfi_has_action(self, action):
        return action in (self.mfi_lending_actions or "").split(",")

    def action_mfi_lending_quote(self):
        """The cost from the lending service's own calculator, as the loan stands."""
        self.ensure_one()
        if self.mfi_lending_application_id:
            result = _raise(self._mfi_desk().application_quote(self.mfi_lending_application_id))
        else:
            result = _raise(self._mfi_desk().quote(self._mfi_lending_product(), client_id=(
                self.partner_id.sudo().mfi_lending_client_id or None), **self._mfi_loan_terms()))
        self._mfi_note_quote(result["quote"])
        return True

    @api.constrains("guarantor_id_number", "partner_id", "state")
    def _check_one_guarantee_odoo(self):
        for loan in self.filtered(lambda l: l.state in OPEN_LOAN_STATES):
            check_one_guarantee(self.env, loan.guarantor_id_number, loan, loan.guarantor_name)

    def action_mfi_add_guarantor(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "mfi.lending.guarantor.add", "view_mode": "form",
                "target": "new", "name": self.env._("Add a guarantor"), "context": {"default_loan_id": self.id}}

    def _mfi_note_quote(self, quote):
        self.sudo().write(self._mfi_quote_values(quote))
        self.filtered(lambda l: l.state in ("draft", "pending_information"))._mfi_apply_quote()

    # ------------------------------------------------------------------
    # The loan's figures from the lending service's quote (LA-94)
    # ------------------------------------------------------------------

    def _mfi_priced_by_lending(self):
        return self.filtered(lambda l: l.product_id.mfi_lending_product_id and l.mfi_quote_json)

    def _reprice(self):
        """A loan type in the lending service is priced by its quote, not Odoo's rate and fee table."""
        by_lending = self._mfi_priced_by_lending()
        super(MfiLoan, self - by_lending)._reprice()
        by_lending.filtered(lambda l: l.state in ("draft", "pending_information"))._mfi_apply_quote()

    def _mfi_apply_quote(self):
        """Interest, total, instalments, schedule and fees (with excise and when each is taken)
        from the stored quote: what the loan shows and what disbursement posts."""
        taken = {"UPFRONT": "upfront", "DEDUCTED_AT_DISBURSEMENT": "deducted", "IN_SCHEDULE": "schedule"}
        for loan in self.sudo():
            quote = json.loads(loan.mfi_quote_json or "{}")
            if not quote:
                continue
            totals = quote.get("totals") or {}
            instalments = quote.get("instalments") or []
            count = quote.get("instalmentCount") or len(instalments) or 1
            dues = [Date.fromisoformat(i["dueDate"]) for i in instalments if i.get("dueDate")]
            quoted_on = Date.fromisoformat((quote.get("fetchedAt") or "")[:10]) if quote.get("fetchedAt") else None
            every = (dues[1] - dues[0]).days if len(dues) > 1 else 0
            first = (dues[0] - quoted_on).days if dues and quoted_on else 0
            if every <= 0:
                every = {"DAILY": 1, "WEEKLY": 7, "MONTHLY": 30}.get(
                    ((quote.get("loan") or {}).get("repaymentFrequency")), 1)
            if first <= 0:
                first = every
            if count == 1 and dues and quoted_on:
                first = every = max((dues[0] - quoted_on).days, 1)
            lines = [(5, 0, 0)]
            for charge in quote.get("charges") or []:
                amount = _amount(charge.get("amount"))
                if not amount:
                    continue
                lines.append((0, 0, {
                    "name": charge.get("label") or charge.get("name") or loan.env._("Fee"),
                    "product_ref": charge.get("name"), "amount": amount,
                    "excise": _amount(charge.get("exciseDuty")),
                    "timing": taken.get(charge.get("taken"), "deducted"),
                }))
            loan.write({
                "interest": _amount(totals.get("interest")),
                "total_repayable": _amount(totals.get("totalRepayable")),
                "installment": _amount(instalments[0].get("total")) if instalments else 0.0,
                "term_days": first + every * (count - 1),
                "daily_rate": 0.0,
                "mfi_schedule_count": count,
                "mfi_schedule_every": every,
                "mfi_schedule_first": first,
                "fee_line_ids": lines,
            })

    def _mfi_post_loan(self, method, reference, date):
        """Disbursing a loan of the lending service: post the application's own figures, read again
        so they are the ones the client signed."""
        if self.mfi_lending_application_id:
            result = self._mfi_desk().application_quote(self.mfi_lending_application_id)
            if result.get("ok"):
                self.sudo().write(self._mfi_quote_values(result["quote"]))
        if self._mfi_priced_by_lending():
            self._mfi_apply_quote()
        return super()._mfi_post_loan(method, reference, date)

    def _mfi_quote_values(self, quote):
        """A quote (Quote) as the loan's quote fields; an empty quote clears them."""
        totals = quote.get("totals") or {}
        instalments = quote.get("instalments") or []
        lines = []
        for charge in (quote.get("charges") or []) + (quote.get("thirdPartyCosts") or []):
            excise = _amount(charge.get("exciseDuty"))
            taken = {"UPFRONT": self.env._("paid upfront"), "DEDUCTED_AT_DISBURSEMENT": self.env._("deducted"),
                     "IN_SCHEDULE": self.env._("in the instalments")}.get(charge.get("taken"), "")
            lines.append(f"{charge.get('label') or charge.get('name')}: {_amount(charge.get('amount')):,.2f}"
                         + (f" + {excise:,.2f} excise" if excise else "") + (f" ({taken})" if taken else ""))
        return {
            "mfi_quote_interest": _amount(totals.get("interest")),
            "mfi_quote_charges": _amount(totals.get("charges")),
            "mfi_quote_excise": _amount(totals.get("exciseDuty")),
            "mfi_quote_fees": "\n".join(lines) or False,
            "mfi_quote_instalment": _amount(instalments[0].get("total")) if instalments else 0.0,
            "mfi_quote_count": quote.get("instalmentCount") or len(instalments),
            "mfi_quote_total": _amount(totals.get("totalRepayable")),
            "mfi_quote_net": _amount(totals.get("netPayout")),
            "mfi_quote_apr": quote.get("apr") or False,
            "mfi_quote_at": fields.Datetime.now() if quote else False,
            "mfi_quote_json": json.dumps(quote) if quote else False,
        }

    def action_mfi_lending_create(self):
        """Open the application in the lending service, with the guarantors and collateral
        already on the loan."""
        self.ensure_one()
        if self.mfi_lending_application_id:
            return self.action_mfi_lending_refresh()
        if not self.mfi_purpose:
            raise UserError(self.env._("Enter what the loan is for (Purpose) first."))
        if not self.mfi_term_id and self.product_id.mfi_term_ids:
            raise UserError(self.env._("Choose the term: one the loan type %s offers.", self.product_id.name))
        result = self._mfi_desk().create(self.partner_id, self._mfi_lending_product(),
                                         purpose=self.mfi_purpose, **self._mfi_loan_terms())
        error = result.get("error") or {}
        if not result.get("ok") and error.get("code") == "application_already_open" \
                and error.get("existingApplicationId"):
            return self._mfi_adopt_application(error["existingApplicationId"])
        application = _raise(result)["application"]
        self.sudo().mfi_lending_application_id = application["id"]
        for guarantor in self.guarantor_line_ids.filtered(lambda g: not g.lending_guarantor_id):
            guarantor._mfi_push()
        for item in self.chattel_ids.filtered(lambda c: not c.lending_item_id):
            item._mfi_push()
        self.message_post(body=self.env._("Created in the lending service."))
        return self.action_mfi_lending_refresh()

    def _mfi_adopt_application(self, application_id):
        """The client already has an application open in the lending service (one per client): link
        it to this loan when no other loan holds it, else say which loan to continue."""
        holder = self.sudo().search([("mfi_lending_application_id", "=", application_id), ("id", "!=", self.id)],
                                    limit=1)
        if holder:
            raise UserError(self.env._(
                "%(client)s already has an application open in the lending service, on loan %(loan)s. "
                "Continue that loan, or withdraw its application first.",
                client=self.partner_id.name, loan=holder.name))
        self.sudo().mfi_lending_application_id = application_id
        for guarantor in self.guarantor_line_ids.filtered(lambda g: not g.lending_guarantor_id):
            guarantor._mfi_push()
        for item in self.chattel_ids.filtered(lambda c: not c.lending_item_id):
            item._mfi_push()
        self.message_post(body=self.env._(
            "Linked to the application already open for %s in the lending service.", self.partner_id.name))
        return self.action_mfi_lending_refresh()

    def action_mfi_lending_refresh(self):
        """Read the application from the lending service and keep its copy up to date."""
        for loan in self.filtered("mfi_lending_application_id"):
            result = _raise(loan._mfi_desk().get(loan.mfi_lending_application_id))
            loan._mfi_note_application(result["application"])
        return True

    def _mfi_decided_by(self, application, state):
        """When the application has just been approved or declined: each approver, as (their Odoo
        partner, or an empty one when no user has their Keycloak id; their name)."""
        decision = application.get("decision") or {}
        if state == self.mfi_lending_state or state not in ("APPROVED", "DECLINED") \
                or decision.get("outcome") != state:
            return []
        Users = self.env["res.users"].sudo().with_context(active_test=False)
        decided = []
        for approver in decision.get("approvers") or []:
            user = approver.get("subject") and Users.search([("oauth_uid", "=", approver["subject"])], limit=1)
            partner = user.partner_id if user else self.env["res.partner"]
            decided.append((partner, partner.name or approver.get("name") or self.env._("an approver")))
        return decided

    def _mfi_note_application(self, application):
        self.ensure_one()
        missing = [item.get("item") for item in application.get("checklist") or []
                   if item.get("required") and not item.get("done")]
        quote = application.get("quote") or {}
        values = {
            "mfi_lending_state": application.get("state"),
            "mfi_lending_actions": ",".join(application.get("actions") or []),
            "mfi_lending_missing": ", ".join(filter(None, missing)) or False,
            "mfi_lending_documents": ",".join(
                item["item"].split(":", 1)[1] for item in application.get("checklist") or []
                if str(item.get("item") or "").startswith("document:")) or False,
            "mfi_lending_offer_expires": fields.Datetime.to_datetime(
                (application.get("offerExpiresAt") or "").replace("T", " ").replace("Z", "")[:19]) or False,
            "mfi_lending_synced_at": fields.Datetime.now(),
            "mfi_approval_request_id": application.get("approvalRequestId") or False,
        }
        if quote:
            values.update(mfi_quote_instalment=_amount(quote.get("instalment")),
                          mfi_quote_count=quote.get("instalmentCount") or 0,
                          mfi_quote_total=_amount(quote.get("totalRepayable")),
                          mfi_quote_net=_amount(quote.get("netPayout")),
                          mfi_quote_apr=quote.get("apr") or False)
        decided = self._mfi_decided_by(application, values["mfi_lending_state"])
        if decided:
            # An approval or decline: the change is posted as the approvers', not as whoever's
            # Refresh (or action) happened to notice it.
            before = dict(self._fields["mfi_lending_state"]._description_selection(self.env)).get(
                self.mfi_lending_state, self.mfi_lending_state or "")
            self.sudo().with_context(mfi_lending_sync=True, mail_notrack=True).write(values)
            after = dict(self._fields["mfi_lending_state"]._description_selection(self.env)).get(
                self.mfi_lending_state, self.mfi_lending_state)
            comment = (application.get("decision") or {}).get("comment")
            for partner, name in decided:
                body = self.env._("%(before)s → %(after)s in the lending service, by %(name)s.",
                                  before=before, after=after, name=name)
                if comment:
                    body = f"{body} {comment}"
                self.sudo().message_post(body=body, author_id=partner.id if partner else False,
                                         message_type="notification", subtype_xmlid="mail.mt_note")
        else:
            self.sudo().with_context(mfi_lending_sync=True).write(values)
        by_id = {g["id"]: g for g in application.get("guarantors") or []}
        for guarantor in self.guarantor_line_ids.filtered("lending_guarantor_id"):
            guarantor._mfi_note(by_id.get(guarantor.lending_guarantor_id))
        items = {i["id"]: i for i in application.get("collateral") or []}
        for item in self.chattel_ids.filtered("lending_item_id"):
            if item.lending_item_id in items:
                item.sudo().with_context(mfi_lending_sync=True).counted_value = _amount(
                    items[item.lending_item_id].get("countedValue"))

    def _mfi_documents_to_send(self):
        """The documents the lending service takes on an application: its checklist's, and collateral
        evidence tied to a pledged item. The rest (a signed application form, an NTSA report...)
        stay in Odoo: the service refuses any other type."""
        if not self.mfi_lending_documents and self.mfi_lending_application_id:
            self.action_mfi_lending_refresh()  # a loan from before the checklist was kept
        checklist = set(filter(None, (self.mfi_lending_documents or "").split(",")))
        return self.document_ids.filtered(lambda d: d.file and not d.lending_document_id and (
            _document_type(d.kind) in checklist
            or (_document_type(d.kind) in COLLATERAL_EVIDENCE and d.mfi_collateral_id.lending_item_id)))

    def action_mfi_lending_submit(self):
        self.ensure_one()
        if self._mfi_documents_to_send():
            self.action_mfi_lending_send_documents()
        result = _raise(self._mfi_desk().submit(self.mfi_lending_application_id))
        self._mfi_note_application(result["application"])
        self.message_post(body=self.env._("Submitted for approval in the lending service."))
        return True

    def action_mfi_lending_send_documents(self):
        """The loan's documents not yet in the lending service: each to its upload address."""
        self.ensure_one()
        sent = 0
        for document in self._mfi_documents_to_send():
            result = _raise(self._mfi_desk().upload_document(
                self.mfi_lending_application_id, _document_type(document.kind), bytes(document.file),
                document.file.mimetype, collateral_item_id=document.mfi_collateral_id.lending_item_id or None))
            document.sudo().with_context(mfi_lending_sync=True).lending_document_id = result["document"]["documentId"]
            sent += 1
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "message": self.env._("%s documents sent to the lending service.", sent)}}

    def action_mfi_approval_open(self):
        """The approval engine's request for this application: its chain, decisions and history."""
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "mfi_loan.approval_tasks", "name": self.env._("Approval"),
                "params": {"requestId": self.mfi_approval_request_id}}

    def action_mfi_lending_withdraw(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "mfi.lending.withdraw", "view_mode": "form",
                "target": "new", "context": {"default_loan_id": self.id}}

    def action_mfi_offer_agreement(self):
        """After approval: the offer's documents on the approved terms, in one file to print, sign by
        hand and record with Record signed copy: the KID acknowledgement, the loan agreement, the
        chattels mortgage when items are pledged, and a guarantee per guarantor. The terms code and
        reference are on every page."""
        self.ensure_one()
        offer = _raise(self._mfi_desk().offer(self.mfi_lending_application_id))["offer"]
        if not offer.get("documents"):
            raise UserError(self.env._("The offer has no documents to print yet. Press Refresh and try again."))
        kid_document = self._mfi_offer_document(offer, "KID_ACKNOWLEDGEMENT")
        version_id = ((kid_document or {}).get("terms") or {}).get("versionId")
        if version_id:
            # The KID itself is the product version's (GET /v1/product-versions/{id}/kid)
            offer["kid"] = _raise(Products(self.env).kid(version_id))["kid"]
        self.sudo().with_context(mfi_lending_sync=True).mfi_offer_json = json.dumps(offer)
        return self.env.ref("mfi_loan.action_report_mfi_offer_agreement").report_action(self)

    @staticmethod
    def _mfi_offer_document(offer, kind):
        return next((d for d in (offer or {}).get("documents") or [] if d.get("kind") == kind), None)

    def _mfi_offer_agreement(self):
        """For the report: the offer and its loan agreement's terms, amounts as numbers."""
        offer = json.loads(self.mfi_offer_json or "{}")
        terms = (self._mfi_offer_document(offer, "LOAN_AGREEMENT") or {}).get("terms") or {}
        quote = terms.get("quote") or {}
        loan = terms.get("loan") or {}
        rate = terms.get("interestRate") or {}
        return {
            "offer": offer, "terms": terms, "quote": quote,
            "amount": _amount(loan.get("amount")),
            "term": "%s %s" % ((loan.get("term") or {}).get("length") or "",
                               ((loan.get("term") or {}).get("unit") or "").lower() + "s"),
            "frequency": (loan.get("repaymentFrequency") or "").lower(),
            "rate": "%s%% per %s" % (rate.get("percent") or "", (rate.get("per") or "").lower()) if rate else "",
            "totals": {k: _amount(v) for k, v in (quote.get("totals") or {}).items()},
            "charges": [dict(c, amount=_amount(c.get("amount")), excise=_amount(c.get("exciseDuty")))
                        for c in (quote.get("charges") or []) + (quote.get("thirdPartyCosts") or [])],
            "instalments": [dict(i, total=_amount(i.get("total")), principal=_amount(i.get("principal")),
                                 interest=_amount(i.get("interest")), fees=_amount(i.get("fees")))
                            for i in quote.get("instalments") or []],
        }

    def _mfi_offer_documents(self):
        """For the report: each offer document in the offer's order, with what its page shows."""
        offer = json.loads(self.mfi_offer_json or "{}")
        guarantors = {g.lending_guarantor_id: g for g in self.guarantor_line_ids if g.lending_guarantor_id}
        documents = []
        for document in offer.get("documents") or []:
            terms = document.get("terms") or {}
            kind = document.get("kind")
            entry = {"kind": kind, "terms": terms, "signers": document.get("signers") or [],
                     "signed": bool(document.get("signedCopy"))}
            if kind == "KID_ACKNOWLEDGEMENT":
                entry["kid"] = self._mfi_kid_view(offer.get("kid") or {})
            elif kind == "CHATTELS_MORTGAGE":
                entry["items"] = [dict(i, estimated=_amount(i.get("estimatedValue")), counted=_amount(i.get("countedValue")))
                                  for i in terms.get("items") or []]
            elif kind == "GUARANTEE":
                entry.update(principal=_amount(terms.get("principal")), limit=_amount(terms.get("limit")),
                             guarantor_line=guarantors.get(document.get("guarantorId")))
            documents.append(entry)
        return documents

    @staticmethod
    def _mfi_kid_view(kid):
        """The KID's content, ready to print."""
        def rate(r):
            return "%s%% per %s" % (r.get("percent"), (r.get("per") or "").lower()) if r else ""
        limits = kid.get("amountLimits") or {}
        example = kid.get("example") or {}
        rows = [
            ("Lender", kid.get("institution")),
            ("Loan product", kid.get("productName")),
            ("Amounts", "%s to %s" % (_amount(limits.get("min")), _amount(limits.get("max"))) if limits else None),
            ("Terms", ", ".join("%s %ss" % (t.get("length"), (t.get("unit") or "").lower()) for t in kid.get("terms") or [])),
            ("Interest rate", (rate(kid.get("lowestRate")) + " to " if kid.get("lowestRate") else "") + rate(kid.get("interestRate") or {})),
            ("How interest is worked out", kid.get("interestMethod")),
            ("Rate type", kid.get("rateType")),
            ("Default interest", kid.get("defaultInterest")),
            ("Cap on charges", kid.get("cap")),
            ("Order payments are applied", kid.get("repaymentOrder")),
            ("Repaying early", kid.get("earlyRepayment")),
            ("When a loan is non-performing", kid.get("nonPerforming")),
            ("Credit reference bureau", kid.get("bureau")),
            ("How we collect", kid.get("collectionConduct")),
            ("Complaints", kid.get("complaints")),
        ]
        charges = [{"label": c.get("label") or c.get("name"), "taken": c.get("taken"),
                    "how_much": ("%s%% of the amount borrowed" % c["percentOfPrincipal"]) if c.get("percentOfPrincipal")
                    else ("By amount borrowed" if c.get("bands") else "%.2f" % _amount(c.get("amount")))}
                   for c in kid.get("charges") or []]
        totals = {k: _amount(v) for k, v in (example.get("totals") or {}).items()}
        return {"rows": [(label, value) for label, value in rows if value], "charges": charges,
                "example_amount": _amount((example.get("loan") or {}).get("amount")), "example_totals": totals,
                "example_apr": example.get("apr")}

    def action_mfi_lending_offer(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "mfi.lending.signed.copy", "view_mode": "form",
                "target": "new", "name": self.env._("Offer: record a signed copy"),
                "context": {"default_loan_id": self.id}}

    @api.model
    def _cron_mfi_lending_refresh(self):
        """Keep the copies of open applications up to date for lists and reports. Only with
        a service account: with token exchange (production) every call is made as the signed-in
        person, and a scheduled job has none (as for bulk sending, D-011); then the copy is
        refreshed after each action and by Refresh on the loan."""
        auth_mode = self.env["ir.config_parameter"].sudo().get_str("mfi_lending_api.auth_mode") or "static"
        if auth_mode == "token_exchange":
            return
        open_ = self.search([("mfi_lending_application_id", "!=", False),
                             ("mfi_lending_state", "in", ("DRAFT", "IN_APPROVAL", "APPROVED", "SIGNED"))], limit=200)
        for loan in open_:
            try:
                loan.action_mfi_lending_refresh()
            except UserError:
                continue


OPEN_LOAN_STATES = ("draft", "pending_information", "pending_approval", "approved", "active")


def _id_key(number):
    return "".join((number or "").split()).upper()


def check_one_guarantee(env, id_number, loan, name=""):
    """A person guarantees one borrower at a time: refused when the same ID number guarantees
    another borrower's open loan (Odoo's guarantor fields or the lending service's guarantors).
    The lending service checks it too (guaranteesAtOnce, guarantor_not_eligible)."""
    key = _id_key(id_number)
    if not key:
        return
    Loan = env["mfi.loan"].sudo()
    others = Loan.search([("state", "in", OPEN_LOAN_STATES), ("id", "!=", loan.id),
                          ("partner_id", "!=", loan.partner_id.id)])
    for other in others:
        numbers = {_id_key(other.guarantor_id_number)} | {_id_key(g.id_number) for g in other.guarantor_line_ids}
        if key in numbers:
            raise ValidationError(env._(
                "%(name)s already guarantees %(borrower)s's loan %(loan)s: a person guarantees one borrower "
                "at a time.", name=name or env._("This guarantor"), borrower=other.partner_id.name, loan=other.name))


class MfiLoanGuarantor(models.Model):
    _name = "mfi.loan.guarantor"
    _description = "Guarantor of a loan application"
    _order = "id"

    loan_id = fields.Many2one("mfi.loan", required=True, ondelete="cascade", index=True)
    lending_guarantor_id = fields.Char(readonly=True, copy=False, index=True)
    first_name = fields.Char(required=True)
    middle_name = fields.Char()
    last_name = fields.Char(required=True)
    id_type = fields.Selection(ID_TYPES, default="national_id", required=True)
    id_number = fields.Char("ID number", required=True, groups=PERSONAL_GROUPS)
    date_of_birth = fields.Date(required=True, groups=PERSONAL_GROUPS)
    phone = fields.Char(required=True, help="The guarantor's own phone: their consent code goes to it.")
    relationship = fields.Char()
    consent_to_checks = fields.Boolean("Agrees to checks", help="Recorded only when the guarantor has agreed.")
    verification = fields.Char("Register check", readonly=True, copy=False)
    consent_state = fields.Selection([("NOT_ASKED", "Not asked"), ("CODE_SENT", "Code sent"), ("GIVEN", "Given")],
                                     "Consent", readonly=True, copy=False, default="NOT_ASKED")
    consent_given_at = fields.Datetime(readonly=True, copy=False)
    status = fields.Selection([
        ("pending", "Not checked yet"), ("correction", "Correction needed"), ("failed", "Not verified"),
        ("verified", "Verified"), ("consent", "Consent given"),
    ], compute="_compute_status", help="The lending service's identity check, then the guarantor's consent by code.")

    @api.depends("verification", "consent_state")
    def _compute_status(self):
        for guarantor in self:
            outcome = (guarantor.verification or "").split(" ")[0]
            if guarantor.consent_state == "GIVEN":
                guarantor.status = "consent"
            elif outcome == "PASSED":
                guarantor.status = "verified"
            elif outcome == "CORRECTION_NEEDED":
                guarantor.status = "correction"
            elif outcome:
                guarantor.status = "failed"
            else:
                guarantor.status = "pending"

    @api.depends("first_name", "last_name")
    def _compute_display_name(self):
        for guarantor in self:
            guarantor.display_name = " ".join(filter(None, (guarantor.first_name, guarantor.last_name)))

    @api.constrains("id_number", "loan_id")
    def _check_one_guarantee(self):
        for g in self.sudo():
            check_one_guarantee(self.env, g.id_number, g.loan_id, g.display_name)

    def _values(self):
        g = self.sudo()
        return {"firstName": g.first_name, "middleName": g.middle_name, "lastName": g.last_name,
                "idType": g.id_type, "idNumber": g.id_number,
                "dateOfBirth": fields.Date.to_string(g.date_of_birth), "phone": g.phone,
                "relationship": g.relationship, "consentToChecks": g.consent_to_checks}

    def _mfi_push(self):
        for guarantor in self:
            result = _raise(Applications(self.env).add_guarantor(guarantor.loan_id.mfi_lending_application_id,
                                                                 guarantor._values()))
            guarantor.sudo().lending_guarantor_id = result["guarantor"]["id"]
            guarantor._mfi_note(result["guarantor"])

    def _mfi_note(self, data):
        if not data:
            return
        verification = data.get("verification") or {}
        consent = data.get("consent") or {}
        self.sudo().write({
            "verification": " ".join(filter(None, (verification.get("outcome"), verification.get("field")))) or False,
            "consent_state": consent.get("state") or "NOT_ASKED",
            "consent_given_at": fields.Datetime.to_datetime(
                (consent.get("givenAt") or "").replace("T", " ").replace("Z", "")[:19]) or False,
        })

    @api.model_create_multi
    def create(self, vals_list):
        guarantors = super().create(vals_list)
        guarantors.filtered(lambda g: g.loan_id.mfi_lending_application_id)._mfi_push()
        return guarantors

    def write(self, vals):
        result = super().write(vals)
        editable = {"first_name", "middle_name", "last_name", "id_type", "id_number", "date_of_birth", "phone",
                    "relationship"}
        if editable & vals.keys():
            for guarantor in self.filtered("lending_guarantor_id"):
                values = guarantor._values()
                patch = {key: values[key] for key in ("firstName", "middleName", "lastName", "idType", "idNumber",
                                                       "dateOfBirth", "phone", "relationship")}
                patch["idType"] = {"national_id": "NATIONAL_ID", "alien_id": "ALIEN_ID",
                                   "passport": "PASSPORT"}.get(patch["idType"], "NATIONAL_ID")
                result_ = _raise(Applications(self.env).update_guarantor(
                    guarantor.loan_id.mfi_lending_application_id, guarantor.lending_guarantor_id, patch))
                guarantor._mfi_note(result_["guarantor"])  # a corrected guarantor is checked again
        return result

    def unlink(self):
        for guarantor in self.filtered("lending_guarantor_id"):
            _raise(Applications(self.env).remove_guarantor(guarantor.loan_id.mfi_lending_application_id,
                                                           guarantor.lending_guarantor_id))
        return super().unlink()

    def action_send_consent_code(self):
        self.ensure_one()
        result = _raise(Applications(self.env).send_consent_code(self.loan_id.mfi_lending_application_id,
                                                                 self.lending_guarantor_id))
        self.sudo().consent_state = "CODE_SENT"
        return {"type": "ir.actions.act_window", "res_model": "mfi.lending.consent", "view_mode": "form",
                "target": "new", "name": self.env._("Guarantor's consent code"),
                "context": {"default_guarantor_id": self.id, "sent": result.get("sent")}}


class MfiLoanChattel(models.Model):
    """The loan's security items: chattels for loans decided in Odoo, any collateral type
    for one decided in the lending service."""
    _inherit = "mfi.loan.chattel"

    kind = fields.Selection(COLLATERAL_TYPES, "Type", default="CHATTELS", required=True)
    counted_value = fields.Monetary("Counted value", readonly=True, copy=False,
                                    help="What the lending service counts towards the security.")
    kept_at = fields.Char("Kept at")
    owner_guarantor_id = fields.Many2one("mfi.loan.guarantor", "Owned by guarantor",
                                         domain="[('loan_id', '=', loan_id)]",
                                         help="Empty: the borrower owns it.")
    lending_item_id = fields.Char(readonly=True, copy=False, index=True)

    def _values(self):
        return {"type": self.kind, "description": self.description, "quantity": int(self.quantity or 1),
                "estimatedValue": self.value, "keptAt": self.kept_at,
                "ownerKind": "GUARANTOR" if self.owner_guarantor_id else "BORROWER",
                "guarantorId": self.owner_guarantor_id.lending_guarantor_id or None}

    def _mfi_push(self):
        for item in self:
            result = _raise(Applications(self.env).add_collateral(item.loan_id.mfi_lending_application_id,
                                                                  item._values()))
            item.sudo().with_context(mfi_lending_sync=True).write({
                "lending_item_id": result["item"]["id"],
                "counted_value": _amount(result["item"].get("countedValue"))})

    @api.model_create_multi
    def create(self, vals_list):
        items = super().create(vals_list)
        items.filtered(lambda i: i.loan_id.mfi_lending_application_id)._mfi_push()
        return items

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get("mfi_lending_sync") and {"description", "quantity", "value", "kept_at"} & vals.keys():
            for item in self.filtered("lending_item_id"):
                patch = {k: v for k, v in item._values().items() if k in ("description", "quantity", "keptAt")}
                patch["estimatedValue"] = item.value
                _raise(Applications(self.env).update_collateral(item.loan_id.mfi_lending_application_id,
                                                                item.lending_item_id, patch))
        return result

    def unlink(self):
        for item in self.filtered("lending_item_id"):
            _raise(Applications(self.env).remove_collateral(item.loan_id.mfi_lending_application_id,
                                                            item.lending_item_id))
        return super().unlink()


class MfiClientDocument(models.Model):
    _inherit = "mfi.client.document"

    mfi_collateral_id = fields.Many2one("mfi.loan.chattel", "Evidence for",
                                        domain="[('loan_id', '=', loan_id)]",
                                        help="Collateral this document is evidence for (photo, logbook, valuation).")
