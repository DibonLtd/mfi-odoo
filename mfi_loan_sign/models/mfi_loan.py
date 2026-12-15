from odoo import api, fields, models
from odoo.exceptions import UserError

SIGNING = [("manual", "Print and sign by hand"), ("odoo_sign", "Odoo Sign (online)")]


class MfiLoan(models.Model):
    _inherit = "mfi.loan"

    mfi_signing = fields.Selection(SIGNING, "Agreement signing", default="manual", required=True,
                                   help="How the borrower signs the approved agreement. By hand is the default.")
    mfi_sign_request_id = fields.Many2one("sign.request", "E-signature request", readonly=True, copy=False)
    mfi_sign_state = fields.Selection(related="mfi_sign_request_id.state", string="E-signature")

    def action_mfi_send_for_signature(self):
        """The approved agreement, from the offer, emailed to the borrower to sign in Odoo Sign."""
        self.ensure_one()
        if not self.partner_id.email:
            raise UserError(self.env._("The client needs an email address to sign online."))
        self.action_mfi_offer_agreement()  # reads the offer and keeps it for the print
        report = self.env.ref("mfi_loan.action_report_mfi_offer_agreement")
        pdf, _type = self.env["ir.actions.report"]._render_qweb_pdf(report, self.ids)
        Template = self.env["sign.template"].sudo()
        created = Template.create_from_attachment_data(
            [{"name": f"Loan agreement - {self.name}.pdf", "raw": pdf}], active=False, is_one_time_request=True)
        template = Template.browse(created["id"])
        role = self.env.ref("sign.sign_item_role_default")
        pages = template.document_ids[:1].num_pages if "num_pages" in template.document_ids._fields else 1
        self.env["sign.item"].sudo().create({
            "document_id": template.document_ids[:1].id,
            "type_id": self.env.ref("sign.sign_item_type_signature").id,
            "responsible_id": role.id,
            "page": pages or 1, "posX": 0.06, "posY": 0.82, "width": 0.25, "height": 0.06,
        })
        # Officers act on the loan, not in the Sign app: the request is made for them (the button is
        # only on loans they can act on).
        request = self.env["sign.request"].sudo().create({
            "template_id": template.id,
            "reference": f"Loan agreement - {self.name}",
            "reference_doc": f"{self._name},{self.id}",
            "request_item_ids": [(0, 0, {"partner_id": self.partner_id.id, "role_id": role.id})],
        })
        self.sudo().mfi_sign_request_id = request
        self.message_post(body=self.env._("Agreement sent to %s to sign with Odoo Sign.", self.partner_id.name))
        return True

    @api.model
    def _mfi_signed_agreement(self, loan):
        """The signed PDF of a completed e-signature, for Record signed copy: (name, bytes) or None."""
        request = loan.mfi_sign_request_id
        if not request or request.state != "signed":
            return None
        document = request.sudo()._get_completed_documents()[:1]
        if not document:
            return None
        return f"{loan.name}-signed.pdf", document.file


class MfiLendingSignedCopy(models.TransientModel):
    _inherit = "mfi.lending.signed.copy"

    @api.model
    def default_get(self, fields_list):
        """Signed online: the signed PDF is already attached; the officer still confirms it."""
        values = super().default_get(fields_list)
        loan = self.env["mfi.loan"].browse(values.get("loan_id") or self.env.context.get("default_loan_id"))
        signed = loan and self.env["mfi.loan"]._mfi_signed_agreement(loan)
        if signed and values.get("kind", "LOAN_AGREEMENT") == "LOAN_AGREEMENT":
            values["scan_name"], values["scan"] = signed
        return values
