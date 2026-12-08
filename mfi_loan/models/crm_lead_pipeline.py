"""Where each opportunity stands on its way to onboarding, and how long each step took,
for the review list and for each lead generator's performance.

Built on Odoo's own features, so it can be used and extended without code:
- **Application status** (stored) and **filters** in CRM's search: applications to
  review, links not filled in, links expired; group by lead generator or status.
- **Activities**: the review to-do made when the customer fills in the form is marked
  done automatically when the client is onboarded, so the chatter shows the action
  done, by whom and when.
- **Measures** for CRM's pivot and graph views (Reporting): time to fill in, time to
  onboard, total turnaround, averaged per lead generator, team or period. Saved as
  favourites or added to a dashboard like any Odoo report.

The **lead generator** is who brought the lead: the member of staff who sent the
application link, or who created the opportunity. It stays theirs for performance
even when the salesperson changes.
"""

from odoo import api, fields, models

STATES = [
    ("new", "Not started"),
    ("link_sent", "Link sent"),
    ("to_review", "To review"),
    ("onboarding", "Onboarding"),
    ("onboarded", "Onboarded"),
]
REQUIRED_DETAILS = ("mfi_first_name", "mfi_last_name", "mfi_id_number", "mfi_date_of_birth")


def hours_between(start, end):
    return round((end - start).total_seconds() / 3600, 1) if start and end and end >= start else 0.0


class CrmLead(models.Model):
    _inherit = "crm.lead"

    mfi_lead_generator_id = fields.Many2one(
        "res.users", "Lead generator", default=lambda self: self.env.user, index=True, tracking=True,
        help="Who brought the lead: sent the application link or created the opportunity. Kept for their "
             "performance indicators even when the salesperson changes.")
    mfi_onboarded_at = fields.Datetime("Onboarded on", readonly=True, copy=False, index=True,
                                       help="When the opportunity's client finished onboarding (in the lending "
                                            "service, or saved in Odoo without it).")
    mfi_details_complete = fields.Boolean(
        "Basic details complete", compute="_compute_mfi_application_state", store=True,
        help="Names, ID number and date of birth are on the Application tab, by the customer or by staff.")
    mfi_application_state = fields.Selection(
        STATES, "Application status", compute="_compute_mfi_application_state", store=True, index=True,
        tracking=True)
    mfi_link_expired = fields.Boolean(
        "Application link expired", compute="_compute_mfi_link_expired", search="_search_mfi_link_expired")

    # Turnaround, in hours (averaged in reports)
    mfi_hours_to_fill = fields.Float(
        "Hours to fill in", compute="_compute_mfi_turnaround", store=True, aggregator="avg",
        help="From sending the application link to the customer filling it in.")
    mfi_hours_to_onboard = fields.Float(
        "Hours to onboard", compute="_compute_mfi_turnaround", store=True, aggregator="avg",
        help="From the details being ready (the customer's submission, else the opportunity's creation) "
             "to onboarding: how quickly staff act on a ready application.")
    mfi_hours_lead_to_client = fields.Float(
        "Hours, lead to client", compute="_compute_mfi_turnaround", store=True, aggregator="avg",
        help="From the opportunity's creation to onboarding: the whole turnaround.")
    mfi_onboarded_count = fields.Integer(
        "Onboarded", compute="_compute_mfi_application_state", store=True, aggregator="sum",
        help="1 when onboarded: summed in reports, it is the number of clients each lead generator brought.")

    @api.depends("mfi_apply_sent_at", "mfi_apply_done_at", "mfi_onboarded_at", "partner_id.is_mfi_client",
                 "partner_id.mfi_lending_client_id", *REQUIRED_DETAILS)
    def _compute_mfi_application_state(self):
        for lead in self:
            details = lead.sudo()
            lead.mfi_details_complete = all(details[f] for f in REQUIRED_DETAILS)
            if lead.mfi_onboarded_at or lead.mfi_onboarding_done:
                state = "onboarded"
            elif lead.partner_id.is_mfi_client:
                state = "onboarding"  # a client, onboarding steps not finished
            elif lead.mfi_apply_done_at or lead.mfi_details_complete:
                state = "to_review"
            elif lead.mfi_apply_sent_at:
                state = "link_sent"
            else:
                state = "new"
            lead.mfi_application_state = state
            lead.mfi_onboarded_count = 1 if state == "onboarded" else 0

    @api.depends("mfi_apply_sent_at", "mfi_apply_done_at", "mfi_onboarded_at", "create_date")
    def _compute_mfi_turnaround(self):
        for lead in self:
            lead.mfi_hours_to_fill = hours_between(lead.mfi_apply_sent_at, lead.mfi_apply_done_at)
            ready = lead.mfi_apply_done_at or lead.create_date
            lead.mfi_hours_to_onboard = hours_between(ready, lead.mfi_onboarded_at)
            lead.mfi_hours_lead_to_client = hours_between(lead.create_date, lead.mfi_onboarded_at)

    @api.depends("mfi_apply_expires", "mfi_apply_done_at")
    def _compute_mfi_link_expired(self):
        now = fields.Datetime.now()
        for lead in self:
            lead.mfi_link_expired = bool(lead.mfi_apply_expires and not lead.mfi_apply_done_at
                                         and lead.mfi_apply_expires < now)

    def _search_mfi_link_expired(self, operator, value):
        expired = [("mfi_apply_expires", "<", fields.Datetime.now()), ("mfi_apply_done_at", "=", False)]
        if (operator in ("=", "in") and value) or (operator == "!=" and not value):
            return expired
        return ["|", ("mfi_apply_expires", "=", False), "|", ("mfi_apply_expires", ">=", fields.Datetime.now()),
                ("mfi_apply_done_at", "!=", False)]

    # ------------------------------------------------------------------
    # Onboarding done: timestamp it and close the review to-do
    # ------------------------------------------------------------------

    def write(self, vals):
        result = super().write(vals)
        if "partner_id" in vals:
            self._mfi_mark_onboarded()
        return result

    def _mfi_mark_onboarded(self):
        """Called whenever an opportunity's contact is set, and when a client reaches the
        lending service: once the contact is a client (Onboard client, or a returning
        client linked) the review to-do is done; once onboarding is finished, record when."""
        for lead in self.sudo().filtered(lambda l: l.partner_id.is_mfi_client and not l.mfi_onboarded_at):
            review = lead.activity_ids.filtered(lambda a: a.summary == REVIEW_SUMMARY)
            if review:
                review.action_feedback(feedback=self.env._("Onboarded as client %s.",
                                                          lead.partner_id.mfi_client_no or lead.partner_id.name))
            if lead.mfi_onboarding_done:
                lead.mfi_onboarded_at = fields.Datetime.now()


class ResPartner(models.Model):
    _inherit = "res.partner"

    def write(self, vals):
        result = super().write(vals)
        if vals.get("mfi_lending_client_id") or vals.get("is_mfi_client"):
            # Onboarding finished (now in the lending service): its opportunities are onboarded.
            self.env["crm.lead"].sudo().search([("partner_id", "in", self.ids)])._mfi_mark_onboarded()
        return result


REVIEW_SUMMARY = "Review the customer's application"
