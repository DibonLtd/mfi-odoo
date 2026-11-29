# Dibon addition to the 20.0 port: the login page can show only the OpenID Connect
# providers. The other ways in stay installed and are only hidden.

from odoo import fields, models

SSO_ONLY_PARAM = "auth_oidc.sso_only"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    auth_oidc_sso_only = fields.Boolean(
        string="Single sign-on only",
        config_parameter=SSO_ONLY_PARAM,
        help="The login page shows only the OpenID Connect providers (Keycloak). The "
        "password form, passkeys and other providers are hidden, not removed: "
        "an administrator still reaches them at /web/login?login_form=1.",
    )
