"""CRM as the front of onboarding: an enquiry is a lead, worked through the
pipeline; once qualified it is onboarded as a client, then gets loan
applications, as an opportunity gets quotations in Sales. The client keeps
the opportunity it came from, sent to the lending service as ``leadRef``."""

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.mfi_lending_api.services.config import PREFIX as LENDING

from . import rules

LEAD_REF_PREFIX = "odoo-lead-"


def lead_ref(lead):
    """The reference the lending service keeps for an Odoo lead (contract: leadRef)."""
    return f"{LEAD_REF_PREFIX}{lead.id}" if lead else None


def split_name(name):
    """First, middle and last name from one name."""
    parts = (name or "").split()
    if len(parts) < 2:
        return (parts[0] if parts else False), False, False
    return parts[0], " ".join(parts[1:-1]) or False, parts[-1]


def lending_used(env):
    """Whether clients are onboarded in the lending service (its connection is switched on)."""
    return env["ir.config_parameter"].sudo().get_bool(LENDING + "enabled")


class CrmStage(models.Model):
    _inherit = "crm.stage"

    mfi_onboarding = fields.Boolean(
        "Ready for onboarding",
        help="Opportunities in this stage can be onboarded as microfinance clients.")


class CrmLead(models.Model):
    _inherit = "crm.lead"

    mfi_lead_ref = fields.Char("Lead reference", compute="_compute_mfi_lead_ref",
                               help="Sent to the lending service with the client made from this lead.")
    mfi_can_onboard = fields.Boolean(related="stage_id.mfi_onboarding")
    mfi_is_client = fields.Boolean("Onboarded", compute="_compute_mfi_is_client")
    mfi_loan_ids = fields.One2many("mfi.loan", "lead_id", "Loan applications")
    mfi_loan_count = fields.Integer(compute="_compute_mfi_loan_count")
    mfi_onboarding_status = fields.Char("Onboarding", compute="_compute_mfi_onboarding_status")
    mfi_onboarding_done = fields.Boolean(
        "Onboarding finished", compute="_compute_mfi_onboarding_status",
        help="The client is in the lending service (or, without the lending service, saved in Odoo): "
             "loan applications can start.")

    def _compute_mfi_lead_ref(self):
        for lead in self:
            lead.mfi_lead_ref = lead_ref(lead) if lead.id else False

    @api.depends("partner_id.is_mfi_client")
    def _compute_mfi_is_client(self):
        for lead in self:
            lead.mfi_is_client = lead.partner_id.sudo().is_mfi_client

    @api.depends("partner_id.is_mfi_client", "partner_id.mfi_lending_client_id")
    def _compute_mfi_onboarding_status(self):
        """Where the contact is in onboarding, from Odoo's own record (the lending service's
        state is read live on its screen, never stored here: D-007)."""
        lending = lending_used(self.env)
        for lead in self:
            client = lead.partner_id.sudo()
            lead.mfi_onboarding_done = bool(client.is_mfi_client and (client.mfi_lending_client_id or not lending))
            if not client.is_mfi_client:
                lead.mfi_onboarding_status = self.env._("Not started")
            elif client.mfi_lending_client_id:
                lead.mfi_onboarding_status = self.env._("In lending service")
            else:
                lead.mfi_onboarding_status = self.env._("Started in Odoo")

    @api.depends("mfi_loan_ids")
    def _compute_mfi_loan_count(self):
        counts = dict(self.env["mfi.loan"].sudo()._read_group(
            [("lead_id", "in", self.ids)], ["lead_id"], ["__count"]))
        for lead in self:
            lead.mfi_loan_count = counts.get(lead, 0)

    def _mfi_client_form(self, res_id=False, context=None):
        return {
            "type": "ir.actions.act_window",
            "res_model": "res.partner",
            "view_mode": "form",
            "views": [(self.env.ref("mfi_loan.mfi_client_view_form").id, "form")],
            "res_id": res_id,
            "context": context or {},
        }

    def action_mfi_onboard(self):
        """Open a new client form filled from the opportunity. Saving it links the two."""
        self.ensure_one()
        rules.check(self.env, "clients.write")
        if self.mfi_is_client:
            return self.action_mfi_open_client()
        existing = self._mfi_existing_client()
        if existing:
            message = self._mfi_link_client(existing)
            return {"type": "ir.actions.client", "tag": "display_notification",
                    "params": {"type": "info", "message": message, "next": self.action_mfi_open_onboarding()}}
        if not self.active or self.type != "opportunity" or not self.stage_id.mfi_onboarding:
            raise UserError(self.env._(
                "Move the opportunity to a stage that is ready for onboarding (Qualified) first."))
        context = {"default_is_mfi_client": True, "default_mfi_client_type": "individual",
                   "mfi_lead_id": self.id}
        return dict(self._mfi_client_form(context=context), name=self.env._("Onboard client"))

    def _mfi_link_client(self, client):
        """Onboarded once only: a returning client's opportunity reuses the client, and
        goes on from where the client's onboarding stands. Returns the message posted."""
        self.ensure_one()
        self.sudo().partner_id = client
        name = client.mfi_client_no or client.display_name
        if self.mfi_onboarding_done:
            message = self.env._("%s is already a client: linked to this opportunity, not onboarded again. "
                                 "Next: New loan application.", name)
        else:
            message = self.env._("%s is already a client: linked to this opportunity, not onboarded again. "
                                 "Next: finish their onboarding (Continue onboarding).", name)
        self.sudo().message_post(body=message)
        return message

    def _mfi_existing_client(self):
        """The client this opportunity's contact already is: by ID number, then phone, then email."""
        self.ensure_one()
        Partner = self.env["res.partner"].sudo()
        id_number = (self.sudo().mfi_id_number or "").strip()
        if id_number:
            match = Partner.search([("is_mfi_client", "=", True), ("mfi_id_number", "=", id_number)], limit=1)
            if match:
                return match
        msisdn = rules.kenyan_msisdn(self.phone or self.partner_id.phone)
        if msisdn:
            clients = Partner.search([("is_mfi_client", "=", True), ("phone", "!=", False)])
            match = clients.filtered(lambda p: rules.kenyan_msisdn(p.phone) == msisdn)[:1]
            if match:
                return match
        email = (self.email_from or self.partner_id.email or "").strip()
        if email:
            return Partner.search([("is_mfi_client", "=", True), ("email", "=ilike", email)], limit=1)
        return Partner

    def _mfi_client_defaults(self):
        """A new client's details, from the opportunity (ResPartner.default_get).

        Through default_get rather than default_* context keys, which would also
        fill the form's lines (a next of kin's phone and email)."""
        self.ensure_one()
        name = self.contact_name or self.partner_id.name or self.partner_name
        first, middle, last = split_name(name)
        lead = self.sudo()  # what the customer entered on the application link (crm_lead_apply)
        values = {
            "name": name,
            "mfi_first_name": lead.mfi_first_name or first,
            "mfi_middle_name": lead.mfi_middle_name or (False if lead.mfi_first_name else middle),
            "mfi_last_name": lead.mfi_last_name or last,
            "phone": self.phone or self.partner_id.phone,
            "email": self.email_from or self.partner_id.email,
            "mfi_town": self.city or self.partner_id.city,
            "mfi_lead_id": self.id,
            "mfi_id_type": lead.mfi_id_type if lead.mfi_id_number else False,
            "mfi_id_number": lead.mfi_id_number,
            "mfi_date_of_birth": lead.mfi_date_of_birth,
            "mfi_kra_pin": lead.mfi_kra_pin,
            "mfi_county": lead.mfi_county,
            "mfi_street": lead.mfi_street,
            "mfi_landmark": lead.mfi_landmark,
            "mfi_business_type": lead.mfi_business_type,
            "mfi_business_location": lead.mfi_business_location,
        }
        if lead.mfi_kin_name:
            values["mfi_next_of_kin_ids"] = [(0, 0, {
                "full_name": lead.mfi_kin_name, "relationship": lead.mfi_kin_relationship,
                "phone": lead.mfi_kin_phone, "is_primary": True})]
        return {key: value for key, value in values.items() if value}

    def action_mfi_open_client(self):
        self.ensure_one()
        return self._mfi_client_form(res_id=self.partner_id.id)

    def action_mfi_open_contact(self):
        """The contact's details: the client form once onboarded, the plain contact before."""
        self.ensure_one()
        if self.mfi_is_client:
            return self.action_mfi_open_client()
        return {"type": "ir.actions.act_window", "res_model": "res.partner", "view_mode": "form",
                "res_id": self.partner_id.id, "name": self.partner_id.display_name}

    def action_mfi_open_onboarding(self):
        """Where onboarding stands: start it, continue its steps in Odoo, or the lending
        service's onboarding screen once the client is there."""
        self.ensure_one()
        if not self.mfi_is_client:
            return self.action_mfi_onboard()
        client = self.partner_id
        if client.sudo().mfi_lending_client_id:
            return client.action_mfi_lending_open()
        return self.action_mfi_open_client()

    def action_mfi_new_loan(self):
        self.ensure_one()
        rules.check(self.env, "loans.create")
        if not self.mfi_is_client:
            raise UserError(self.env._("Onboard the client first."))
        if not self.mfi_onboarding_done:
            raise UserError(self.env._(
                "Finish onboarding first: the client must be in the lending service before a loan application. "
                "Use Continue onboarding."))
        state = self.partner_id.sudo()._mfi_lending_state() if lending_used(self.env) else None
        if state and state != "ACTIVE":
            # Draft 10: a client is ACTIVE once Kapu Core has opened it; only then can it borrow.
            raise UserError(self.env._(
                "Onboarding is not finished in the lending service: the client is %(state)s, not Active yet. "
                "Open its Onboarding to see what is left.", state=state.title()))
        context = {"default_partner_id": self.partner_id.id, "default_lead_id": self.id}
        if self.expected_revenue > 0:
            context["default_principal"] = self.expected_revenue
        return {"type": "ir.actions.act_window", "res_model": "mfi.loan", "view_mode": "form",
                "name": self.env._("New loan application"), "context": context}

    def action_mfi_view_loans(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("mfi_loan.action_mfi_loan")
        action["domain"] = [("lead_id", "=", self.id)]
        action["context"] = {"default_partner_id": self.partner_id.id, "default_lead_id": self.id}
        return action


class ResPartner(models.Model):
    _inherit = "res.partner"

    mfi_opportunity_count = fields.Integer("Opportunities", compute="_compute_mfi_opportunity_count")

    def _compute_mfi_opportunity_count(self):
        counts = dict(self.env["crm.lead"].sudo().with_context(active_test=False)._read_group(
            [("partner_id", "in", self.ids)], ["partner_id"], ["__count"]))
        for partner in self:
            partner.mfi_opportunity_count = counts.get(partner, 0)

    def action_mfi_view_opportunities(self):
        """The client's opportunities in CRM: the one it was onboarded from, and later ones."""
        self.ensure_one()
        leads = self.env["crm.lead"].with_context(active_test=False).search([("partner_id", "=", self.id)])
        action = {"type": "ir.actions.act_window", "res_model": "crm.lead", "name": self.env._("Opportunities"),
                  "context": {"default_partner_id": self.id, "default_type": "opportunity"}}
        if len(leads) == 1:
            return dict(action, view_mode="form", views=[(False, "form")], res_id=leads.id)
        return dict(action, view_mode="list,form", views=[(False, "list"), (False, "form")],
                    domain=[("partner_id", "=", self.id)])

    @api.model
    def default_get(self, fields):
        values = super().default_get(fields)
        lead_id = self.env.context.get("mfi_lead_id")
        if lead_id and values.get("is_mfi_client"):
            lead = self.env["crm.lead"].browse(lead_id).exists()
            if lead:
                defaults = lead._mfi_client_defaults()
                values.update({k: v for k, v in defaults.items() if k in fields})
        return values

    @api.model
    def mfi_client_with_id(self, id_number):
        """For the onboarding steps: the client that already has this ID, if any."""
        rules.check(self.env, "clients.write")
        client = self.sudo().search([("is_mfi_client", "=", True),
                                     ("mfi_id_number", "=", (id_number or "").strip())], limit=1)
        if not client:
            return False  # not an empty recordset: the browser would read [] as "found"
        return {"id": client.id, "name": client.display_name, "clientNo": client.mfi_client_no}
