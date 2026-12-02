from odoo import models


class ResGroups(models.Model):
    _inherit = "res.groups"

    def write(self, vals):
        """Members or implied groups changed from the group's side: Keycloak roles follow."""
        watched = {"user_ids", "implied_ids"} & vals.keys()
        before = self.all_user_ids if watched else self.env["res.users"]
        result = super().write(vals)
        if watched and self.env["keycloak.role"].sudo().search_count(
                [("group_ids", "in", (self | self.all_implied_by_ids).ids)], limit=1):
            (before | self.all_user_ids)._keycloak_sync_roles()
        return result
