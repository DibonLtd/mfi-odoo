"""Users linked to the Keycloak provider before this module (tools/sso_setup.py, or a
sign-in) showed "Not in Keycloak": mark them "In Keycloak". "Check against Keycloak"
then refines each one (invited, disabled) from Keycloak's own record."""


def migrate(cr, version):
    cr.execute("""
        UPDATE res_users u SET keycloak_state = 'linked'
         WHERE u.oauth_uid IS NOT NULL AND COALESCE(u.keycloak_state, 'none') = 'none'
           AND u.oauth_provider_id = (
               SELECT NULLIF(value, '')::int FROM ir_config_parameter
                WHERE key = 'auth_keycloak_users.provider_id')
    """)
