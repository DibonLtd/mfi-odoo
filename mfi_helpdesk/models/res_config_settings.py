from odoo import fields, models

TEAM_PARAM = "mfi_helpdesk.team_id"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    mfi_helpdesk_team_id = fields.Many2one(
        "helpdesk.team", "Team for lending service tickets", config_parameter=TEAM_PARAM,
        help="Tickets the lending service opens go to this team. Empty: the first team.")
