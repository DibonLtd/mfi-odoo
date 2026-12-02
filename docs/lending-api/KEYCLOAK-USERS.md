# Staff users: created in Odoo, created in Keycloak

Module `auth_keycloak_users`. Every feature is off until switched on in **Settings → General Settings → Users**.

## What it does

### Create users in Keycloak

- **Creating an internal user in Odoo** creates the same user in Keycloak:
  - The username is the Odoo login. The email and the first and last name come from the Odoo user.
  - The user gets no roles, unless **Give Keycloak roles from Odoo groups** is on (below).
  - The two are linked by the Keycloak id, which is the `sub` Odoo signs in with.
  - Keycloak emails the person a link to verify their address and choose a password. The link is valid for 72 hours.
- **If Keycloak already has that username**, the Odoo user is linked to it and no email is sent.
- **Archiving a user in Odoo** disables the Keycloak user and signs them out everywhere. Restoring the user enables it again. Deleting a user disables it first.
- **If Keycloak can't be reached**, the Odoo user is still saved, and the user form shows the error. A scheduled action retries every 10 minutes: users that weren't created, and leavers that weren't disabled.
- **Buttons on the user form:** **Create in Keycloak** (for a user that isn't linked yet) and **Resend Keycloak invitation**.
- **Odoo's own "set your password" email is not sent** while this is on. Keycloak's invitation replaces it.
- **Not done here:**
  - Changes to an existing user's login, email or name. These are not copied to Keycloak.
  - Sample-data staff and users linked by `tools/sso_setup.py`. These are skipped.

### Keycloak roles from Odoo groups

The setup is all in Odoo. Keycloak only needs the roles to exist.

1. **Switch it on.** In **Settings → Users**, tick **Give Keycloak roles from Odoo groups**. **Clients with roles** lists the Keycloak clients whose roles you want, separated by commas. The default is `lending-service`.
2. **Load the roles.** Open **Settings → Users & Companies → Keycloak roles** and click **Load roles from Keycloak**. This brings in the realm roles and those clients' roles. Loading again adds new roles and marks deleted ones "No longer in Keycloak". It never deletes a role or changes a mapping.
3. **Map them.** For each role, choose the Odoo groups whose members get it, in **Given to members of**. An implied group counts: if *Credit manager* implies *Loan officer*, a credit manager also gets the officer's roles.
4. **Apply.** Changes apply straight away. **Apply to all users** brings every linked user in line, for example after first setting this up.

**What Odoo does from then on:**

- A linked user has, in Keycloak, exactly the mapped roles of their Odoo groups.
- Joining or leaving a group (from the user or from the group), changing a role's groups, or creating or restoring a user, adds and removes those roles.
- Taking a role off its last group takes it back from everyone who got it.
- **Roles not mapped to any group are never touched.** Roles given by hand in Keycloak stay.
- Odoo changes only roles given directly to the user, not roles that come through a Keycloak group.
- If Keycloak can't be reached, the user form shows "Keycloak roles not applied", and Odoo retries every 10 minutes.

**Approval:** access-keycloak §6 asks for a second person's approval before a role is granted, and a nightly check of roles that weren't approved. This grants directly, for as long as that approval step doesn't exist.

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
