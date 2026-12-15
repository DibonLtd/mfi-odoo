"""Small steps of a loan application in the lending service (D-030): a guarantor's
consent code, withdrawing, and recording a signed copy of the offer."""

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.mfi_loan_lending import ID_TYPES, _raise
from ..services.lending_applications import Applications

SIGNED_KINDS = [("LOAN_AGREEMENT", "Loan agreement"), ("KID_ACKNOWLEDGEMENT", "KID acknowledgement"),
                ("CHATTELS_MORTGAGE", "Chattels mortgage"), ("GUARANTEE", "Guarantee")]


class MfiLendingConsent(models.TransientModel):
    _name = "mfi.lending.consent"
    _description = "Guarantor's consent code"

    guarantor_id = fields.Many2one("mfi.loan.guarantor", required=True, readonly=True)
    code = fields.Char("Code the guarantor reads out", size=6)

    def action_confirm(self):
        self.ensure_one()
        guarantor = self.guarantor_id
        result = _raise(Applications(self.env).confirm_consent(
            guarantor.loan_id.mfi_lending_application_id, guarantor.lending_guarantor_id, self.code))
        guarantor._mfi_note(result["guarantor"])
        guarantor.loan_id.message_post(body=self.env._("%s gave consent to guarantee, by code.", guarantor.display_name))
        return {"type": "ir.actions.act_window_close"}

    def action_resend(self):
        self.ensure_one()
        self.guarantor_id.action_send_consent_code()
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "target": "new"}


class MfiLendingGuarantorAdd(models.TransientModel):
    """Add a guarantor in one go: their details are checked by the lending service (identity
    register), then the consent code goes to their phone. The loan's list shows the result."""
    _name = "mfi.lending.guarantor.add"
    _description = "Add and verify a guarantor"

    loan_id = fields.Many2one("mfi.loan", required=True, readonly=True)
    first_name = fields.Char(required=True)
    middle_name = fields.Char()
    last_name = fields.Char(required=True)
    id_type = fields.Selection(ID_TYPES, default="national_id", required=True)
    id_number = fields.Char("ID number", required=True)
    date_of_birth = fields.Date(required=True)
    phone = fields.Char(required=True, help="The guarantor's own phone, never the borrower's: the consent code goes to it.")
    relationship = fields.Char(required=True, help="To the borrower.")
    consent_to_checks = fields.Boolean("The guarantor agrees to the identity checks")
    result = fields.Text(readonly=True)

    def action_verify(self):
        self.ensure_one()
        if not self.consent_to_checks:
            raise UserError(self.env._("The guarantor must agree to the identity checks first."))
        loan = self.loan_id
        if not loan.mfi_lending_application_id:
            loan.action_mfi_lending_create()  # the guarantor is checked on the application
        guarantor = self.env["mfi.loan.guarantor"].create({
            "loan_id": loan.id, "first_name": self.first_name, "middle_name": self.middle_name,
            "last_name": self.last_name, "id_type": self.id_type, "id_number": self.id_number,
            "date_of_birth": self.date_of_birth, "phone": self.phone, "relationship": self.relationship,
            "consent_to_checks": True,
        })
        loan.message_post(body=self.env._("Guarantor %(name)s added: %(status)s.", name=guarantor.display_name,
                                          status=dict(guarantor._fields["status"].selection)[guarantor.status]))
        if guarantor.status == "verified":
            return guarantor.action_send_consent_code()
        self.result = self.env._(
            "%(name)s was added but is not verified yet (%(check)s). Correct the details on the loan's list, "
            "or remove them and add another guarantor.", name=guarantor.display_name,
            check=guarantor.verification or self.env._("no answer from the identity check"))
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "target": "new", "name": self.env._("Add a guarantor")}


