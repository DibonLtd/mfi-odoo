# Staff users: created in Odoo, created in Keycloak

Module `auth_keycloak_users`. Both features are off until switched on in **Settings → General Settings → Users**.

## What it does

### Create users in Keycloak

- **Creating an internal user in Odoo** creates the same user in Keycloak:
  - The username is the Odoo login. The email and the first and last name come from the Odoo user.
  - The user gets **no roles** (access-keycloak §6).
  - The two are linked by the Keycloak id, which is the `sub` Odoo signs in with.
  - Keycloak emails the person a link to verify their address and choose a password. The link is valid for 72 hours.
- **If Keycloak already has that username**, the Odoo user is linked to it and no email is sent.
- **Archiving a user in Odoo** disables the Keycloak user and signs them out everywhere. Restoring the user enables it again. Deleting a user disables it first.
- **If Keycloak can't be reached**, the Odoo user is still saved, and the user form shows the error. A scheduled action retries every 10 minutes: users that weren't created, and leavers that weren't disabled.
- **Buttons on the user form:** **Create in Keycloak** (for a user that isn't linked yet) and **Resend Keycloak invitation**.
- **Odoo's own "set your password" email is not sent** while this is on. Keycloak's invitation replaces it.
- **Not done here:**
  - Keycloak roles (the `lending-service` client roles and approval roles). Granting a role is a mandated act (access-keycloak §6).
  - Changes to an existing user's login, email or name. These are not copied to Keycloak.
  - Sample-data staff and users linked by `tools/sso_setup.py`. These are skipped.

### Keycloak sign-in only

- **The login page shows only the Keycloak button** (the provider chosen above). The email and password form, the passkey button, "Don't have an account?", "Reset password" and the Odoo.com button are hidden.
- **Odoo refuses a password or passkey from anyone except administrators** (Settings access). The server refuses it, not just the page.
- **Administrators sign in with their password at `/web/login?login_form=1`.**
- **API keys keep working.** These are the lending service's Helpdesk calls and `tools/sso_setup.py`.
- **Sign-up is set to invitation only.**

### Signing out

- **Signing out of Odoo also ends the Keycloak session.** Odoo sends the person to Keycloak's logout address, and Keycloak sends them back to Odoo's login page. Without this, the Keycloak button would sign them straight back in without a password.
- **This only applies to someone who signed in through Keycloak.** A password sign-in (an administrator) signs out as before.
- **This needs one setting in Keycloak:** Clients → `odoo` → Settings → Logout settings → **Valid post logout redirect URIs**. Add:
  - `https://roan-odoo.dibon.co.ke/web/login`
  - `https://roan-odoo-staging.dibon.co.ke/web/login`

  Without it, Keycloak shows "Invalid redirect uri" after sign-out. The Keycloak session has still ended by then.

## Keycloak, before switching on

By default Odoo uses the sign-in provider's own client (`odoo`), with the secret already saved on the "Dibon SSO" provider by `tools/sso_setup.py provider`. In Keycloak, on Clients → `odoo`:

1. **Settings → Capability config.** Tick **Service accounts roles** and save.
2. **Service accounts roles tab.** Assign role → filter by clients → `realm-management` → **`manage-users`**.
3. **Realm email (SMTP).** It must be set up (Realm settings → Email), or the invitation can't be sent.

**To use a separate admin client instead** (for example `dibon-setup`):

- Give it `manage-users`. It has only `view-users` and `query-users` now, which can't create a user or send an email.
- Enter it as **Admin client** in Settings.
- Put its secret in `odoo.conf` as `keycloak_admin_client_secret`, or in the environment as `KEYCLOAK_ADMIN_CLIENT_SECRET`.
- The admin API 401 in setup log §2 is still open for that client. If the realm needs the `kc-admin-api` scope, enter it as **Token scope**.

## Odoo

1. **Settings → Users → Create users in Keycloak.**
   - Provider: **Dibon SSO**.
   - Leave **Admin client** empty.

   Then click **Test connection**.
2. **On an existing user** that isn't linked yet, click **Create in Keycloak**. Check that the Keycloak user exists with no roles and that the email arrives. Then sign in with Keycloak.
3. **Only then switch on Keycloak sign-in only.** First check that an administrator can sign in at `/web/login?login_form=1`.
