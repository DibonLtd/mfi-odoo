"""D-029: the lending service's Keycloak client is now `lending`. The roles are noupdate
data, so a database that already had them keeps `lending-service:` keys: rename the keys
still waiting to attach. Permissions already attached come from the old client; they are
replaced when the permissions are loaded from `lending` and the roles published again."""


def migrate(cr, version):
    cr.execute("""
        UPDATE keycloak_access_role
           SET permission_keys = REPLACE(permission_keys, 'lending-service:', 'lending:')
         WHERE permission_keys LIKE '%%lending-service:%%'
    """)
