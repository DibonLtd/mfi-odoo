"""Access requests: a second person approves every role change (D-027, interim).

access-keycloak §6 and journey JN-18 step 3: granting or removing a role is a
mandated act, decided by a second person, applied on its effective date, never
before. Until the approval engine exists (its subject ``access.role.change``),
this is that request, inside Odoo. When "Role changes need a second person's
approval" is on, a person's access roles change only through an approved request;
a direct change is refused.

Rules (finance-main handbook HB-11, HB-21; approval-engine MD-06):
- the request names the person, the roles to give and to take away, and a reason;
- it is refused at once if it would give one person two roles never held together;
- it is decided by a holder of the approver role (Settings), or by an Odoo
  administrator if none is set; never by whoever asked, nor by the person it is for;
- an approved request applies on its effective date (the scheduled action), or at
  once if that date has come;
- every step is in the request's chatter: who asked, who decided, when, why.

When the approval engine exists, ``action_submit`` files the request there instead
and ``_apply`` is what the engine's approval calls.
"""

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..services.keycloak_admin import PREFIX

_logger = logging.getLogger(__name__)

APPROVAL_PARAM = PREFIX + "approval_required"
APPROVER_ROLE_PARAM = PREFIX + "approver_role_id"


class KeycloakAccessRequest(models.Model):
    _name = "keycloak.access.request"
    _description = "Access request (a role change, approved by a second person)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(compute="_compute_name", store=True)
    user_id = fields.Many2one("res.users", "For", required=True, tracking=True, domain=[("share", "=", False)])
    add_role_ids = fields.Many2many("keycloak.access.role", "keycloak_access_request_add_rel", "request_id",
                                    "role_id", "Give")
    remove_role_ids = fields.Many2many("keycloak.access.role", "keycloak_access_request_remove_rel", "request_id",
                                       "role_id", "Take away")
    current_role_ids = fields.Many2many(related="user_id.access_role_ids", string="Holds now")
    reason = fields.Text(required=True, help="Why: the job, the move, the leave. The approver reads it.")
    effective_date = fields.Date("Takes effect on", required=True, default=fields.Date.context_today,
                                 tracking=True, help="A joiner's start date, the date of a move. Never applied before.")
    state = fields.Selection([("draft", "Draft"), ("to_approve", "To approve"), ("approved", "Approved, waiting"),
                              ("done", "Applied"), ("refused", "Refused"), ("cancelled", "Cancelled")],
                             default="draft", required=True, tracking=True, readonly=True)
    requested_by = fields.Many2one("res.users", readonly=True, tracking=True)
    decided_by = fields.Many2one("res.users", readonly=True, tracking=True)
    decided_at = fields.Datetime(readonly=True)
    refusal = fields.Char("Why refused", readonly=True, tracking=True)
    can_decide = fields.Boolean(compute="_compute_can_decide")

    # Fields only the request's own steps set, never a client's write: the state, the
    # decision, and who asked (always the person creating it).
    _PROTECTED = {"state", "decided_by", "decided_at", "refusal", "requested_by"}
    _DRAFT_ONLY = {"user_id", "add_role_ids", "remove_role_ids", "effective_date", "reason"}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if self._PROTECTED & vals.keys() and not self.env.su:
                raise UserError(self.env._("A request starts as a draft, asked by you."))
            vals["requested_by"] = self.env.uid
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get("access_request_step") and not self.env.su:
            if self._PROTECTED & vals.keys():
                raise UserError(self.env._("A request moves only by its buttons: ask, approve, refuse, cancel."))
            if self._DRAFT_ONLY & vals.keys() and any(r.state != "draft" for r in self):
                raise UserError(self.env._("A request can't change once asked. Cancel it and make a new one."))
        return super().write(vals)

    def _step(self, values):
        return self.with_context(access_request_step=True).write(values)

    @api.depends("user_id", "add_role_ids", "remove_role_ids")
    def _compute_name(self):
        for request in self:
            parts = [f"+{r.key}" for r in request.add_role_ids] + [f"-{r.key}" for r in request.remove_role_ids]
            request.name = f"{request.user_id.name or ''}: {' '.join(parts)}".strip(": ")

    @api.depends_context("uid")
    def _compute_can_decide(self):
        approvers = self._approvers()
        for request in self:
            request.can_decide = (request.state == "to_approve" and self.env.user in approvers
                                  and self.env.user not in (request.requested_by | request.user_id))

    # ------------------------------------------------------------------
    # Who may decide
    # ------------------------------------------------------------------

    @api.model
    def _approvers(self):
        role_id = self.env["ir.config_parameter"].sudo().get_int(APPROVER_ROLE_PARAM)
        role = self.env["keycloak.access.role"].sudo().browse(role_id).exists()
        if role:
            return role.group_id.all_user_ids.filtered("active")
        return self.env.ref("base.group_system").sudo().all_user_ids.filtered(lambda u: u.active and not u.share)

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------

    def _check_request(self):
        for request in self:
            if not (request.add_role_ids or request.remove_role_ids):
                raise UserError(self.env._("Choose a role to give or to take away."))
            if request.add_role_ids & request.remove_role_ids:
                raise UserError(self.env._("A role can't be given and taken away in one request."))
            after = (request.user_id.access_role_ids | request.add_role_ids) - request.remove_role_ids
            for role in after:
                clash = role.conflict_ids & after
                if clash:
                    raise ValidationError(self.env._(
                        "Refused: %(user)s would hold both %(role)s and %(other)s, which one person never holds "
                        "together.", user=request.user_id.name, role=role.name, other=clash[0].name))

    def action_submit(self):
        for request in self.filtered(lambda r: r.state == "draft"):
            request._check_request()
            approvers = self._approvers() - request.requested_by - request.user_id
            if not approvers:
                raise UserError(self.env._(
                    "Nobody can approve this: the approvers are only you or the person it is for. "
                    "Appoint another holder of the approver role first."))
            request._step({"state": "to_approve"})
            for approver in approvers:
                request.activity_schedule("mail.mail_activity_data_todo", user_id=approver.id,
                                          summary=self.env._("Approve or refuse an access change"),
                                          note=request.reason)

    def _decide(self):
        self.ensure_one()
        if self.state != "to_approve":
            raise UserError(self.env._("Only a request waiting for approval can be decided."))
        if self.env.user in (self.requested_by | self.user_id):
            raise UserError(self.env._("A second person decides: not whoever asked, nor the person it is for."))
        if self.env.user not in self._approvers():
            raise UserError(self.env._("Only a holder of the approver role decides access changes."))

    def action_approve(self):
        for request in self:
            request._decide()
            request._check_request()
            request._step({"state": "approved", "decided_by": self.env.user.id, "decided_at": fields.Datetime.now()})
            request.activity_ids.action_feedback(feedback=self.env._("Approved"))
            if request.effective_date <= fields.Date.context_today(request):
                request._apply()

    def action_refuse(self, reason=None):
        for request in self:
            request._decide()
            request._step({"state": "refused", "decided_by": self.env.user.id, "decided_at": fields.Datetime.now(),
                           "refusal": reason or self.env._("Refused")})
            request.activity_ids.action_feedback(feedback=self.env._("Refused"))

    def action_cancel(self):
        for request in self.filtered(lambda r: r.state in ("draft", "to_approve", "approved")):
            if self.env.user != request.requested_by and not self.env.user._is_system():
                raise UserError(self.env._("Only whoever asked can cancel the request."))
            request._step({"state": "cancelled"})
            request.activity_unlink(["mail.mail_activity_data_todo"])

    def _apply(self):
        for request in self.sudo():
            request._check_request()
            roles = (request.user_id.access_role_ids | request.add_role_ids) - request.remove_role_ids
            request.user_id.with_context(keycloak_access_approved=True).access_role_ids = roles
            request._step({"state": "done"})
            request.message_post(body=self.env._("Applied: %s now holds %s.", request.user_id.name,
                                                 ", ".join(roles.mapped("name")) or self.env._("no access role")))

    @api.model
    def _cron_apply_due(self):
        due = self.search([("state", "=", "approved"), ("effective_date", "<=", fields.Date.context_today(self))])
        for request in due:
            # One request that can no longer apply (roles changed since it was approved) stays
            # approved with the reason in its chatter; the others still apply.
            try:
                with self.env.cr.savepoint():
                    request._apply()
            except (UserError, ValidationError) as error:  # a rule: said once on the request
                _logger.warning("Access request %s not applied: %s", request.display_name, error)
                body = self.env._("Not applied on its date: %s", error)
                if request.sudo().message_ids[:1].body != body:
                    request.sudo().message_post(body=body)
            except Exception:  # noqa: BLE001 (Keycloak down): logged, the next run retries
                _logger.exception("Access request %s not applied", request.display_name)
