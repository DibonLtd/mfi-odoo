"""Keycloak permissions: the client roles each service defines (D-027, layer 1).

A service's code owns its permissions: the lending service's ``Permission`` enum
names the ``lending`` client roles (client.read, client.create...), and
those roles are created in Keycloak with the service. Odoo only reads them, so an
access role can include them. Nothing here creates, renames or deletes a
permission.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services.keycloak_admin import PREFIX, KeycloakAdmin, KeycloakError, Settings


class KeycloakRole(models.Model):
    _name = "keycloak.role"
    _description = "Keycloak permission (a service's client role)"
    _order = "client_id, name"

    client_id = fields.Char("Service", required=True, readonly=True,
                            help="The Keycloak client (service) that defines the permission, e.g. lending.")
    name = fields.Char("Permission", required=True, readonly=True)
    description = fields.Char(readonly=True)
    keycloak_id = fields.Char(readonly=True, required=True)
    missing = fields.Boolean("No longer in Keycloak", readonly=True,
                             help="The service no longer defines it. Access roles that include it lose it "
                                  "the next time they are published.")
    access_role_ids = fields.Many2many("keycloak.access.role", "keycloak_access_role_permission_rel",
                                       "permission_id", "access_role_id", "In access roles", readonly=True)

    _role_unique = models.Constraint("unique(client_id, name)", "This permission is already listed.")

    @api.depends("client_id", "name")
    def _compute_display_name(self):
        for role in self:
            role.display_name = f"{role.client_id}: {role.name}"

    @api.model
    def _admin(self):
        settings = Settings.load(self.env)
        if not settings.enabled:
            raise UserError(self.env._("Creating users in Keycloak is switched off in Settings."))
        try:
            return KeycloakAdmin(settings)
        except KeycloakError as error:
            raise UserError(str(error)) from None

    def action_load_from_keycloak(self):
        """Read the permissions of the services listed in Settings. New ones are added,
        descriptions updated, and ones a service dropped marked; nothing is deleted."""
        # A list header button: called on the list's records (possibly none), not on the model.
        self = self.browse()
        admin = self._admin()
        params = self.env["ir.config_parameter"].sudo()
        clients = [c.strip() for c in (params.get_str(PREFIX + "role_clients") or "").split(",") if c.strip()]
        if not clients:
            raise UserError(self.env._("List the services (Keycloak clients) in Settings first, e.g. lending."))
        seen = self.browse()
        try:
            for client in clients:
                for role in admin.roles(client):
                    record = self.search([("client_id", "=", client), ("name", "=", role["name"])], limit=1)
                    values = {"keycloak_id": role["id"], "description": role.get("description") or False,
                              "missing": False}
                    if record:
                        record.write(values)
                    else:
                        record = self.create(dict(values, client_id=client, name=role["name"]))
                    seen |= record
        except KeycloakError as error:
            raise UserError(str(error)) from None
        gone = self.search([("missing", "=", False)]) - seen
        gone.write({"missing": True})
        gone.access_role_ids._keycloak_publish()
        self.env["keycloak.access.role"].with_context(active_test=False).search(
            [("permission_keys", "!=", False)])._attach_permission_keys()
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                           "message": self.env._("%s permissions loaded from Keycloak.", len(seen))}}
