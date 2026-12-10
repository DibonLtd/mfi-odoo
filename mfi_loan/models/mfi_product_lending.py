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
from .rules import TERMS


def _amount(money):
    try:
        return float((money or {}).get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0


class MfiProduct(models.Model):
    _inherit = "mfi.product"

    mfi_lending_product_id = fields.Char("Lending service product", readonly=True, copy=False, index=True)
    mfi_lending_version_id = fields.Char("Current version id", readonly=True, copy=False)
    mfi_lending_version = fields.Integer("Current version", readonly=True, copy=False)
    mfi_lending_version_state = fields.Char("Version state", readonly=True, copy=False)
    mfi_lending_in_progress = fields.Char("Version in progress", readonly=True, copy=False,
                                          help="A version being drafted or approved, if any.")
    mfi_lending_rate = fields.Char("Interest rate (lending service)", readonly=True, copy=False)
    mfi_lending_synced_at = fields.Datetime("Read from the lending service", readonly=True, copy=False)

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

    def action_mfi_lending_refresh(self):
        for loan_type in self.filtered("mfi_lending_product_id"):
            result = Products(self.env).product(loan_type.mfi_lending_product_id)
            if not result.get("ok"):
                raise UserError(result["error"]["message"])
            product = result["product"]
            in_progress = next((v for v in product.get("versions") or []
                                if v.get("state") in ("DRAFT", "SUBMITTED", "APPROVED", "SCHEDULED")), None)
            loan_type._note_summary(dict(product, versionInProgress=in_progress))
        return True

    def action_mfi_lending_versions(self, version_id=None):
        """The Product versions screen: versions, terms, validate, preview, approval, activation."""
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "mfi_loan.lending_product",
                "name": self.env._("Product: %s", self.name),
                "params": {"productId": self.mfi_lending_product_id, "loanTypeId": self.id,
                           "versionId": version_id or False}}
