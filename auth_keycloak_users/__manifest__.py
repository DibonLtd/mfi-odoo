{
    "name": "Keycloak users from Odoo",
    "version": "20.0.2.3.5",
    "summary": "Staff users and access roles defined in Odoo, carried to Keycloak; Keycloak-only sign-in",
    "description": """
Odoo is the one place staff access is set up (DECISIONS D-027):

- Users: creating an internal user creates it in Keycloak and emails an invitation;
  archiving it disables the Keycloak user and signs them out everywhere.
- Access roles: the institution's roles (credit-officer, committee...) are defined
  in Odoo with the Odoo groups and service permissions they give, published to
  Keycloak as realm roles, and given to their holders.
- Approval: optionally, every role change is an access request a second person
  approves, applied on its effective date.
- Sign-in: optionally Keycloak only (administrators keep a password way in), and
  signing out of Odoo ends the Keycloak session.

Everything is off until switched on in Settings. See docs/lending-api/KEYCLOAK-USERS.md.
""",
    "category": "Hidden/Tools",
    "author": "Dibon",
    "license": "LGPL-3",
    "depends": ["auth_oidc", "base_setup", "mail"],
    "data": [
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "views/keycloak_role_views.xml",
        "views/keycloak_access_request_views.xml",
        "views/res_users_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web.assets_backend": ["auth_keycloak_users/static/src/js/session_expired.js"],
    },
    "installable": True,
}
