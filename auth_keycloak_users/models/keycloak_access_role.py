"""Access roles: the institution's roles, defined once, in Odoo (D-027, layer 2).

An access role is a job's bundle of rights, named as in the institution's
position-to-roles table (finance-main handbook HB-10): credit-officer, committee,
finance, auditor... Each one says, in one place:

- the **Odoo groups** it gives. The role has an Odoo group of its own that implies
  them, so holding the role gives the groups and losing it takes them away, by
  Odoo's own group mechanism;
- the **service permissions** it gives (keycloak.role: e.g. lending
  client.submit). Odoo publishes the role to Keycloak as a **realm role** with that
  key, a composite of those permissions. A token then carries the role's key in
  ``realm_access.roles`` (read by the approval engine) and the permissions in
  ``resource_access.<service>.roles`` (read by the service: lending keeps no map);
- the roles it is **never held with** (HB-11): Odoo refuses a user both.

Who holds a role is decided in Odoo (layer 3): on the role ("Held by") or on the
user ("Access roles"). Odoo maps the realm role to the user in Keycloak
(res_users._keycloak_sync_roles). Roles made by hand in Keycloak are never touched:
the realm roles Odoo owns carry the attribute managed-by=odoo.

Until the approval engine exists, Odoo grants directly; access-keycloak §6 asks
for a second person's approval of each grant (D-027, consequences).
"""

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..services.keycloak_admin import ROLE_KEY_RE, KeycloakAdmin, KeycloakError, Settings

_logger = logging.getLogger(__name__)


