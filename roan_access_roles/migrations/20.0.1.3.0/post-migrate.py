"""No role conflicts for now (Roan, 10 Dec 2026): anyone may hold any roles together.
The roles were loaded once (noupdate), so the conflicts are cleared here."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    roles = env["ir.model.data"].search([
        ("module", "=", "roan_access_roles"), ("model", "=", "keycloak.access.role"),
    ]).mapped("res_id")
    env["keycloak.access.role"].browse(roles).exists().write({"conflict_ids": [(5, 0, 0)]})
