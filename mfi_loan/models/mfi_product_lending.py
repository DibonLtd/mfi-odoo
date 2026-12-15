"""A loan type linked to the lending service's product (contract draft.9, D-030).

Odoo's loan type (mfi.product) stays what loans, fees and accounting use; linked by
the lending service's product id, it shows that product's versions, and its terms
are drafted, validated, previewed, approved and activated in the lending service
(the Product versions screen, static/src/lending_desk). Odoo keeps a short copy for
the form and reports (current version, state, limits, rate), refreshed on each read.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.lending_products import Products
from . import rules
from .crm_lead import lending_used
from .rules import TERMS


def _amount(money):
    try:
        return float((money or {}).get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0


UNITS = {"DAY": ("day", "days"), "WEEK": ("week", "weeks"), "MONTH": ("month", "months")}


class MfiProductTerm(models.Model):
    """A term and repayment frequency the loan type's active version offers (term.allowed x
    repaymentFrequency.allowed), read from the lending service: what a loan may choose."""
    _name = "mfi.product.term"
    _description = "Term offered by a loan type"
    _order = "product_id, unit_order, length, frequency"

    product_id = fields.Many2one("mfi.product", required=True, ondelete="cascade", index=True)
    length = fields.Integer(required=True)
    unit = fields.Selection([("DAY", "Days"), ("WEEK", "Weeks"), ("MONTH", "Months")], required=True)
    unit_order = fields.Integer(compute="_compute_unit_order", store=True)
    frequency = fields.Selection([("DAILY", "Daily"), ("WEEKLY", "Weekly"), ("MONTHLY", "Monthly"),
                                  ("AT_MATURITY", "At maturity")], required=True)

    @api.depends("unit")
    def _compute_unit_order(self):
        for term in self:
            term.unit_order = list(UNITS).index(term.unit) if term.unit in UNITS else 9

    @api.depends("length", "unit", "frequency")
    def _compute_display_name(self):
        labels = dict(self._fields["frequency"].selection)
        for term in self:
            one, many = UNITS.get(term.unit, (term.unit, term.unit))
            term.display_name = self.env._("%(length)s %(unit)s, repaid %(frequency)s",
                                           length=term.length, unit=one if term.length == 1 else many,
                                           frequency=(labels.get(term.frequency) or "").lower())


class MfiProduct(models.Model):
    _inherit = "mfi.product"

    mfi_lending_product_id = fields.Char("Lending service product", readonly=True, copy=False, index=True)
    mfi_lending_version_id = fields.Char("Current version id", readonly=True, copy=False)
    mfi_lending_version = fields.Integer("Current version", readonly=True, copy=False)
    mfi_lending_version_state = fields.Char("Version state", readonly=True, copy=False)
    mfi_lending_in_progress = fields.Char("Version in progress", readonly=True, copy=False,
                                          help="A version being drafted or approved, if any.")
    mfi_lending_rate = fields.Char("Interest rate", readonly=True, copy=False)
    mfi_lending_documents = fields.Char(
        "Documents checklist", readonly=True, copy=False,
        help="The document types the active version asks for, comma separated: the ones the lending "
             "service accepts on an application, with collateral evidence.")
    mfi_lending_synced_at = fields.Datetime("Read from the lending service", readonly=True, copy=False)
    mfi_lending_status = fields.Selection([
        ("ACTIVE", "Active"), ("SCHEDULED", "Scheduled"), ("APPROVED", "Approved"), ("SUBMITTED", "Awaiting approval"),
        ("DRAFT", "Draft"), ("DECLINED", "Declined"), ("FAILED", "Failed"), ("none", "Not in lending service"),
    ], "Status", compute="_compute_mfi_lending_status", store=True,
        help="Active: new loans may use it. Otherwise the furthest a version has got: scheduled or approved "
        "(waiting for CBK's letter or its date), awaiting approval, or still a draft.")
    mfi_active_version = fields.Char("Active version", compute="_compute_mfi_active_version",
                                     help="The version new loans use, when one is active.")
    mfi_term_ids = fields.One2many("mfi.product.term", "product_id", "Terms offered", readonly=True,
                                   help="From the active version in the lending service.")
    mfi_offered = fields.Boolean("Offered", compute="_compute_mfi_offered", search="_search_mfi_offered",
                                 help="New loans may use it: its current version is ACTIVE in the lending "
                                 "service (every active loan type while the lending service is off).")

    @api.depends("mfi_lending_version", "mfi_lending_version_state")
    def _compute_mfi_active_version(self):
        for loan_type in self:
            active = loan_type.mfi_lending_version_state == "ACTIVE" and loan_type.mfi_lending_version
            loan_type.mfi_active_version = f"v{loan_type.mfi_lending_version}" if active else False

    @api.depends("mfi_lending_product_id", "mfi_lending_version_state", "mfi_lending_in_progress")
    def _compute_mfi_lending_status(self):
        for loan_type in self:
            if loan_type.mfi_lending_version_state == "ACTIVE":
                loan_type.mfi_lending_status = "ACTIVE"
            elif not loan_type.mfi_lending_product_id:
                loan_type.mfi_lending_status = "none"
            else:
                word = (loan_type.mfi_lending_in_progress or "").split(" ")[-1].upper()
                state = word or loan_type.mfi_lending_version_state or "DRAFT"
                known = dict(self._fields["mfi_lending_status"].selection)
                loan_type.mfi_lending_status = state if state in known else "DRAFT"

    def _compute_mfi_offered(self):
        used = lending_used(self.env)
        for loan_type in self:
            loan_type.mfi_offered = loan_type.active and (
                not used or loan_type.mfi_lending_version_state == "ACTIVE")

    def _search_mfi_offered(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            return NotImplemented
        domain = [("active", "=", True)]
        if lending_used(self.env):
            domain.append(("mfi_lending_version_state", "=", "ACTIVE"))
        offered = self.with_context(active_test=False)._search(domain)
        positive = (operator == "=") == value
        return [("id", "in" if positive else "not in", offered)]

    _mfi_lending_product_unique = models.Constraint(
        "unique(mfi_lending_product_id)", "Another loan type is linked to this lending service product.")

    def _note_summary(self, summary):
        """A product summary (listProducts) or product (getProduct), as the loan type's copy."""
        current = summary.get("currentVersion") or {}
        in_progress = summary.get("versionInProgress") or {}
        limits = current.get("amountLimits") or {}
        rate = current.get("interestRate") or {}
        values = {
            "mfi_lending_product_id": summary["id"],
            "mfi_lending_version_id": current.get("id") or False,
            "mfi_lending_version": current.get("version") or 0,
            "mfi_lending_version_state": current.get("state") or False,
            "mfi_lending_in_progress": (f"v{in_progress.get('version')} {in_progress.get('state', '')}".strip()
                                        if in_progress else False),
            "mfi_lending_rate": f"{rate['percent']}% per {rate.get('per', '').lower()}" if rate.get("percent") else False,
            "mfi_lending_synced_at": fields.Datetime.now(),
        }
        if limits.get("min"):
            values["min_amount"] = _amount(limits["min"])
        if limits.get("max"):
            values["max_amount"] = _amount(limits["max"])
        if rate.get("per") == "DAY" and rate.get("percent"):
            values["daily_rate"] = float(rate["percent"]) / 100
        self.sudo().write(values)

    def action_mfi_lending_load(self):
        """Link each lending service product to a loan type (same id, else same name), or
        add the loan type. A list header button: called on the list's records."""
        self = self.browse()
        # The lending service decides which products exist: whoever may draft them may link
        # them here, though adding a loan type is otherwise an administrator's change.
        rules.check(self.env, "product.draft")
        result = Products(self.env).list()
        if not result.get("ok"):
            raise UserError(result["error"]["message"])
        linked = added = 0
        for summary in result["page"].get("items") or []:
            loan_type = self.with_context(active_test=False).search(
                [("mfi_lending_product_id", "=", summary["id"])], limit=1) or self.with_context(
                active_test=False).search([("name", "=ilike", summary["name"]),
                                           ("mfi_lending_product_id", "=", False)], limit=1)
            if loan_type:
                linked += 1
            else:
                loan_type = self.sudo().create({"name": summary["name"]})
                added += 1
            loan_type._note_summary(summary)
            loan_type._sync_terms()
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            "message": self.env._("%(linked)s loan types linked, %(added)s added from the lending service.",
                                  linked=linked, added=added)}}

    def action_mfi_lending_create(self):
        """Start this loan type as a product in the lending service: a first draft version
        from its limits and rate, completed and approved there."""
        self.ensure_one()
        if self.mfi_lending_product_id:
            return self.action_mfi_lending_versions()
        terms = {
            "amountLimits": {"min": {"amount": f"{self.min_amount:.2f}", "currency": "KES"},
                             "max": {"amount": f"{self.max_amount:.2f}", "currency": "KES"}},
            "term": {"allowed": [{"length": days, "unit": "DAY"} for days in sorted(set(TERMS.values()))]},
            "repaymentFrequency": {"allowed": ["DAILY"]},
            "interestRate": {"percent": f"{self.daily_rate * 100:g}", "per": "DAY"},
            "defaultInterest": {"rate": {"percent": f"{self.penalty_rate * 100:g}", "per": "DAY"}},
            # Usual values for the required terms; staff change them on the draft before submitting.
            "defaultPeriod": {"daysPastDue": 30},
            "holidayRule": "NEXT_WORKING_DAY",
            "roundingDecimals": 2,
        }
        result = Products(self.env).new_version(product_name=self.name, terms=terms)
        if not result.get("ok"):
            raise UserError(result["error"]["message"])
        version = result["version"]
        self.sudo().write({"mfi_lending_product_id": version["productId"],
                           "mfi_lending_in_progress": f"v{version.get('version')} {version.get('state')}",
                           "mfi_lending_synced_at": fields.Datetime.now()})
        return self.action_mfi_lending_versions(version["id"])

    @api.model
    def _cron_mfi_lending_refresh_products(self):
        """Keep the loan types' state, active version and terms current, so a version approved to the
        end is picked up without anyone opening it. Only with a service account: with token exchange
        every call is made as the signed-in person and a scheduled job has none (as for the clients'
        status); then opening a loan type or Load products refreshes it."""
        auth_mode = self.env["ir.config_parameter"].sudo().get_str("mfi_lending_api.auth_mode") or "static"
        if auth_mode == "token_exchange" or not self.env["ir.config_parameter"].sudo().get_bool(
                "mfi_lending_api.enabled"):
            return
        linked = self.sudo().with_context(active_test=False).search([("mfi_lending_product_id", "!=", False)])
        for loan_type in linked:
            result = Products(self.sudo().env).product(loan_type.mfi_lending_product_id)
            if result.get("ok"):
                loan_type._note_product(result["product"])

    def action_mfi_lending_refresh(self):
        for loan_type in self.filtered("mfi_lending_product_id"):
            result = Products(self.env).product(loan_type.mfi_lending_product_id)
            if not result.get("ok"):
                raise UserError(result["error"]["message"])
            loan_type._note_product(result["product"])
        return True

    def _note_product(self, product):
        """A product as read (getProduct): its current version and the one in progress, as the copy."""
        in_progress = next((v for v in product.get("versions") or []
                            if v.get("state") in ("DRAFT", "SUBMITTED", "APPROVED", "SCHEDULED")), None)
        self._note_summary(dict(product, versionInProgress=in_progress))
        self._sync_terms()

    def _sync_terms(self):
        """The terms and frequencies the active version offers, as the loan's choices. A failure to
        read keeps the last ones: the quote and the application are checked by the service anyway."""
        for loan_type in self.filtered(lambda t: t.mfi_lending_version_state == "ACTIVE" and t.mfi_lending_version_id):
            result = Products(self.env).version(loan_type.mfi_lending_version_id)
            if not result.get("ok"):
                continue
            terms = (result["version"].get("terms") or {})
            allowed = (terms.get("term") or {}).get("allowed") or []
            frequencies = (terms.get("repaymentFrequency") or {}).get("allowed") or []
            checklist = ",".join(terms.get("documents") or [])
            if loan_type.mfi_lending_documents != checklist:
                loan_type.sudo().mfi_lending_documents = checklist
            wanted = {(t.get("length"), t.get("unit"), f) for t in allowed for f in frequencies
                      if t.get("length") and t.get("unit") in UNITS}
            have = {(t.length, t.unit, t.frequency): t for t in loan_type.sudo().mfi_term_ids}
            (loan_type.sudo().mfi_term_ids.filtered(
                lambda t: (t.length, t.unit, t.frequency) not in wanted)).unlink()
            self.env["mfi.product.term"].sudo().create([
                {"product_id": loan_type.id, "length": length, "unit": unit, "frequency": frequency}
                for length, unit, frequency in sorted(wanted - set(have))])

    def action_mfi_lending_versions(self, version_id=None):
        """The Product versions screen: versions, terms, validate, preview, approval, activation."""
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "mfi_loan.lending_product",
                "name": self.env._("Product: %s", self.name),
                "params": {"productId": self.mfi_lending_product_id, "loanTypeId": self.id,
                           "versionId": version_id or False}}