class MfiLendingWithdraw(models.TransientModel):
    _name = "mfi.lending.withdraw"
    _description = "Withdraw a loan application"

    loan_id = fields.Many2one("mfi.loan", required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_withdraw(self):
        self.ensure_one()
        result = _raise(Applications(self.env).withdraw(self.loan_id.mfi_lending_application_id, self.reason))
        self.loan_id._mfi_note_application(result["application"])
        self.loan_id.message_post(body=self.env._("Withdrawn in the lending service: %s", self.reason))
        return {"type": "ir.actions.act_window_close"}


class MfiLendingSignedCopy(models.TransientModel):
    _name = "mfi.lending.signed.copy"
    _description = "Record a signed copy of the offer"

    loan_id = fields.Many2one("mfi.loan", required=True, readonly=True)
    terms_code = fields.Char("Terms code (as printed)", required=True)
    offer_summary = fields.Text("The offer", readonly=True)
    kind = fields.Selection(SIGNED_KINDS, "Document", required=True, default="LOAN_AGREEMENT")
    guarantor_id = fields.Many2one("mfi.loan.guarantor", domain="[('loan_id', '=', loan_id)]",
                                   help="For a guarantee: whose.")
    signed_on = fields.Date(required=True, default=fields.Date.context_today)
    # The signers, as written on the copy (contract SignerRole)
    borrower_name = fields.Char("Borrower signed as", help="The borrower's name as written on the copy.")
    officer_name = fields.Char("Loan officer signed as", default=lambda self: self.env.user.name)
    legal_name = fields.Char("Legal representative", help="Only when one signed, e.g. on a chattels mortgage.")
    legal_capacity = fields.Char("Their firm or title")
    officer_attests = fields.Boolean("I saw the signatures on this copy")
    scan = fields.Binary("Scan of the signed copy", required=True)
    scan_name = fields.Char()

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        loan = self.env["mfi.loan"].browse(values.get("loan_id") or self.env.context.get("default_loan_id"))
        values.setdefault("borrower_name", loan.partner_id.name)
        if loan.mfi_lending_application_id:
            offer = Applications(self.env).offer(loan.mfi_lending_application_id)
            if offer.get("ok"):
                data = offer["offer"]
                values["terms_code"] = data.get("termsCode")
                lines = [f"{d.get('kind')}" + (" (signed)" if d.get("signedCopy") else "") for d in data.get("documents") or []]
                values["offer_summary"] = self.env._("Valid until %(until)s. To sign: %(docs)s.",
                                                     until=(data.get("expiresAt") or "")[:10], docs=", ".join(lines))
        return values

    def action_record(self):
        self.ensure_one()
        if not self.officer_attests:
            raise UserError(self.env._("Confirm that you saw the signatures on the copy."))
        content = bytes(self.scan)  # Odoo 20: a file field's value is the file itself (BinaryBytes)
        mimetype = self.scan.mimetype
        signers = []
        if self.kind == "GUARANTEE":
            if not self.guarantor_id:
                raise UserError(self.env._("Choose whose guarantee this is."))
            signers.append({"role": "GUARANTOR", "name": self.guarantor_id.display_name,
                            "guarantorId": self.guarantor_id.lending_guarantor_id})
        elif self.borrower_name:
            signers.append({"role": "BORROWER", "name": self.borrower_name.strip()})
        if self.officer_name:
            signers.append({"role": "LOAN_OFFICER", "name": self.officer_name.strip()})
        if self.legal_name:
            signers.append({"role": "LEGAL_REPRESENTATIVE", "name": self.legal_name.strip(),
                            "capacity": (self.legal_capacity or "").strip() or None})
        values = {"kind": self.kind, "guarantorId": self.guarantor_id.lending_guarantor_id or None,
                  "termsCode": self.terms_code, "signedOn": fields.Date.to_string(self.signed_on),
                  "signers": signers, "officerAttests": True}
        _raise(Applications(self.env).record_signed_document(self.loan_id.mfi_lending_application_id, values,
                                                             content, mimetype))
        self.loan_id.message_post(body=self.env._("Signed copy recorded: %s.", dict(SIGNED_KINDS)[self.kind]),
                                  attachments=[(self.scan_name or f"{self.kind.lower()}.pdf", content)])
        self.loan_id.action_mfi_lending_refresh()
        return {"type": "ir.actions.act_window_close"}
