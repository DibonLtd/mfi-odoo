from odoo import models


class SignRequest(models.Model):
    _inherit = "sign.request"

    def _sign(self):
        """Signed by the client (as the client, so the lending service can't be called here): tell the
        loan's officer to record the signed copy, which then comes with the signed PDF."""
        result = super()._sign()
        for request in self:
            loan = request.reference_doc
            if loan and loan._name == "mfi.loan" and loan.mfi_sign_request_id == request:
                loan = loan.sudo()
                loan.message_post(body=self.env._(
                    "The client signed the agreement online. Press Record signed copy to send it to the "
                    "lending service."))
                loan.activity_schedule("mail.mail_activity_data_todo", user_id=loan.create_uid.id,
                                       summary=self.env._("Record the signed agreement"))
        return result
