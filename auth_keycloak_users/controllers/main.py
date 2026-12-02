"""The login page with "Keycloak sign-in only" on: the Keycloak button alone.

The email and password form, the passkey button, sign-up, reset and any other
provider (Odoo.com) are hidden; only the provider chosen in Settings shows.
/web/login?login_form=1 still shows the form, for administrators (the server
refuses a password from anyone else: models/res_users.py). Never hidden while no
provider is shown, so nobody is locked out.
"""

from odoo.http import request

from odoo.addons.auth_oidc.controllers.main import OpenIDLogin

from ..services.keycloak_admin import PREFIX, SSO_ONLY_PARAM


class KeycloakOnlyLogin(OpenIDLogin):
    def _login_page_choices(self, kw, providers):
        choices = super()._login_page_choices(kw, providers)
        if not choices or not request.env["ir.config_parameter"].sudo().get_bool(SSO_ONLY_PARAM):
            return choices
        params = request.env["ir.config_parameter"].sudo()
        keycloak_id = params.get_int(PREFIX + "provider_id")
        shown = [p for p in choices["providers"] if p["id"] == keycloak_id] or choices["providers"]
        return dict(choices, providers=shown, hide_password=bool(shown), hide_passkey=True,
                    signup_enabled=False, reset_password_enabled=False)
