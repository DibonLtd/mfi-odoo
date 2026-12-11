"""Keycloak's admin REST API, the few calls Odoo needs to keep staff accounts in step.

Odoo signs in to Keycloak as a service account (client credentials). By default
that is the sign-in provider's own client (``odoo``) with the secret saved on the
provider; another client can be set in Settings. Either way the client needs
"Service accounts roles" switched on and the realm-management role ``manage-users``
(``view-users`` and ``query-users`` can't create a user or send an invitation).

The endpoints (Keycloak admin REST API, Users):

- ``POST   /admin/realms/{realm}/users``                              201, or 409 if taken
- ``GET    /admin/realms/{realm}/users?username=..&exact=true``         200
- ``PUT    /admin/realms/{realm}/users/{id}``                           204
- ``PUT    /admin/realms/{realm}/users/{id}/execute-actions-email``     204
- ``POST   /admin/realms/{realm}/users/{id}/logout``                    204

The base address and realm come from the sign-in provider's token address
(``https://sso.example/realms/<realm>/protocol/openid-connect/token``), so they
are set in one place. A separate admin client's secret is never in the database:
odoo.conf ``keycloak_admin_client_secret`` or the environment ``KEYCLOAK_ADMIN_CLIENT_SECRET``.

Logging names the method, the path template and the status, never a name or an
email address.
"""

import logging
import os
import re
import time
from dataclasses import dataclass

import requests

from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)

PREFIX = "auth_keycloak_users."
SSO_ONLY_PARAM = PREFIX + "sso_only"
TOKEN_RE = re.compile(r"^(https?://.+?)/realms/([^/]+)/protocol/openid-connect/token/?$")
TIMEOUT = (5, 15)
INVITE_ACTIONS = ["VERIFY_EMAIL", "UPDATE_PASSWORD"]
DEFAULT_LIFESPAN_HOURS = 72  # access-keycloak §6: an invitation lapses after 72 hours
MANAGED_BY, ODOO = "managed-by", "odoo"  # the attribute on realm roles Odoo owns
ROLE_KEY_RE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")  # an access role's realm role name: credit-officer


