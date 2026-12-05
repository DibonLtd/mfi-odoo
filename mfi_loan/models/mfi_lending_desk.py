"""The products and applications screens' one door to the server (contract draft.9).

The screens (static/src/lending_desk) call ``products`` or ``applications`` with a
command and its parameters; only the commands listed here are accepted. The work is
in services/lending_products.py and services/lending_applications.py.
"""

import base64

from odoo import api, models
from odoo.exceptions import UserError

from ..services.lending_applications import Applications
from ..services.lending_products import Products

PRODUCT_COMMANDS = ("list", "product", "version", "kid", "new_version", "update_terms", "discard", "validate",
                    "preview", "submit", "upload_cbk_letter", "record_cbk_approval", "schedule")
APPLICATION_COMMANDS = ("list", "get", "quote", "application_quote", "offer", "create", "update", "add_guarantor",
                        "update_guarantor", "remove_guarantor", "send_consent_code", "confirm_consent",
                        "add_collateral", "update_collateral", "remove_collateral", "upload_document", "submit",
                        "withdraw", "record_signed_document")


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
        return getattr(Products(self.env), command)(**params)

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
    def lending_clients(self, search=""):
        """Odoo clients that are in the lending service, for the New application screen."""
        domain = [("is_mfi_client", "=", True), ("mfi_lending_client_id", "!=", False)]
        if search:
            domain += ["|", ("name", "ilike", search), ("mfi_client_no", "ilike", search)]
        clients = self.env["res.partner"].search(domain, limit=20, order="name")
        return [{"id": c.id, "name": c.name, "clientNo": c.mfi_client_no} for c in clients]
