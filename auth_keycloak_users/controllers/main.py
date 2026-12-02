"""The login page with "Keycloak sign-in only" on: the Keycloak button alone.

The email and password form, the passkey button, sign-up, reset and any other
provider (Odoo.com) are hidden; only the provider chosen in Settings shows.
/web/login?login_form=1 still shows the form, for administrators (the server
refuses a password from anyone else: models/res_users.py). Never hidden while no
provider is shown, so nobody is locked out.
"""

from urllib.parse import urlencode

from odoo.http import request, route

from odoo.addons.auth_oidc import session as keys
from odoo.addons.auth_oidc.controllers.main import OpenIDLogin
from odoo.addons.web.controllers.session import Session

from ..services.keycloak_admin import PREFIX, SSO_ONLY_PARAM, TOKEN_RE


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


class KeycloakSignOut(Session):
    """Signing out of Odoo ends the Keycloak session too, so the Keycloak button
    doesn't sign the person straight back in without a password.

    Keycloak's end-session address (RP-initiated logout) is the realm's
    ``.../protocol/openid-connect/logout``; it sends the person back to Odoo's login
    page, which must be in the ``odoo`` client's "Valid post logout redirect URIs".
    """

    @route()
    def logout(self, redirect="/odoo"):
        provider_id = request.session.get(keys.PROVIDER)
        id_token = request.session.get(keys.ID_TOKEN)
        response = super().logout(redirect=redirect)
        url = provider_id and keycloak_logout_url(request.env, provider_id, id_token,
                                                  request.httprequest.url_root + "web/login")
        return request.redirect(url, 303, local=False) if url else response


def keycloak_logout_url(env, provider_id, id_token, back_to):
    provider = env["auth.oauth.provider"].sudo().browse(provider_id).exists()
    match = provider and TOKEN_RE.match(provider.token_endpoint or "")
    if not match:
        return None
    params = {"client_id": provider.client_id, "post_logout_redirect_uri": back_to}
    if id_token:
        params["id_token_hint"] = id_token  # without it Keycloak asks "Do you want to log out?"
    return f"{match.group(1)}/realms/{match.group(2)}/protocol/openid-connect/logout?{urlencode(params)}"
