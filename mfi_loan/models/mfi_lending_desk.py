"""The products and applications screens' one door to the server (contract draft.9).

The screens (static/src/lending_desk) call ``products`` or ``applications`` with a
command and its parameters; only the commands listed here are accepted. The work is
in services/lending_products.py and services/lending_applications.py.
"""

import base64

from odoo import api, models
from odoo.exceptions import UserError

from ..services.lending_applications import Applications
from ..services.lending_approvals import Approvals
from ..services.lending_products import Products

PRODUCT_COMMANDS = ("list", "product", "version", "kid", "new_version", "update_terms", "discard", "validate",
                    "preview", "submit", "upload_cbk_letter", "record_cbk_approval", "schedule")
APPLICATION_COMMANDS = ("list", "get", "quote", "application_quote", "offer", "create", "update", "add_guarantor",
                        "update_guarantor", "remove_guarantor", "send_consent_code", "confirm_consent",
                        "add_collateral", "update_collateral", "remove_collateral", "upload_document", "submit",
                        "withdraw", "record_signed_document")


APPROVAL_COMMANDS = ("tasks", "request", "decide", "reopen")


def decode(data):
    return base64.b64decode(data or b"", validate=True)


class MfiLendingDesk(models.AbstractModel):
    _name = "mfi.lending.desk"
    _description = "Products and applications in the lending service"

    @api.model
    def products(self, command, params=None):
        if command not in PRODUCT_COMMANDS:
            raise UserError(self.env._("Unknown command."))
        params = dict(params or {})
        if "data" in params:
            params["content"] = decode(params.pop("data"))
        result = getattr(Products(self.env), command)(**params)
        if command == "product" and result.get("ok") and result.get("product", {}).get("id"):
            # Opening a product keeps its loan type's copy (state in the Loan types list) current.
            loan_type = self.env["mfi.product"].sudo().with_context(active_test=False).search(
                [("mfi_lending_product_id", "=", result["product"]["id"])], limit=1)
            loan_type._note_product(result["product"])
        return result

    @api.model
    def applications(self, command, params=None):
        if command not in APPLICATION_COMMANDS:
            raise UserError(self.env._("Unknown command."))
        params = dict(params or {})
        if "data" in params:
            params["content"] = decode(params.pop("data"))
        if command == "create":
            params["partner"] = self.env["res.partner"].browse(int(params.pop("partnerId"))).exists()
            if not params["partner"]:
                raise UserError(self.env._("Choose the client."))
        return getattr(Applications(self.env), command)(**params)

    @api.model
    def approvals(self, command, params=None):
        if command not in APPROVAL_COMMANDS:
            raise UserError(self.env._("Unknown command."))
        return getattr(Approvals(self.env), command)(**dict(params or {}))

    @api.model
    def product_of_version(self, version_id):
        """For a product version's approval request: the product screen to open."""
        result = Products(self.env).version(version_id)
        if not result.get("ok"):
            return result
        loan_type = self.env["mfi.product"].search([("mfi_lending_product_id", "=", result["version"]["productId"])],
                                                   limit=1)
        return {"ok": True, "productId": result["version"]["productId"], "loanTypeId": loan_type.id or False}

