"""Staff accounts are created in Odoo, and Keycloak follows (access-keycloak §6).

- A new internal user gets a Keycloak user with the same username, and only the
  roles of the access roles it holds, linked by its id (the ``sub`` Odoo signs in with), and an email to
  verify the address and choose a password. The invitation lapses after 72 hours.
- Archiving a user disables the Keycloak user and signs it out everywhere (K6);
  restoring the user enables it again.
- Keycloak roles follow the access roles a person holds (keycloak_access_role.py,
  D-027), each change approved by a second person when that is switched on (D-028).

Nothing here stops Odoo's own work when Keycloak can't be reached: the user is
saved, the failure is shown on the user, and a scheduled action retries.
"""

import logging

from odoo import api, fields, models
from odoo.exceptions import AccessDenied, UserError, ValidationError

from ..services.keycloak_admin import SSO_ONLY_PARAM, KeycloakAdmin, KeycloakError, Settings

_logger = logging.getLogger(__name__)

STATES = [
    ("none", "Not in Keycloak"),
    ("invited", "Invited"),
    ("linked", "In Keycloak"),
    ("failed", "Not created in Keycloak"),
    ("disabled", "Disabled in Keycloak"),
    ("disable_failed", "Not yet disabled in Keycloak"),
]


class ResUsers(models.Model):
    _inherit = "res.users"

    keycloak_state = fields.Selection(STATES, "Keycloak", default="none", readonly=True, copy=False)
    keycloak_error = fields.Char("Keycloak error", readonly=True, copy=False)
    keycloak_invited_at = fields.Datetime("Invitation sent", readonly=True, copy=False)
    keycloak_roles_pending = fields.Boolean("Keycloak roles not yet applied", readonly=True, copy=False)
    keycloak_roles_error = fields.Char("Keycloak roles error", readonly=True, copy=False)
    access_roles_need_approval = fields.Boolean(compute="_compute_access_roles_need_approval")
    access_role_ids = fields.Many2many(
        "keycloak.access.role", string="Access roles", compute="_compute_access_role_ids",
        inverse="_inverse_access_role_ids", compute_sudo=True,
        help="The institution's roles this person holds (Settings → Users & Companies → Access roles). "
             "Each gives Odoo groups and, in Keycloak, service permissions.")

    # ------------------------------------------------------------------
    # Odoo's own changes
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        return self._create_keycloak(vals_list)

    def _check_new_users(self):
        """Before anything goes to Keycloak: roles given at creation follow the same rules."""
        self._guard_access_role_change({})
        self._check_access_role_conflicts()

    def _create_keycloak(self, vals_list):
        settings = None if self.env.context.get("keycloak_skip") else Settings.load(self.env)
        if not (settings and settings.enabled):
            users = super().create(vals_list)
            users._check_new_users()
            return users
        # Keycloak's invitation replaces Odoo's own password email: one invitation, not two.
        users = super(ResUsers, self.with_context(no_reset_password=True)).create(vals_list)
        users._check_new_users()
        users.filtered(lambda u: not u.share and not u.oauth_uid)._keycloak_create(settings)
        return users.with_env(self.env)

    def write(self, vals):
        watched = "group_ids" in vals or "access_role_ids" in vals
        if watched:
            before = {user.id: user._held_access_roles().ids for user in self}
        result = super().write(vals)
        if watched:
            self._guard_access_role_change(before)
        if self.env.context.get("keycloak_skip"):
            return result
        if "active" in vals:
            settings = Settings.load(self.env)
            if settings.enabled:
                self._keycloak_set_enabled(settings, bool(vals["active"]))
        if "group_ids" in vals or "access_role_ids" in vals:
            self._check_access_role_conflicts()
        if "group_ids" in vals or "access_role_ids" in vals or vals.get("active"):
            self._keycloak_sync_roles()
        return result

    def unlink(self):
        settings = Settings.load(self.env)
        if settings.enabled and not self.env.context.get("keycloak_skip"):
            linked = self._keycloak_linked(settings).filtered(lambda u: u.keycloak_state != "disabled")
            linked._keycloak_set_enabled(settings, False)
            refused = linked.filtered(lambda u: u.keycloak_state != "disabled")
            if refused:
                raise UserError(self.env._(
                    "%(users)s could not be disabled in Keycloak, so they were not deleted: %(error)s",
                    users=", ".join(refused.mapped("login")), error=refused[0].keycloak_error))
        return super().unlink()

    # ------------------------------------------------------------------
    # Keycloak sign-in only
    # ------------------------------------------------------------------

    def _check_credentials(self, credential, env):
        """With "Keycloak sign-in only" on, an Odoo password or passkey signs in
        administrators only. Keycloak sign-in (oauth) and API keys are untouched."""
        auth_info = super()._check_credentials(credential, env)
        if auth_info.get("auth_method") in ("password", "passkey") and not self.env.user._is_system() \
                and self.env["ir.config_parameter"].sudo().get_bool(SSO_ONLY_PARAM):
            _logger.info("%s sign-in refused for res.users %s: Keycloak sign-in only",
                         auth_info["auth_method"], self.env.uid)
            raise AccessDenied()
        return auth_info

    # ------------------------------------------------------------------
    # Keycloak
    # ------------------------------------------------------------------

    def _keycloak_linked(self, settings):
        return self.filtered(lambda u: u.oauth_uid and u.oauth_provider_id == settings.provider)

    def _keycloak_note(self, values):
        self.sudo().with_context(keycloak_skip=True).write(values)

    def _keycloak_create(self, settings, invite=True):
        _ = self.env._
        try:
            admin = KeycloakAdmin(settings)
        except KeycloakError as error:
            self._keycloak_note({"keycloak_state": "failed", "keycloak_error": str(error)})
            return
        for user in self:
            email = (user.email or (user.login if "@" in (user.login or "") else "")).strip()
            if not email:
                user._keycloak_note({"keycloak_state": "failed",
                                     "keycloak_error": _("An email address is needed for the invitation.")})
                continue
            first, _sep, last = (user.name or "").strip().partition(" ")
            try:
                with self.env.cr.savepoint():
                    keycloak_id, created = admin.create(user.login.strip().lower(), email, first, last or first)
                    other = self.sudo().with_context(active_test=False).search(
                        [("oauth_provider_id", "=", settings.provider.id), ("oauth_uid", "=", keycloak_id),
                         ("id", "!=", user.id)], limit=1)
                    if other:
                        raise KeycloakError(_("That Keycloak user is already linked to %s.", other.login))
                    user._keycloak_note({"oauth_provider_id": settings.provider.id, "oauth_uid": keycloak_id,
                                         "keycloak_state": "linked", "keycloak_error": False})
            except KeycloakError as error:
                user._keycloak_note({"keycloak_state": "failed", "keycloak_error": str(error)})
                continue
            _logger.info("keycloak user %s for res.users %s", "created" if created else "linked", user.id)
            user._keycloak_sync_roles()
            if not user.active:  # archived while Keycloak was unreachable
                user._keycloak_set_enabled(settings, False)
            elif created and invite:
                # The link is kept even if the email fails, so "Resend invitation" can send it later.
                try:
                    admin.invite(keycloak_id)
                except KeycloakError as error:
                    user._keycloak_note({"keycloak_error": _(
                        "Created in Keycloak, but the invitation email was not sent: %s Check the realm's "
                        "email settings in Keycloak, then use Resend Keycloak invitation.", error)})
                else:
                    user._keycloak_note({"keycloak_state": "invited",
                                         "keycloak_invited_at": fields.Datetime.now()})

    def _keycloak_set_enabled(self, settings, enabled):
        users = self._keycloak_linked(settings)
        if not users:
            return
        try:
            admin = KeycloakAdmin(settings)
        except KeycloakError as error:
            if not enabled:
                users._keycloak_note({"keycloak_state": "disable_failed", "keycloak_error": str(error)})
            return
        for user in users:
            try:
                admin.set_enabled(user.oauth_uid, enabled)
                if not enabled:
                    admin.sign_out(user.oauth_uid)
                user._keycloak_note({"keycloak_state": "linked" if enabled else "disabled", "keycloak_error": False})
            except KeycloakError as error:
                if enabled:
                    user._keycloak_note({"keycloak_error": str(error)})
                else:
                    user._keycloak_note({"keycloak_state": "disable_failed", "keycloak_error": str(error)})

    # ------------------------------------------------------------------
    # Roles from Odoo groups (keycloak.role)
    # ------------------------------------------------------------------

    def _keycloak_sync_roles(self, changed_access_roles=None):
        """Map, in Keycloak, exactly the realm roles of the access roles each linked user
        holds in Odoo (D-027). Only roles Odoo published are touched; a role made by
        hand in Keycloak is left alone. ``changed_access_roles``: roles just changed
        (archived, emptied), taken back even if no longer published."""
        settings = Settings.load(self.env)
        if not (settings.enabled and settings.roles_enabled) or self.env.context.get("keycloak_skip"):
            return
        users = self.sudo()._keycloak_linked(settings).filtered(lambda u: not u.share)
        Role = self.env["keycloak.access.role"].sudo().with_context(active_test=False)
        managed = Role.search([("keycloak_state", "=", "published")])
        if changed_access_roles:
            managed |= changed_access_roles.sudo()
        if not (users and managed):
            return
        try:
            admin = KeycloakAdmin(settings)
        except KeycloakError as error:
            users._keycloak_note({"keycloak_roles_pending": True, "keycloak_roles_error": str(error)})
            return
        keys = set(managed.mapped("key"))
        for user in users:
            wanted = set()
            if user.active:
                held = user._held_access_roles(managed)
                wanted = {r.key for r in held if r.active and r.keycloak_state == "published"}
            try:
                current = {r["name"]: r for r in admin.user_roles(user.oauth_uid)}
                add = []
                for key in wanted - current.keys():
                    role = admin.realm_role(key)
                    if not role:
                        raise KeycloakError(f"The role {key} is missing in Keycloak: publish the access roles again.")
                    add.append({"id": role["id"], "name": key})
                remove = [current[key] for key in (current.keys() & keys) - wanted]
                admin.add_roles(user.oauth_uid, add)
                admin.remove_roles(user.oauth_uid, remove)
            except KeycloakError as error:
                user._keycloak_note({"keycloak_roles_pending": True, "keycloak_roles_error": str(error)})
                continue
            if add or remove:
                _logger.info("keycloak realm roles for res.users %s: +%s -%s", user.id,
                             [r["name"] for r in add], [r["name"] for r in remove])
            if user.keycloak_roles_pending or user.keycloak_roles_error:
                user._keycloak_note({"keycloak_roles_pending": False, "keycloak_roles_error": False})

    # ------------------------------------------------------------------
    # Access roles held (D-027, layer 3)
    # ------------------------------------------------------------------

    def _compute_access_roles_need_approval(self):
        need = self.env["ir.config_parameter"].sudo().get_bool("auth_keycloak_users.approval_required")
        for user in self:
            user.access_roles_need_approval = need

    def _held_access_roles(self, roles=None):
        """The access roles this person holds: through the role itself (its group), or by
        having every group the role gives, picked one by one on the user form (e.g.
        Microfinance: Loan Officer). Both count alike for Keycloak, conflicts and approval.
        Groups every internal user has don't count, so a role is never held by default."""
        self.ensure_one()
        if roles is None:
            roles = self.env["keycloak.access.role"].sudo().search([])
        common = self.env["res.groups"]
        for xmlid in ("base.group_user", "base.group_user_regular"):  # every new group implies the latter
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                common |= group | group.all_implied_ids
        mine = self.sudo().all_group_ids

        def held(role):
            if role.group_id in mine:
                return True
            specific = role.sudo().implied_group_ids - common
            return bool(specific) and specific <= mine
        return roles.filtered(held)

    def _compute_access_role_ids(self):
        roles = self.env["keycloak.access.role"].sudo().search([])
        for user in self:
            user.access_role_ids = user._held_access_roles(roles)

    def _inverse_access_role_ids(self):
        roles = self.env["keycloak.access.role"].sudo().search([])
        for user in self:
            wanted = user.access_role_ids
            commands = [(4, r.group_id.id) for r in wanted if r.group_id not in user.group_ids]
            # Taking a role away also takes the groups it gives, when picked directly and not
            # given by another role kept.
            kept = (wanted.group_id | wanted.implied_group_ids)
            kept |= kept.all_implied_ids
            for role in roles - wanted:
                if role.group_id in user.group_ids:
                    commands.append((3, role.group_id.id))
                for group in (role.implied_group_ids & user.group_ids) - kept:
                    commands.append((3, group.id))
            if commands:
                user.group_ids = commands

    def _access_role_groups(self):
        return self.env["keycloak.access.role"].sudo().with_context(active_test=False).search([]).group_id

    def _guard_access_role_change(self, before):
        """With approval on, a person's access roles change only through an approved
        request (keycloak.access.request); ``before`` is {user id: role groups held}."""
        if not self.env.registry.ready or self.env.context.get("keycloak_access_approved") \
                or not self.env["ir.config_parameter"].sudo().get_bool(
                "auth_keycloak_users.approval_required"):
            return
        for user in self:
            if user._held_access_roles().ids != before.get(user.id, []):
                raise UserError(self.env._(
                    "Access roles change only through an approved request: use Request access change on %s.",
                    user.name))

    def _check_access_role_conflicts(self):
        """HB-11: refuse one person two roles that are never held together. Not while modules
        load: an upgrade must never fail on people's existing roles (fix them in the app)."""
        if not self.env.registry.ready:
            return
        roles = self.env["keycloak.access.role"].sudo().search([("conflict_ids", "!=", False)])
        for user in self.sudo():
            held = user._held_access_roles()
            for role in held & roles:
                clash = role.conflict_ids & held
                if clash:
                    raise ValidationError(self.env._(
                        "%(user)s can't hold both %(role)s and %(other)s: one person never holds them together.",
                        user=user.name, role=role.name, other=clash[0].name))

    # ------------------------------------------------------------------
    # Buttons and the scheduled retry
    # ------------------------------------------------------------------

    def _keycloak_settings(self):
        settings = Settings.load(self.env)
        if not settings.enabled:
            raise UserError(self.env._("Creating users in Keycloak is switched off in Settings."))
        return settings

    def action_keycloak_create(self):
        settings = self._keycloak_settings()
        self.filtered(lambda u: not u.share and not u.oauth_uid)._keycloak_create(settings)
        failed = self.filtered(lambda u: u.keycloak_state == "failed")
        if failed:
            raise UserError(failed[0].keycloak_error)

    def action_keycloak_check(self):
        """Look each internal user up in Keycloak and show what is there: link a user
        Keycloak already has (same username), and set the state from Keycloak's own
        record. Creates nothing and sends no email. For users that were in Keycloak
        before this module, and to repair the indicator after changes made in Keycloak."""
        settings = self._keycloak_settings()
        try:
            admin = KeycloakAdmin(settings)
        except KeycloakError as error:
            raise UserError(str(error)) from None
        counts = dict.fromkeys(("linked", "invited", "disabled", "none"), 0)
        for user in self.sudo().with_context(active_test=False).filtered(lambda u: not u.share):
            try:
                keycloak_id = user.oauth_uid if user.oauth_provider_id == settings.provider else None
                record = admin.user(keycloak_id) if keycloak_id else None
                if record is None:
                    found = admin.find(user.login.strip().lower())
                    record = admin.user(found) if found else None
            except KeycloakError as error:
                raise UserError(str(error)) from None
            if record is None:
                values = {"keycloak_state": "none"}
                if user.oauth_provider_id == settings.provider:
                    values.update(oauth_uid=False)  # the Keycloak user it pointed to is gone
            else:
                other = self.sudo().with_context(active_test=False).search(
                    [("oauth_provider_id", "=", settings.provider.id), ("oauth_uid", "=", record["id"]),
                     ("id", "!=", user.id)], limit=1)
                if other:
                    user._keycloak_note({"keycloak_error": self.env._(
                        "The Keycloak user %(login)s is already linked to %(other)s.",
                        login=record.get("username"), other=other.login)})
                    continue
                pending = set(record.get("requiredActions") or []) & {"UPDATE_PASSWORD", "VERIFY_EMAIL"}
                state = "disabled" if not record.get("enabled") else "invited" if pending else "linked"
                values = {"oauth_provider_id": settings.provider.id, "oauth_uid": record["id"],
                          "keycloak_state": state}
            values["keycloak_error"] = False
            counts[values["keycloak_state"]] += 1
            user._keycloak_note(values)
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            "message": self.env._(
                "Checked against Keycloak: %(linked)s in Keycloak, %(invited)s invited, %(disabled)s disabled, "
                "%(none)s not in Keycloak.", **counts)}}

    @api.model
    def action_keycloak_check_all(self):
        return self.search([("share", "=", False)]).action_keycloak_check()

    def action_request_access_change(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "keycloak.access.request", "view_mode": "form",
                "target": "current", "context": {"default_user_id": self.id}}

    def action_keycloak_invite(self):
        settings = self._keycloak_settings()
        admin = KeycloakAdmin(settings)
        for user in self._keycloak_linked(settings).filtered("active"):
            try:
                admin.invite(user.oauth_uid)
            except KeycloakError as error:
                raise UserError(str(error)) from None
            user._keycloak_note({"keycloak_state": "invited", "keycloak_invited_at": fields.Datetime.now(),
                                 "keycloak_error": False})
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "message": self.env._("Invitation sent.")}}

    @api.model
    def _cron_keycloak_retry(self):
        """Disable leavers Keycloak could not disable, create users it could not create,
        and apply roles it could not apply."""
        settings = Settings.load(self.env)
        if not settings.enabled:
            return
        Users = self.sudo().with_context(active_test=False)
        Users.search([("keycloak_state", "=", "disable_failed")])._keycloak_set_enabled(settings, False)
        Users.search([("keycloak_state", "=", "failed"), ("active", "=", True), ("share", "=", False),
                      ("oauth_uid", "=", False)], limit=50)._keycloak_create(settings)
        Users.search([("keycloak_roles_pending", "=", True)], limit=100)._keycloak_sync_roles()