class KeycloakError(Exception):
    """Keycloak refused, or could not be reached. ``message`` is safe to show."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def secret():
    return odoo_config.get("keycloak_admin_client_secret") or os.environ.get("KEYCLOAK_ADMIN_CLIENT_SECRET") or ""


def transport(method, url, **kwargs):
    """The real network. Tests replace ``KeycloakAdmin.transport``."""
    try:
        return requests.request(method, url, timeout=TIMEOUT, allow_redirects=False, **kwargs)
    except requests.RequestException as error:
        raise KeycloakError(f"Keycloak could not be reached ({type(error).__name__}).") from None


@dataclass(frozen=True)
class Settings:
    enabled: bool
    provider: object  # auth.oauth.provider
    client_id: str
    scope: str
    lifespan_hours: int
    roles_enabled: bool = False

    @classmethod
    def load(cls, env):
        params = env["ir.config_parameter"].sudo()
        provider_id = params.get_int(PREFIX + "provider_id")
        return cls(
            enabled=params.get_bool(PREFIX + "enabled"),
            provider=env["auth.oauth.provider"].sudo().browse(provider_id).exists(),
            client_id=params.get_str(PREFIX + "client_id"),
            scope=params.get_str(PREFIX + "scope"),
            lifespan_hours=params.get_int(PREFIX + "lifespan_hours") or DEFAULT_LIFESPAN_HOURS,
            roles_enabled=params.get_bool(PREFIX + "roles_enabled"),
        )


class KeycloakAdmin:
    transport = staticmethod(transport)
    _tokens = {}  # (token address, client id) -> (token, expires at): per process, never stored

    def __init__(self, settings):
        provider = settings.provider
        if not provider:
            raise KeycloakError("Choose the Keycloak sign-in provider in Settings.")
        match = TOKEN_RE.match(provider.token_endpoint or "")
        if not match:
            raise KeycloakError("The provider's token address is not a Keycloak realm's token address.")
        # By default, the sign-in provider's own client and secret (as set by tools/sso_setup.py);
        # a separate admin client only if one is set in Settings, its secret then in odoo.conf.
        self.client_id = settings.client_id or provider.client_id
        same = self.client_id == provider.client_id
        self.secret = (provider.client_secret if same else "") or secret()
        if not (self.client_id and self.secret):
            if same:
                raise KeycloakError("The provider has no client secret: run tools/sso_setup.py provider.")
            raise KeycloakError(
                f"Odoo has no secret for the admin client {self.client_id}: set keycloak_admin_client_secret "
                "in odoo.conf (or KEYCLOAK_ADMIN_CLIENT_SECRET in the environment) and restart Odoo.")
        self.settings = settings
        self.token_url = provider.token_endpoint
        self.base = f"{match.group(1)}/admin/realms/{match.group(2)}"

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    def _token(self):
        key = (self.token_url, self.client_id)
        token, expires = self._tokens.get(key, (None, 0))
        if token and expires > time.time() + 30:
            return token
        data = {"grant_type": "client_credentials"}
        if self.settings.scope:
            data["scope"] = self.settings.scope
        response = self.transport("POST", self.token_url, data=data, auth=(self.client_id, self.secret))
        if response.status_code != 200:
            _logger.warning("keycloak token -> %s", response.status_code)
            raise KeycloakError("Keycloak refused the admin client's sign-in: check the client and its secret.",
                                response.status_code)
        body = response.json()
        self._tokens[key] = (body["access_token"], time.time() + int(body.get("expires_in") or 60))
        return body["access_token"]

    def _call(self, method, template, path, ok=(200, 201, 204), **kwargs):
        started = time.monotonic()
        response = self.transport(method, self.base + path,
                                  headers={"Authorization": f"Bearer {self._token()}"}, **kwargs)
        _logger.info("keycloak %s %s -> %s in %dms", method, template, response.status_code,
                     (time.monotonic() - started) * 1000)
        if response.status_code == 401:
            self._tokens.pop((self.token_url, self.client_id), None)
        if response.status_code not in ok:
            raise KeycloakError(_refusal(response), response.status_code)
        return response

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------

    def find(self, username):
        """The Keycloak id of the user with exactly this username, or None."""
        response = self._call("GET", "/users?username", "/users",
                              params={"username": username, "exact": "true", "briefRepresentation": "true"})
        users = [u for u in response.json() if (u.get("username") or "").lower() == username.lower()]
        return users[0]["id"] if users else None

    def user(self, user_id):
        """The Keycloak user (enabled, requiredActions...), or None if it is gone."""
        response = self._call("GET", "/users/{id}", f"/users/{_id(user_id)}", ok=(200, 404))
        return response.json() if response.status_code == 200 else None

    def create(self, username, email, first_name, last_name):
        """(Keycloak id, created). A user who already exists with this username is
        returned, not created again (a retry after a half-done attempt)."""
        body = {"username": username, "email": email, "firstName": first_name, "lastName": last_name,
                "enabled": True, "emailVerified": False, "requiredActions": INVITE_ACTIONS}
        response = self._call("POST", "/users", "/users", ok=(201, 409), json=body)
        if response.status_code == 201:
            location = response.headers.get("Location") or ""
            user_id = location.rstrip("/").rsplit("/", 1)[-1] if "/users/" in location else self.find(username)
            return user_id, True
        user_id = self.find(username)
        if not user_id:
            # 409 on the email: another Keycloak user has it under another username.
            raise KeycloakError("Keycloak already has a user with this email address under another username.", 409)
        return user_id, False

    def invite(self, user_id):
        """Email the person a link to verify the address and choose a password."""
        params = {"lifespan": self.settings.lifespan_hours * 3600}
        if self.settings.provider.client_id:
            params["client_id"] = self.settings.provider.client_id
        self._call("PUT", "/users/{id}/execute-actions-email", f"/users/{_id(user_id)}/execute-actions-email",
                   params=params, json=INVITE_ACTIONS)

    def set_enabled(self, user_id, enabled):
        self._call("PUT", "/users/{id}", f"/users/{_id(user_id)}", json={"enabled": bool(enabled)})

    def sign_out(self, user_id):
        self._call("POST", "/users/{id}/logout", f"/users/{_id(user_id)}/logout")

    # ------------------------------------------------------------------
    # Roles: realm roles (client None) and a client's roles, by its clientId
    # ------------------------------------------------------------------

    def client_uuid(self, client_id):
        """Keycloak's internal id of the client with this clientId (e.g. lending)."""
        cache = self.__dict__.setdefault("_client_uuids", {})
        if client_id not in cache:
            found = self._call("GET", "/clients?clientId", "/clients",
                               params={"clientId": client_id, "search": "false"}).json()
            found = [c for c in found if c.get("clientId") == client_id]
            if not found:
                raise KeycloakError(f"Keycloak has no client {client_id}.", 404)
            cache[client_id] = found[0]["id"]
        return cache[client_id]

    def _roles_path(self, client_id):
        return ("/roles", "/roles") if not client_id else \
            ("/clients/{id}/roles", f"/clients/{_id(self.client_uuid(client_id))}/roles")

    def _mapping_path(self, user_id, client_id):
        base = f"/users/{_id(user_id)}/role-mappings"
        if not client_id:
            return "/users/{id}/role-mappings/realm", f"{base}/realm"
        return ("/users/{id}/role-mappings/clients/{client}",
                f"{base}/clients/{_id(self.client_uuid(client_id))}")

    # Realm roles that Odoo owns (access roles, D-027): created and updated here, marked
    # with the attribute managed-by=odoo so a role made by hand in Keycloak is never touched.

    def realm_role(self, name):
        """The realm role, or None."""
        response = self._call("GET", "/roles/{name}", f"/roles/{_name(name)}", ok=(200, 404))
        return response.json() if response.status_code == 200 else None

    def put_realm_role(self, name, description):
        """Create the realm role, or update its description; returns its id. Refuses a role
        of the same name that Odoo did not make."""
        body = {"name": name, "description": description or "", "attributes": {MANAGED_BY: [ODOO]}}
        existing = self.realm_role(name)
        if existing is None:
            self._call("POST", "/roles", "/roles", ok=(201,), json=body)
        elif ODOO not in (existing.get("attributes") or {}).get(MANAGED_BY, []):
            raise KeycloakError(f"Keycloak already has a realm role {name} that Odoo did not make: "
                                "choose another key, or delete or rename that role in Keycloak.", 409)
        else:
            self._call("PUT", "/roles/{name}", f"/roles/{_name(name)}", json=dict(existing, **body))
        return self.realm_role(name)["id"]

    def delete_realm_role(self, name):
        existing = self.realm_role(name)
        if existing and ODOO in (existing.get("attributes") or {}).get(MANAGED_BY, []):
            self._call("DELETE", "/roles/{name}", f"/roles/{_name(name)}")

    def composites(self, name):
        """[{id, name, client}] of the roles the realm role includes; client is the clientId's
        internal id for a client role, None for a realm role."""
        response = self._call("GET", "/roles/{name}/composites", f"/roles/{_name(name)}/composites")
        return [{"id": r["id"], "name": r["name"], "client": r.get("containerId") if r.get("clientRole") else None}
                for r in response.json()]

    def set_composites(self, name, wanted):
        """Make the realm role include exactly ``wanted`` ([{id, name}], client roles)."""
        current = {r["id"]: r for r in self.composites(name)}
        add = [r for r in wanted if r["id"] not in current]
        keep = {r["id"] for r in wanted}
        remove = [r for rid, r in current.items() if rid not in keep]
        template, path = "/roles/{name}/composites", f"/roles/{_name(name)}/composites"
        if add:
            self._call("POST", template, path, json=[{"id": r["id"], "name": r["name"]} for r in add])
        if remove:
            self._call("DELETE", template, path, json=[{"id": r["id"], "name": r["name"]} for r in remove])
        return add, remove

    def roles(self, client_id=None):
        """[{id, name, description}] of the realm's roles, or of one client's."""
        template, path = self._roles_path(client_id)
        response = self._call("GET", template, path, params={"briefRepresentation": "false", "max": 1000})
        return [{k: r.get(k) for k in ("id", "name", "description")} for r in response.json()]

    def user_roles(self, user_id, client_id=None):
        """The roles mapped to the user directly (not through a group or a composite)."""
        template, path = self._mapping_path(user_id, client_id)
        return [{"id": r["id"], "name": r["name"]} for r in self._call("GET", template, path).json()]

    def add_roles(self, user_id, roles, client_id=None):
        if roles:
            template, path = self._mapping_path(user_id, client_id)
            self._call("POST", template, path, json=[{"id": r["id"], "name": r["name"]} for r in roles])

    def remove_roles(self, user_id, roles, client_id=None):
        if roles:
            template, path = self._mapping_path(user_id, client_id)
            self._call("DELETE", template, path, json=[{"id": r["id"], "name": r["name"]} for r in roles])


