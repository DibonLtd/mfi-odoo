"""The login page with "Keycloak sign-in only" on: nobody stops on Odoo's own page. A visit to
/web/login goes straight to Keycloak's sign-in page (KeycloakOnlyLogin.web_login), so staff see one
sign-in page, not a page with one button and then another. Odoo's page still shows, with the Keycloak
button alone, where there is something to read: a sign-in error (?oauth_error=, ?error=).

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

SIGNED_OUT = "/auth_keycloak_users/signed_out"
PENDING_LOGOUT = "auth_keycloak_users.logout_url"  # Keycloak's end-session address, between the two steps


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

    @route()
    def web_login(self, *args, **kw):
        response = super().web_login(*args, **kw)
        url = self._straight_to_keycloak(kw, response)
        return request.redirect(url, 303, local=False) if url else response

    def _straight_to_keycloak(self, kw, response):
        """The Keycloak provider's sign-in address, when Odoo's login page would only show its button.
        None for the administrators' way in (?login_form=1), a posted form, an error to show, someone
        already signed in, Keycloak sign-in only off, a caller that is not a browser asking for a page
        (a deploy's or monitor's health check gets the page, 200, not a redirect), or anything but
        exactly one provider shown. The
        address is the one the page's button would carry (auth_oidc: this attempt's PKCE and nonce, and
        the page asked for afterwards in its state)."""
        if not getattr(response, "is_qweb", False) or request.httprequest.method != "GET":
            return None
        if kw.get("login_form") or kw.get("error") or kw.get("oauth_error") or request.session.uid:
            return None
        if "text/html" not in request.httprequest.headers.get("Accept", ""):
            return None
        if not request.env["ir.config_parameter"].sudo().get_bool(SSO_ONLY_PARAM):
            return None
        providers = response.qcontext.get("providers") or []
        return providers[0].get("auth_link") if len(providers) == 1 else None


class KeycloakSignOut(Session):
    """Signing out of Odoo ends the Keycloak session too, so the Keycloak button
    doesn't sign the person straight back in without a password.

    Keycloak's end-session address (RP-initiated logout) is the realm's
    ``.../protocol/openid-connect/logout``. Keycloak refuses the whole sign-out, and the
    session stays, if it is sent a return address the client hasn't registered. So
    the return to Odoo's login page is sent only when "Return to Odoo after signing
    out" is on (the address registered in the client's "Valid post logout redirect
    URIs"); otherwise Keycloak ends the session and shows its own "logged out" page.
    """

    @route()
    def logout(self, redirect="/odoo"):
        provider_id = request.session.get(keys.PROVIDER)
        id_token = request.session.get(keys.ID_TOKEN)
        response = super().logout(redirect=redirect)
        back_to = None
        if request.env["ir.config_parameter"].sudo().get_bool(PREFIX + "logout_return"):
            back_to = request.httprequest.url_root + "web/login"
        url = provider_id and keycloak_logout_url(request.env, provider_id, id_token, back_to)
        if not url:
            return response
        if request.httprequest.headers.get("Sec-Fetch-Mode") in (None, "navigate"):
            return request.redirect(url, 303, local=False)
        # Odoo 20's "Log out" is a fetch() that follows redirects and then moves the page to where it
        # ended (web/static/src/webclient/user_menu/user_menu_items.js, post(..., "url")). Keycloak's
        # end-session page sends no CORS headers, so a redirect there fails the fetch: the click does
        # nothing, and the Keycloak session stays. So the fetch ends on our own page (SIGNED_OUT), and
        # the browser's navigation to it goes on to Keycloak. The address, with the ID token, is kept in
        # the (new, signed-out) session: never in an Odoo URL.
        request.session[PENDING_LOGOUT] = url
        return request.redirect(SIGNED_OUT, 303)

    @route(SIGNED_OUT, type="http", auth="none", methods=["GET"])
    def keycloak_signed_out(self):
        """The fetch's end (204), then the page's: on to Keycloak's end-session address."""
        if request.httprequest.headers.get("Sec-Fetch-Mode") not in (None, "navigate"):
            return request.make_response("", status=204)
        url = request.session.pop(PENDING_LOGOUT, None)
        return request.redirect(url, 303, local=False) if url else request.redirect("/web/login", 303)


def keycloak_logout_url(env, provider_id, id_token, back_to):
    provider = env["auth.oauth.provider"].sudo().browse(provider_id).exists()
    match = provider and TOKEN_RE.match(provider.token_endpoint or "")
    if not match:
        return None
    params = {"client_id": provider.client_id}
    if back_to:
        params["post_logout_redirect_uri"] = back_to
    if id_token:
        params["id_token_hint"] = id_token  # without it Keycloak asks "Do you want to log out?"
    return f"{match.group(1)}/realms/{match.group(2)}/protocol/openid-connect/logout?{urlencode(params)}"
