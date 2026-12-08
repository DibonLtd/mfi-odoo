# Copyright 2016 ICTSTUDIO <http://www.ictstudio.eu>
# Copyright 2021 ACSONE SA/NV <https://acsone.eu>
# License: AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
# Port to 20.0 (Dibon): urllib instead of werkzeug.urls (gone in Werkzeug 3); PKCE
# verifier and nonce new for each sign-in and kept in the session (they were one
# fixed verifier per provider, and the nonce was never checked); after sign-in the
# provider's tokens go into the session only.

import base64
import hashlib
import json
import logging
import secrets
from urllib.parse import parse_qsl, urlencode

from odoo.http import request, route

from odoo.addons.auth_oauth.controllers.main import OAuthController, OAuthLogin

from .. import session as keys
from ..models.res_config_settings import HIDE_PASSKEY_PARAM, HIDE_PASSWORD_PARAM

_logger = logging.getLogger(__name__)

OIDC_FLOWS = ("id_token", "id_token_code")


class OpenIDLogin(OAuthLogin):
    def list_providers(self):
        providers = super().list_providers()
        pending = {}
        for provider in providers:
            flow = provider.get("flow")
            if flow in OIDC_FLOWS:
                params = dict(parse_qsl(provider["auth_link"].split("?", 1)[-1]))
                verifier = secrets.token_urlsafe(48)
                nonce = secrets.token_urlsafe()
                attempt = secrets.token_urlsafe(12)
                pending[attempt] = {"verifier": verifier, "nonce": nonce, "provider": provider["id"]}
                params["nonce"] = nonce
                # The attempt rides in the state, so the callback finds its own verifier and nonce
                # even when the login page was shown again (another tab) in between.
                state = json.loads(params.get("state") or "{}")
                state[keys.PKCE_ATTEMPT] = attempt
                params["state"] = json.dumps(state)
                # response_type
                if flow == "id_token":
                    # https://openid.net/specs/openid-connect-core-1_0.html
                    # #ImplicitAuthRequest
                    params["response_type"] = "id_token token"
                elif flow == "id_token_code":
                    # https://openid.net/specs/openid-connect-core-1_0.html#AuthRequest
                    params["response_type"] = "code"
                # PKCE (https://tools.ietf.org/html/rfc7636)
                params["code_challenge"] = base64.urlsafe_b64encode(
                    hashlib.sha256(verifier.encode("ascii")).digest()
                ).rstrip(b"=").decode("ascii")
                params["code_challenge_method"] = "S256"
                # scope
                if provider.get("scope"):
                    if "openid" not in provider["scope"].split():
                        _logger.error("openid connect scope must contain 'openid'")
                    params["scope"] = provider["scope"]
                # auth link that the user will click
                provider["auth_link"] = "{}?{}".format(
                    provider["auth_endpoint"], urlencode(params)
                )
            # never handed to the login page
            provider.pop("client_secret", None)
            provider.pop("code_verifier", None)
        if pending and request:
            kept = dict(request.session.get(keys.PKCE) or {})
            kept = {k: v for k, v in kept.items() if isinstance(v, dict) and "provider" in v}  # older layout dropped
            kept.update(pending)
            request.session[keys.PKCE] = dict(list(kept.items())[-keys.PKCE_KEEP:])
        return providers


    @route()
    def web_login(self, *args, **kw):
        response = super().web_login(*args, **kw)
        if response.is_qweb:
            response.qcontext.update(self._login_page_choices(kw, response.qcontext.get("providers") or []))
        return response

    def _login_page_choices(self, kw, providers):
        """What the login page hides (Dibon): each way in on its own. Nothing is
        hidden when the full page is asked for (an administrator's way in) or after
        a posted password form (a failed attempt)."""
        if kw.get("login_form") or request.httprequest.method == "POST":
            return {}
        params = request.env["ir.config_parameter"].sudo()
        shown = [p for p in providers if p.get("login_visible", True)]
        return {
            "providers": shown,
            # Never hide the form while no provider is left to sign in with.
            "hide_password": bool(shown) and params.get_bool(HIDE_PASSWORD_PARAM),
            "hide_passkey": params.get_bool(HIDE_PASSKEY_PARAM),
        }


class OpenIDController(OAuthController):
    @route()
    def signin(self, **kw):
        response = super().signin(**kw)
        tokens = getattr(request, "_auth_oidc_tokens", None)
        if tokens and request.session.uid:
            request.session.update(tokens)
        request.session.pop(keys.PKCE, None)
        return response
