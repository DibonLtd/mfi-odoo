"""The client's link to the Kapu lending service: the push, and what the
onboarding screen asks for. The work is in services/lending.py."""

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.mfi_lending_api.services import LendingClient, LendingError

from ..services.lending import Onboarding, decode_upload, failure, local_failure
from . import rules

SCREEN_COMMANDS = ("update_contact", "send_phone_code", "confirm_phone", "send_upload_link", "submit",
                   "upload_file", "verifications")


class ResPartner(models.Model):
    _inherit = "res.partner"

    # ------------------------------------------------------------------
    # Push: one client (form button) or several (list action and dialog)
    # ------------------------------------------------------------------

    def action_mfi_lending_push(self):
        """Form button: create this client in the lending service."""
        self.ensure_one()
        rules.check(self.env, "lending.push")
        result = Onboarding(self).push()
        if not result["ok"]:
            # Commit what was done (a created client's id) before showing why it stopped.
            return self._mfi_lending_notify(result["error"]["message"], "danger", sticky=True)
        message = self.env._("Created in the lending service. Next: confirm the phone, then submit.")
        if result.get("skipped"):
            message += " " + " ".join(result["skipped"])
        return self._mfi_lending_notify(message, "success", next_action=self.action_mfi_lending_open())

    def mfi_lending_push(self):
        """One client of a bulk push: called by the dialog, once per client, in the
        person's own request (DECISIONS D-011). Never raises: returns the outcome."""
        self.ensure_one()
        if not rules.allowed(self.env, "lending.push"):
            return local_failure(self.env._("You do not have permission to do this."))
        return dict(Onboarding(self).push(), id=self.id, name=self.display_name,
                    clientNo=self.mfi_client_no)

    @api.model
    def action_mfi_lending_push_selected(self):
        """List action: open the dialog for the selected clients."""
        rules.check(self.env, "lending.push")
        ids = self.env.context.get("active_ids") or []
        clients = self.browse(ids).filtered("is_mfi_client")
        if not clients:
            raise UserError(self.env._("Select the clients to create in the lending service."))
        return {
            "type": "ir.actions.client",
            "tag": "mfi_loan.lending_push",
            "name": self.env._("Create in the lending service"),
            "target": "new",
            "params": {"ids": clients.ids},
        }

    def _mfi_lending_notify(self, message, kind, sticky=False, next_action=None):
        params = {"type": kind, "message": message, "sticky": sticky}
        params["next"] = next_action or {"type": "ir.actions.client", "tag": "soft_reload"}
        return {"type": "ir.actions.client", "tag": "display_notification", "params": params}

    # ------------------------------------------------------------------
    # The onboarding screen
    # ------------------------------------------------------------------

    def action_mfi_lending_open(self):
        self.ensure_one()
        if not self.mfi_lending_client_id:
            raise UserError(self.env._("Create the client in the lending service first."))
        return {
            "type": "ir.actions.client",
            "tag": "mfi_loan.lending_onboarding",
            "name": self.env._("Onboarding: %s", self.display_name),
            "params": {"partner_id": self.id},
        }

    def _mfi_lending_check_reader(self):
        """Every Microfinance role may read the lending service's clients (masked)."""
        if not (self.env.su or self.env.user.has_group("mfi_loan.group_mfi_user")):
            raise AccessError(self.env._("You do not have permission to do this."))

    def mfi_lending_read(self):
        """Everything the screen shows, live from the service, masked by it."""
        self.ensure_one()
        self._mfi_lending_check_reader()
        self.check_access("read")
        base = {"partner": {"id": self.id, "name": self.display_name, "clientNo": self.mfi_client_no,
                            "canAct": rules.allowed(self.env, "lending.push")}}
        if not self.mfi_lending_client_id:
            return dict(local_failure(self.env._("This client is only in Odoo.")), **base)
        return dict(Onboarding(self).read(), **base)

    def mfi_lending_command(self, command, params=None):
        """One command from the screen. Never raises for a refusal: returns it."""
        self.ensure_one()
        self._mfi_lending_check_reader()
        self.check_access("read")
        if command not in SCREEN_COMMANDS:
            raise UserError(self.env._("Unknown command."))
        if not self.mfi_lending_client_id:
            return local_failure(self.env._("Create the client in the lending service first."))
        params = params or {}
        onboarding = Onboarding(self)
        if command == "update_contact":
            return onboarding.update_contact(params.get("values") or {})
        if command == "confirm_phone":
            return onboarding.confirm_phone(params.get("code"))
        if command == "send_upload_link":
            return onboarding.send_upload_link(params.get("documentTypes"), params.get("channel"))
        if command == "upload_file":
            try:
                content = decode_upload(params.get("data"))
            except ValueError:
                return local_failure(self.env._("The file could not be read."))
            return onboarding.upload_file(params.get("documentType"), content, params.get("contentType"))
        if command == "verifications":
            return onboarding.verifications()
        return getattr(onboarding, command)()

    mfi_lending_status = fields.Selection(
        [("DRAFT", "Draft"), ("VERIFYING", "Checks running"), ("VERIFIED", "Verified"), ("ACTIVE", "Active"),
         ("HELD", "Under review"), ("LAPSED", "Lapsed"), ("unknown", "Not read")],
        "Status in the lending service", compute="_compute_mfi_lending_status",
        help="Read live from the lending service when the client is opened (never stored, D-007).")
    mfi_lending_correction = fields.Char("To correct", compute="_compute_mfi_lending_status",
                                         help="The field the lending service's checks ask to correct.")

    def _compute_mfi_lending_status(self):
        for partner in self:
            partner.mfi_lending_status = False
            partner.mfi_lending_correction = False
        # One client opened on its form: a live read. Never for lists (one call per row).
        if len(self) != 1 or not self.mfi_lending_client_id:
            return
        partner = self
        try:
            client = LendingClient.for_request(self.env)
            state = client.get_client(partner.mfi_lending_client_id).data.get("state")
            partner.mfi_lending_status = state or "unknown"
            if state == "DRAFT":
                checks = client.get_verifications(partner.mfi_lending_client_id).data or {}
                fields_ = [c.get("field") for c in checks.get("checks") or [] if c.get("outcome") == "CORRECTION_NEEDED"]
                if fields_:
                    from odoo.addons.mfi_lending_api.services.errors import field_label  # noqa: PLC0415
                    partner.mfi_lending_correction = ", ".join(field_label(self.env, f) for f in fields_ if f)
        except LendingError:
            partner.mfi_lending_status = "unknown"

    # The last state seen by Check status or the scheduled job: for lists, filters and the
    # chatter. The form always reads it live (mfi_lending_status).
    mfi_lending_seen_state = fields.Selection(
        [("DRAFT", "Draft"), ("VERIFYING", "Checks running"), ("VERIFIED", "Verified"), ("ACTIVE", "Active"),
         ("HELD", "Under review"), ("LAPSED", "Lapsed")], "Lending status", readonly=True, copy=False, index=True,
        help="As last read from the lending service (Check status, or the scheduled check).")
    mfi_lending_seen_at = fields.Datetime("Status read at", readonly=True, copy=False)

    def action_mfi_lending_check_status(self):
        """Read each client's state in the lending service now; note changes in the chatter
        (Verified, a correction asked, active in Kapu Core)."""
        # A list header button: called on the selected records, or none (then: every open one).
        clients = self or self.search(self._mfi_lending_open_domain(), limit=200)
        changed = clients._mfi_lending_check()
        message = self.env._("%(n)s clients checked; %(c)s changed.", n=len(clients), c=changed)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "message": message,
                           "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}

    @api.model
    def _mfi_lending_open_domain(self):
        return [("mfi_lending_client_id", "!=", False), "|", ("mfi_lending_seen_state", "=", False),
                ("mfi_lending_seen_state", "not in", ("ACTIVE", "LAPSED"))]

    def _mfi_lending_check(self):
        """Returns how many changed. Never raises: a client that can't be read is skipped."""
        labels = dict(self._fields["mfi_lending_seen_state"].selection)
        client = LendingClient.for_request(self.env)
        changed = 0
        for partner in self.sudo().filtered("mfi_lending_client_id"):
            try:
                state = client.get_client(partner.mfi_lending_client_id).data.get("state")
                fix = []
                if state == "DRAFT":
                    checks = client.get_verifications(partner.mfi_lending_client_id).data or {}
                    fix = [c.get("field") for c in checks.get("checks") or [] if c.get("outcome") == "CORRECTION_NEEDED"]
            except LendingError:
                continue
            if state not in labels:
                continue
            before = partner.mfi_lending_seen_state
            partner.write({"mfi_lending_seen_state": state, "mfi_lending_seen_at": fields.Datetime.now()})
            if state != before:
                changed += 1
                note = self.env._("Lending service: %s.", labels[state])
                if state in ("VERIFIED", "ACTIVE"):
                    note = self.env._("Verified by the lending service (%s).", labels[state])
                if fix:
                    from odoo.addons.mfi_lending_api.services.errors import field_label  # noqa: PLC0415
                    note += " " + self.env._("To correct: %s.", ", ".join(field_label(self.env, f) for f in fix if f))
                partner.message_post(body=note)
        return changed

    @api.model
    def _cron_mfi_lending_check_status(self):
        """Every 15 minutes, clients not yet active. Only with a service account: with token
        exchange (production) each call is made as the signed-in person, and a job has none
        (as the applications' refresh, D-011); staff use Check status instead."""
        mode = self.env["ir.config_parameter"].sudo().get_str("mfi_lending_api.auth_mode") or "static"
        if mode == "token_exchange":
            return
        self.search(self._mfi_lending_open_domain(), limit=200)._mfi_lending_check()

    mfi_lending_command_ids = fields.One2many(
        "mfi.lending.command", compute="_compute_mfi_lending_command_ids", string="Requests sent",
        help="What Odoo sent to the lending service for this client, values masked, newest first.")

    def _compute_mfi_lending_command_ids(self):
        Command = self.env["mfi.lending.command"]
        allowed = Command.has_access("read")
        for partner in self:
            partner.mfi_lending_command_ids = Command.search(
                [("res_model", "=", "res.partner"), ("res_id", "=", partner.id)], limit=50) \
                if allowed and partner.id else Command

    def _mfi_lending_state(self):
        """The client's state in the lending service, read live; None if it can't be read
        (the service then refuses an application itself, with client_not_active)."""
        self.ensure_one()
        if not self.mfi_lending_client_id:
            return None
        try:
            return LendingClient.for_request(self.env).get_client(self.mfi_lending_client_id).data.get("state")
        except LendingError:
            return None

    @api.model
    def mfi_lending_list(self, state=None, cursor=None, limit=50):
        """The lending service's clients, live, with the Odoo client each is linked to."""
        self._mfi_lending_check_reader()
        try:
            page = LendingClient.for_request(self.env).list_clients(
                limit=min(int(limit or 50), 200), cursor=cursor or None, state=state or None).data
        except LendingError as error:
            return failure(self.env, error)
        ids = [item["id"] for item in page.get("items") or []]
        linked = {p.mfi_lending_client_id: {"id": p.id, "clientNo": p.mfi_client_no, "name": p.display_name}
                  for p in self.search([("mfi_lending_client_id", "in", ids)])}
        for item in page.get("items") or []:
            item["odoo"] = linked.get(item["id"])
        return {"ok": True, "page": page}
