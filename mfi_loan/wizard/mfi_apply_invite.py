"""Send application link: a member of staff invites a customer to fill in their own
application, by email (the default), SMS or WhatsApp. From the CRM menu the
opportunity is made at once, the sender as its salesperson and "Application link"
as its source, so it is theirs; from an opportunity, that one is used. The
customer's answers then fill the onboarding form (crm_lead._mfi_client_defaults)."""

from odoo import fields, models
from odoo.exceptions import UserError

from ..models import rules
from ..models.crm_lead_apply import CHANNELS


class MfiApplyInvite(models.TransientModel):
    _name = "mfi.apply.invite"
    _description = "Send a customer an application link"

    lead_id = fields.Many2one("crm.lead", "Opportunity", readonly=True)
    name = fields.Char("Customer's name", required=True)
    channel = fields.Selection(CHANNELS, "Send by", required=True, default="email")
    phone = fields.Char("Mobile number", help="For SMS and WhatsApp.")
    email = fields.Char(help="For email.")
    amount = fields.Float("Amount they asked for (KES)")

    def action_send(self):
        self.ensure_one()
        rules.check(self.env, "clients.write")
        email = (self.email or "").strip()
        if self.channel == "email" and not email:
            raise UserError(self.env._("Enter the customer's email, or choose SMS or WhatsApp."))
        if self.channel in ("sms", "whatsapp") and not rules.kenyan_msisdn(self.phone):
            raise UserError(self.env._("Enter the customer's Kenyan mobile number, or choose email."))
        lead = self.lead_id
        if lead:
            lead.write({"phone": self.phone or lead.phone, "email_from": email or lead.email_from})
        else:
            lead = self.env["crm.lead"].create({
                "name": self.env._("Application: %s", self.name),
                "type": "opportunity",
                "contact_name": self.name,
                "phone": self.phone,
                "email_from": email or False,
                "expected_revenue": self.amount,
                "user_id": self.env.uid,  # the sender: the opportunity is theirs
                "mfi_lead_generator_id": self.env.uid,  # and the lead counts for them (performance)
                "source_id": self.env.ref("mfi_loan.utm_source_application_link").id,
            })
        return lead._mfi_apply_send(self.channel)
