"""The application link: a customer fills in their own details before onboarding.

A member of staff sends the link (Send application link, from the CRM menu or an
opportunity) by email (the default), SMS or WhatsApp; it is also posted in the
chatter for sharing another way. It is good for one submission and 7 days, so it is not an open
form anyone can fill or spam. What they enter lands on the opportunity, and Onboard
client fills the new client from it (crm_lead._mfi_client_defaults): the officer
checks it against the original documents and goes on.

No documents and no consent on the client from here: ID copies go to the lending
service during onboarding, and the consent to checks is recorded by the officer with
the client (the customer's online agreement is shown on the opportunity to support it).
"""

import math
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import rules
from .crm_lead_pipeline import REVIEW_SUMMARY

LINK_DAYS = 7
MAX_AMOUNT = 100_000_000  # KES: anything above is a typing mistake
CHANNELS = [("email", "Email"), ("sms", "SMS"), ("whatsapp", "WhatsApp")]
ID_TYPES = [("national_id", "National ID"), ("alien_id", "Alien ID"), ("passport", "Passport")]
PERSONAL_GROUPS = ("mfi_loan.group_mfi_loan_officer,mfi_loan.group_mfi_credit_manager,"
                   "mfi_loan.group_mfi_head_office,mfi_loan.group_mfi_admin")


def check_application(env, values):
    """Problems with what a customer entered, as {field: message}; empty when fine."""
    _ = env._
    problems = {}
    for key, label in (("mfi_first_name", _("First name")), ("mfi_last_name", _("Last name")),
                       ("mfi_id_number", _("ID number")), ("phone", _("Phone"))):
        if not (values.get(key) or "").strip():
            problems[key] = _("%s is required.", label)
    if values.get("mfi_id_type") not in dict(ID_TYPES):
        problems["mfi_id_type"] = _("Choose the ID type.")
    if values.get("mfi_id_number") and not re.fullmatch(r"[A-Za-z0-9]{6,12}", values["mfi_id_number"].strip()):
        problems["mfi_id_number"] = _("Enter the ID number as on the ID: 6 to 12 letters or digits.")
    if values.get("phone") and not rules.kenyan_msisdn(values["phone"]):
        problems["phone"] = _("Enter a Kenyan mobile number, e.g. 0712 345 678.")
    if values.get("mfi_kin_phone") and not rules.kenyan_msisdn(values["mfi_kin_phone"]):
        problems["mfi_kin_phone"] = _("Enter a Kenyan mobile number, e.g. 0712 345 678.")
    if values.get("email_from") and not re.fullmatch(r"\S+@\S+\.\S+", values["email_from"].strip()):
        problems["email_from"] = _("Enter a valid email address.")
    if values.get("mfi_kra_pin") and not re.fullmatch(r"[AP]\d{9}[A-Z]", values["mfi_kra_pin"].strip(), re.I):
        problems["mfi_kra_pin"] = _("A KRA PIN looks like A123456789B.")
    born = values.get("mfi_date_of_birth")
    if not born:
        problems["mfi_date_of_birth"] = _("Date of birth is required.")
    else:
        try:
            born = fields.Date.to_date(born)
        except (TypeError, ValueError):
            born = None
        today = fields.Date.context_today(env["crm.lead"])
        if not born:
            problems["mfi_date_of_birth"] = _("Enter the date of birth as on the ID.")
        elif born > today - relativedelta(years=18):  # 29 February safe
            problems["mfi_date_of_birth"] = _("You must be 18 or older.")
    if values.get("expected_revenue") not in (None, ""):
        try:
            amount = float(values["expected_revenue"])
            if not math.isfinite(amount) or amount < 0 or amount > MAX_AMOUNT:
                raise ValueError
        except (TypeError, ValueError):
            problems["expected_revenue"] = _("Enter the amount in shillings, e.g. 20000.")
    if not values.get("mfi_applicant_consent"):
        problems["mfi_applicant_consent"] = _("Agree to the checks to continue.")
    return problems


