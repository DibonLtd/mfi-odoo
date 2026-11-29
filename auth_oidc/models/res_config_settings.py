# Dibon addition to the 20.0 port: each way in on the login page can be hidden on
# its own. Hidden is never removed: /web/login?login_form=1 shows them all.

from odoo import fields, models

HIDE_PASSWORD_PARAM = "auth_oidc.hide_password_login"
HIDE_PASSKEY_PARAM = "auth_oidc.hide_passkey_login"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    auth_oidc_hide_password = fields.Boolean(
        string="Hide password login",
        config_parameter=HIDE_PASSWORD_PARAM,
        help="The login page does not show the email and password form. It still "
        "works, and shows at /web/login?login_form=1. It is never hidden while no "
        "provider is shown, so nobody is locked out.",
    )
    auth_oidc_hide_passkey = fields.Boolean(
        string="Hide passkey login",
        config_parameter=HIDE_PASSKEY_PARAM,
        help="The login page does not show the passkey button. Passkeys still work, "
        "and the button shows at /web/login?login_form=1.",
    )