class KeycloakAccessRole(models.Model):
    _name = "keycloak.access.role"
    _description = "Access role"
    _order = "sequence, name"

    sequence = fields.Integer(default=10)
    name = fields.Char("Access role", required=True, translate=True, help="As the institution names it: Credit officer.")
    key = fields.Char(
        "Key", required=True, copy=False,
        help="The realm role's name in Keycloak, as in the position-to-roles table (HB-10): credit-officer. "
             "Lower case letters, digits and hyphens. It can't change once published.")
    description = fields.Text(help="What the role allows, in a sentence. Sent to Keycloak as the role's description.")
    active = fields.Boolean(default=True)
    group_id = fields.Many2one("res.groups", "Odoo group", required=True, readonly=True, ondelete="restrict",
                               copy=False, help="Held by the role's holders; implies the Odoo groups below.")
    implied_group_ids = fields.Many2many(
        related="group_id.implied_ids", readonly=False, string="Odoo groups",
        help="What the role gives in Odoo. Holders get these groups (and the groups they imply).")
    permission_ids = fields.Many2many(
        "keycloak.role", "keycloak_access_role_permission_rel", "access_role_id", "permission_id",
        "Service permissions", domain=[("missing", "=", False)],
        help="What the role gives in the services (e.g. lending client.submit). Load them from "
             "Keycloak first: Keycloak permissions.")
    permission_keys = fields.Char(
        "Permissions to include once loaded",
        help="For roles shipped as data: service:permission pairs separated by spaces "
             "(lending:client.read). Included the first time they are loaded from Keycloak, then "
             "cleared; from then on the Service permissions tab is the role's only list.")
    user_ids = fields.Many2many(related="group_id.user_ids", readonly=False, string="Held by",
                                domain=[("share", "=", False)])
    user_count = fields.Integer(compute="_compute_user_count", string="Holders")
    conflict_ids = fields.Many2many(
        "keycloak.access.role", "keycloak_access_role_conflict_rel", "role_id", "conflict_id", "Never held with",
        help="Roles one person may not hold together (HB-11), e.g. administrator and access-approver. "
             "Set on one side, it applies both ways.")
    keycloak_state = fields.Selection([("draft", "Not published"), ("published", "Published"),
                                       ("failed", "Not published: see the error")], "In Keycloak",
                                      default="draft", readonly=True, copy=False)
    keycloak_error = fields.Char(readonly=True, copy=False)

    _key_unique = models.Constraint("unique(key)", "Another access role has this key.")

    @api.depends("group_id.user_ids")
    def _compute_user_count(self):
        for role in self:
            role.user_count = len(role.group_id.user_ids)

    @api.constrains("key")
    def _check_key(self):
        for role in self:
            if not ROLE_KEY_RE.fullmatch(role.key or ""):
                raise ValidationError(self.env._(
                    "The key is the role's name in Keycloak: lower case letters, digits and hyphens, "
                    "starting with a letter, e.g. credit-officer."))

    @api.constrains("conflict_ids")
    def _check_conflicts(self):
        for role in self:
            if role in role.conflict_ids:
                raise ValidationError(self.env._("A role can't conflict with itself."))
        self.group_id.all_user_ids._check_access_role_conflicts()

    # ------------------------------------------------------------------
    # The role's own Odoo group
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("group_id"):
                vals["group_id"] = self.env["res.groups"].sudo().create({
                    "name": self.env._("Access role: %s", vals.get("name") or vals.get("key")),
                    "comment": self.env._("Held by the holders of the access role %s. Managed from "
                                          "Settings → Users & Companies → Access roles.", vals.get("key")),
                }).id
        roles = super().create(vals_list)
        roles._keycloak_publish()
        roles.group_id.all_user_ids._keycloak_sync_roles(changed_access_roles=roles)
        return roles

    def write(self, vals):
        published = self.filtered(lambda r: r.keycloak_state == "published")
        if "key" in vals and any(r.key != vals["key"] for r in published):
            raise UserError(self.env._(
                "A published role's key can't change: people's sign-ins and the approval chains use it. "
                "Make a new role instead and move its holders."))
        before = self.group_id.all_user_ids
        result = super().write(vals)
        if "name" in vals:
            for role in self:
                role.group_id.sudo().name = self.env._("Access role: %s", role.name)
        if {"key", "description", "permission_ids", "active"} & vals.keys():
            self._keycloak_publish()
        # "Held by" (user_ids) is the group's membership: res_groups.write follows it.
        if {"active", "key"} & vals.keys():
            (before | self.group_id.all_user_ids)._keycloak_sync_roles(changed_access_roles=self)
        return result

    def unlink(self):
        if self.group_id.user_ids:
            raise UserError(self.env._("Take the role from its holders first, or archive it."))
        settings = Settings.load(self.env)
        if settings.enabled and settings.roles_enabled:
            try:
                admin = KeycloakAdmin(settings)
                for role in self.filtered(lambda r: r.keycloak_state == "published"):
                    admin.delete_realm_role(role.key)
            except KeycloakError as error:
                raise UserError(self.env._("Keycloak did not delete the role: %s", error)) from None
        groups = self.group_id
        result = super().unlink()
        groups.sudo().unlink()
        return result

    # ------------------------------------------------------------------
    # Keycloak
    # ------------------------------------------------------------------

    def _attach_permission_keys(self):
        """Include the permissions named in permission_keys that are now loaded, once."""
        Permission = self.env["keycloak.role"].sudo()
        for role in self.sudo().filtered("permission_keys"):
            wanted = set(role.permission_keys.split())
            found = Permission.search([("missing", "=", False)]).filtered(
                lambda p: f"{p.client_id}:{p.name}" in wanted)
            left = wanted - {f"{p.client_id}:{p.name}" for p in found}
            role.write({"permission_ids": [(4, p.id) for p in found], "permission_keys": " ".join(sorted(left)) or False})

    def _keycloak_publish(self):
        """Create or update each role's realm role in Keycloak, with its description and
        exactly its permissions. An archived role keeps its realm role (people lose it)."""
        settings = Settings.load(self.env)
        if not (settings.enabled and settings.roles_enabled) or not self:
            return
        try:
            admin = KeycloakAdmin(settings)
        except KeycloakError as error:
            self.sudo().write({"keycloak_state": "failed", "keycloak_error": str(error)})
            return
        for role in self.sudo():
            try:
                admin.put_realm_role(role.key, role.description or role.name)
                wanted = [{"id": p.keycloak_id, "name": p.name} for p in role.permission_ids if not p.missing]
                added, removed = admin.set_composites(role.key, wanted)
            except KeycloakError as error:
                role.with_context(keycloak_skip=True).write({"keycloak_state": "failed", "keycloak_error": str(error)})
                continue
            if added or removed:
                _logger.info("keycloak access role %s: +%s -%s", role.key,
                             [r["name"] for r in added], [r["name"] for r in removed])
            role.with_context(keycloak_skip=True).write({"keycloak_state": "published", "keycloak_error": False})

    def action_publish(self):
        settings = Settings.load(self.env)
        if not (settings.enabled and settings.roles_enabled):
            raise UserError(self.env._("Switch on \"Give Keycloak roles from access roles\" in Settings first."))
        self._keycloak_publish()
        failed = self.filtered(lambda r: r.keycloak_state == "failed")
        if failed:
            raise UserError(failed[0].keycloak_error)
        self.group_id.all_user_ids._keycloak_sync_roles(changed_access_roles=self)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "message": self.env._("Published to Keycloak.")}}

    def action_publish_all(self):
        """Publish every role and bring every linked user in line: after first setting up,
        or to repair anything changed by hand in Keycloak."""
        # A list header button: called on the list's records (possibly none), not on the model.
        self = self.browse()
        roles = self.with_context(active_test=False).search([])
        roles.action_publish()
        users = self.env["res.users"].sudo().search([("oauth_uid", "!=", False), ("share", "=", False)])
        users._keycloak_sync_roles(changed_access_roles=roles)
        failed = users.filtered("keycloak_roles_pending")
        message = (self.env._("%(roles)s roles published; %(users)s users brought in line.",
                              roles=len(roles), users=len(users)) if not failed else
                   self.env._("%(done)s users done, %(failed)s not: see their Keycloak error. Odoo retries.",
                              done=len(users) - len(failed), failed=len(failed)))
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "warning" if failed else "success", "message": message}}
