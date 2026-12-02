"""Keycloak roles given by Odoo groups: configured here, applied in Keycloak.

Load the roles from Keycloak once (realm roles, and the roles of the clients named
in Settings), then tick which Odoo groups give each role. From then on Odoo is the
source for those roles: a linked user in one of the groups has the role in
Keycloak; a user in none of them does not. A role with no Odoo group is never
touched, so roles given by hand in Keycloak stay as they are.

Note: access-keycloak §6 asks for a second person's approval before a role is
granted; this mapping grants directly, for as long as that approval does not exist.
"""

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.keycloak_admin import KeycloakAdmin, KeycloakError, Settings

_logger = logging.getLogger(__name__)


class KeycloakRole(models.Model):
    _name = "keycloak.role"
    _description = "Keycloak role given by Odoo groups"
    _order = "client_id, name"

    client_id = fields.Char("Keycloak client", readonly=True,
                            help="Empty for a realm role; otherwise the client the role belongs to.")
    name = fields.Char("Role", required=True, readonly=True)
    description = fields.Char(readonly=True)
    keycloak_id = fields.Char(readonly=True, required=True)
    group_ids = fields.Many2many(
        "res.groups", "keycloak_role_res_groups_rel", "role_id", "group_id", "Given to members of",
        help="Users in any of these groups (directly or through an implied group) get the role in Keycloak. "
             "Leave empty to leave the role alone.")
    missing = fields.Boolean("No longer in Keycloak", readonly=True)

    _role_unique = models.UniqueIndex("(COALESCE(client_id, ''), name)", "This role is already listed.")

    @api.depends("client_id", "name")
    def _compute_display_name(self):
        for role in self:
            role.display_name = f"{role.client_id}: {role.name}" if role.client_id else role.name

    # ------------------------------------------------------------------
    # Changes to the mapping apply to the users concerned
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        roles = super().create(vals_list)
        roles.group_ids.all_user_ids._keycloak_sync_roles()
        return roles

    def write(self, vals):
        before = self.group_ids.all_user_ids if "group_ids" in vals else self.env["res.users"]
        result = super().write(vals)
        if "group_ids" in vals:
            (before | self.group_ids.all_user_ids)._keycloak_sync_roles(changed_roles=self)
        return result

    def unlink(self):
        users = self.group_ids.all_user_ids
        self.write({"group_ids": [(5,)]})  # take the roles back first
        result = super().unlink()
        users.exists()._keycloak_sync_roles()
        return result

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------

    @api.model
    def _admin(self):
        settings = Settings.load(self.env)
        if not settings.enabled:
            raise UserError(self.env._("Creating users in Keycloak is switched off in Settings."))
        try:
            return KeycloakAdmin(settings)
        except KeycloakError as error:
            raise UserError(str(error)) from None

    @api.model
    def action_load_from_keycloak(self):
        """Add the realm's roles and the listed clients' roles; update descriptions; mark
        roles Keycloak no longer has. Nothing is deleted and no mapping changes."""
        admin = self._admin()
        params = self.env["ir.config_parameter"].sudo()
        clients = [c.strip() for c in (params.get_str("auth_keycloak_users.role_clients") or "").split(",")
                   if c.strip()]
        seen = self.browse()
        try:
            for client in [None, *clients]:
                for role in admin.roles(client):
                    record = self.with_context(active_test=False).search(
                        [("client_id", "=", client or False), ("name", "=", role["name"])], limit=1)
                    values = {"keycloak_id": role["id"], "description": role.get("description") or False,
                              "missing": False}
                    if record:
                        record.write(values)
                    else:
                        record = self.create(dict(values, client_id=client or False, name=role["name"]))
                    seen |= record
        except KeycloakError as error:
            raise UserError(str(error)) from None
        (self.search([]) - seen).write({"missing": True})
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                           "message": self.env._("%s roles loaded from Keycloak.", len(seen))}}

    @api.model
    def action_apply_to_all_users(self):
        self._admin()
        users = self.env["res.users"].sudo().search([("oauth_uid", "!=", False), ("share", "=", False)])
        users._keycloak_sync_roles()
        failed = users.filtered("keycloak_roles_pending")
        message = (self.env._("Roles applied to %s users.", len(users) - len(failed)) if not failed else
                   self.env._("%(done)s users done, %(failed)s not: see their Keycloak error. Odoo retries.",
                              done=len(users) - len(failed), failed=len(failed)))
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "warning" if failed else "success", "message": message}}
