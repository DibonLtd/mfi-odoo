from odoo import models
from odoo.exceptions import UserError


class ResGroups(models.Model):
    _inherit = "res.groups"

    def write(self, vals):
        """Members or implied groups changed from the group's side (an access role's
        "Held by" is its group's members): conflicts are checked and Keycloak follows."""
        watched = {"user_ids", "implied_ids"} & vals.keys()
        before = self.all_user_ids if watched else self.env["res.users"]
        if "user_ids" in vals and not self.env.context.get("keycloak_access_approved") \
                and self.env["ir.config_parameter"].sudo().get_bool("auth_keycloak_users.approval_required") \
                and self & self.env["res.users"]._access_role_groups():
            raise UserError(self.env._("Access roles change only through an approved request: "
                                       "use Request access change on the person."))
        result = super().write(vals)
        if watched and self.env["keycloak.access.role"].sudo().with_context(active_test=False).search_count(
                [("group_id", "in", (self | self.all_implied_by_ids).ids)], limit=1):
            users = before | self.all_user_ids
            users._check_access_role_conflicts()
            users._keycloak_sync_roles()
        return result