def _refusal(response):
    try:
        body = response.json()
    except ValueError:
        body = {}
    detail = (body.get("errorMessage") or body.get("error_description") or body.get("error")
              if isinstance(body, dict) else None)
    if response.status_code == 401:
        # Keycloak 26.8.2 and later (CVE-2026-19688): the admin API takes only tokens carrying the built-in
        # client scope kc-admin-api and the audience it adds, whatever roles the admin client holds.
        return ("Keycloak's admin API refused the admin client's token. From Keycloak 26.8.2 the token must carry "
                "the built-in client scope kc-admin-api: add it to the admin client in Keycloak (Client scopes, "
                "Default), or as Optional and enter kc-admin-api as its Token scope in Settings.")
    if response.status_code == 403:
        return "Keycloak refused: the admin client needs the realm-management role manage-users."
    return f"Keycloak answered {response.status_code}" + (f": {detail}" if detail else ".")


def _name(value):
    """A realm role name in a path: only the keys Odoo makes (ROLE_KEY_RE)."""
    if not ROLE_KEY_RE.fullmatch(str(value or "")):
        raise KeycloakError("Not a role key Odoo manages.")
    return value


def _id(value):
    text = str(value or "")
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", text):
        raise KeycloakError("Not a Keycloak user id.")
    return text