class CrmLead(models.Model):
    _inherit = "crm.lead"

    # What the customer enters (or staff, from the Application tab)
    mfi_first_name = fields.Char("First name")
    mfi_middle_name = fields.Char("Middle name")
    mfi_last_name = fields.Char("Last name")
    mfi_id_type = fields.Selection(ID_TYPES, "ID type", default="national_id")
    mfi_id_number = fields.Char("ID number", groups=PERSONAL_GROUPS)
    mfi_date_of_birth = fields.Date("Date of birth", groups=PERSONAL_GROUPS)
    mfi_kra_pin = fields.Char("KRA PIN", groups=PERSONAL_GROUPS)
    mfi_county = fields.Char("County")
    mfi_street = fields.Char("Street or road")
    mfi_landmark = fields.Char("Landmark")
    mfi_business_type = fields.Char("Business")
    mfi_business_location = fields.Char("Business location")
    mfi_loan_purpose = fields.Char("What the loan is for")
    mfi_kin_name = fields.Char("Next of kin")
    mfi_kin_relationship = fields.Char("Next of kin's relationship")
    mfi_kin_phone = fields.Char("Next of kin's phone")
    mfi_applicant_consent_at = fields.Datetime(
        "Agreed to checks online", readonly=True, copy=False,
        help="When the customer agreed to the identity, KRA PIN and screening checks on the application "
             "link. The officer still records the consent on the client, with the client.")

    # The link
    mfi_apply_token = fields.Char(copy=False, index="btree_not_null", groups="base.group_system")
    mfi_apply_expires = fields.Datetime("Application link valid until", readonly=True, copy=False)
    mfi_apply_sent_at = fields.Datetime("Application link sent", readonly=True, copy=False)
    mfi_apply_done_at = fields.Datetime("Filled in by the customer", readonly=True, copy=False)

    def _mfi_apply_url(self, token):
        return f"{self.get_base_url()}/mfi/apply/{token}"

    def action_mfi_send_application_link(self):
        """Choose how to send it (email, SMS or WhatsApp): the send form, filled from the opportunity."""
        self.ensure_one()
        rules.check(self.env, "clients.write")
        return {"type": "ir.actions.act_window", "res_model": "mfi.apply.invite", "view_mode": "form",
                "target": "new", "name": self.env._("Send application link"), "context": {
                    "default_lead_id": self.id,
                    "default_name": self.contact_name or self.partner_id.name or self.name,
                    "default_phone": self.phone or self.partner_id.phone,
                    "default_email": self.email_from or self.partner_id.email,
                    "default_amount": self.expected_revenue}}

    def _mfi_apply_send(self, channel):
        """A new personal link (an earlier one stops working), sent by ``channel``: email or
        SMS from Odoo; WhatsApp opens on the sender's phone or WhatsApp Web with the message
        ready (wa.me), as elsewhere in this module. Always posted in the chatter too."""
        self.ensure_one()
        phone = rules.kenyan_msisdn(self.phone or self.partner_id.phone)
        email = (self.email_from or self.partner_id.email or "").strip()
        if channel == "email" and not email:
            raise UserError(self.env._("Add the customer's email, or choose SMS or WhatsApp."))
        if channel in ("sms", "whatsapp") and not phone:
            raise UserError(self.env._("Add the customer's Kenyan mobile number, or choose email."))
        token = secrets.token_urlsafe(24)
        lead = self.sudo()
        lead.write({"mfi_apply_token": token, "mfi_apply_sent_at": fields.Datetime.now(),
                    "mfi_apply_expires": fields.Datetime.now() + timedelta(days=LINK_DAYS),
                    "mfi_apply_done_at": False})
        url = self._mfi_apply_url(token)
        name = (self.contact_name or self.partner_id.name or "").split(" ")[0]
        company = self.company_id.name or self.env.company.name
        text = self.env._("Hello %(name)s, please fill in your loan application for %(company)s here: %(url)s "
                          "(valid %(days)s days).", name=name or "", company=company, url=url, days=LINK_DAYS)
        label = dict(CHANNELS)[channel]
        if channel == "sms":
            self._message_sms(text, sms_numbers=[f"+{phone}"])
        elif channel == "email":
            self.env["mail.mail"].sudo().create({
                "subject": self.env._("Your loan application with %s", company),
                "email_to": email, "body_html": f"<p>{text.replace(url, f'<a href={url!r}>{url}</a>')}</p>",
                "model": self._name, "res_id": self.id, "auto_delete": True,
            }).send()
        self.message_post(body=self.env._(
            "Application link sent by %(way)s, valid until %(until)s: %(url)s",
            way=label, until=fields.Datetime.to_string(lead.mfi_apply_expires)[:16], url=url))
        if channel == "whatsapp":
            return {"type": "ir.actions.act_url", "target": "new",
                    "url": f"https://wa.me/{phone}?{urlencode({'text': text})}"}
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "message": self.env._("Application link sent by %s. It is also in the chatter.", label),
            "next": {"type": "ir.actions.act_window", "res_model": "crm.lead", "res_id": self.id,
                     "view_mode": "form", "views": [(False, "form")], "target": "current"}}}

    # ------------------------------------------------------------------
    # The customer's submission (controllers/apply.py)
    # ------------------------------------------------------------------

    @api.model
    def _mfi_apply_lead(self, token):
        """The opportunity this link is for, if the link still works; else an empty recordset."""
        if not token or len(token) < 20:
            return self.browse()
        lead = self.sudo().search([("mfi_apply_token", "=", token)], limit=1)
        if not lead or lead.mfi_apply_done_at or not lead.active \
                or (lead.mfi_apply_expires and lead.mfi_apply_expires < fields.Datetime.now()):
            return self.browse()
        return lead

    def _mfi_apply_submit(self, values):
        """Save what the customer entered; the link then stops working."""
        self.ensure_one()
        problems = check_application(self.env, values)
        if problems:
            raise ValidationError("\n".join(problems.values()))
        keep = ("mfi_first_name", "mfi_middle_name", "mfi_last_name", "mfi_id_type", "mfi_id_number",
                "mfi_date_of_birth", "mfi_kra_pin", "phone", "email_from", "mfi_county", "city", "mfi_street",
                "mfi_landmark", "mfi_business_type", "mfi_business_location", "mfi_loan_purpose",
                "mfi_kin_name", "mfi_kin_relationship", "mfi_kin_phone")
        data = {k: (values.get(k) or "").strip() or False for k in keep}
        data["mfi_kra_pin"] = (data["mfi_kra_pin"] or "").upper() or False
        data["mfi_date_of_birth"] = fields.Date.to_date(values["mfi_date_of_birth"])
        if values.get("expected_revenue") not in (None, ""):
            data["expected_revenue"] = float(values["expected_revenue"])
        name = " ".join(filter(None, (data["mfi_first_name"], data["mfi_middle_name"], data["mfi_last_name"])))
        if self.partner_id:
            # Never let the link change a contact's (or client's) phone or email: CRM would copy
            # them to the contact, bypassing the phone change in onboarding. Kept in the chatter.
            given = {k: data.pop(k) for k in ("phone", "email_from")}
            if any(given.values()):
                self.sudo().message_post(body=self.env._(
                    "The customer gave phone %(phone)s and email %(email)s; the contact's were kept.",
                    phone=given["phone"] or "-", email=given["email_from"] or "-"))
        data.update(contact_name=name, mfi_applicant_consent_at=fields.Datetime.now(),
                    mfi_apply_done_at=fields.Datetime.now(), mfi_apply_token=False)
        lead = self.sudo()
        lead.write(data)
        lead.message_post(body=self.env._(
            "%s filled in the application form. Check it on the Application tab, then onboard.", name))
        existing = lead._mfi_existing_client()
        if existing:
            # Already a client (same ID, phone or email): linked, never onboarded twice.
            lead._mfi_link_client(existing)
            return
        # Next in the pipeline: onboarding (the first stage ready for it, as staff would move it).
        stage = lead._mfi_onboarding_stage()
        if stage and not lead.stage_id.mfi_onboarding:
            lead.stage_id = stage
        reviewer = lead.user_id or lead.mfi_lead_generator_id
        if reviewer:
            # Marked done automatically on onboarding (crm_lead_pipeline): the chatter shows the action done.
            lead.activity_schedule("mail.mail_activity_data_todo", user_id=reviewer.id,
                                   summary=REVIEW_SUMMARY,
                                   note=self.env._("Check the Application tab against the original ID "
                                                   "with the customer, then Onboard client: its steps "
                                                   "open filled in from the application."))

    def _mfi_onboarding_stage(self):
        """The first stage ready for onboarding in this opportunity's team (or any team)."""
        self.ensure_one()
        return self.env["crm.stage"].sudo().search([
            ("mfi_onboarding", "=", True), "|", ("team_ids", "=", False), ("team_ids", "in", self.team_id.ids),
        ], order="sequence, id", limit=1)
