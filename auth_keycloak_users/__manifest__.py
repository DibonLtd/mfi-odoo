{
    "name": "Keycloak users from Odoo",
    "version": "20.0.1.4.0",
    "summary": "Staff users created in Odoo are created in Keycloak, invited, and disabled when archived",
    "description": """
Creating an internal user in Odoo creates the same user in Keycloak, with no
roles, links the two for single sign-on, and emails the person a link to verify
their address and choose a password (valid 72 hours). Archiving the user in
Odoo disables the Keycloak user and signs them out everywhere. Keycloak roles
are not granted here. See docs/lending-api/KEYCLOAK-USERS.md.
""",
    "category": "Hidden/Tools",
    "author": "Dibon",
    "license": "LGPL-3",
    "depends": ["auth_oidc", "base_setup"],
    "data": [
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "views/keycloak_role_views.xml",
        "views/res_users_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
}
