from odoo import models


class ResGroups(models.Model):
    _inherit = "res.groups"

    def write(self, vals):
        """Members or implied groups changed from the group's side (an access role's
        "Held by" is its group's members): conflicts are checked and Keycloak follows."""
        watched = {"user_ids", "implied_ids"} & vals.keys()
        before = self.all_user_ids if watched else self.env["res.users"]
        result = super().write(vals)
        if watched and self.env["keycloak.access.role"].sudo().with_context(active_test=False).search_count(
                [("group_id", "in", (self | self.all_implied_by_ids).ids)], limit=1):
            users = before | self.all_user_ids
            users._check_access_role_conflicts()
            users._keycloak_sync_roles()
        return result
