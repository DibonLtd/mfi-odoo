# Staff users: created in Odoo, created in Keycloak

Module `auth_keycloak_users`. Every feature is off until switched on in **Settings → General Settings → Users**.

## What it does

### Create users in Keycloak

- **Creating an internal user in Odoo** creates the same user in Keycloak:
  - The username is the Odoo login. The email and the first and last name come from the Odoo user.
  - The user gets no roles, unless they hold access roles (below).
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

### Access roles: one source for roles (D-027)

Each layer of access is defined once (DECISIONS D-027):

| Layer | Example | Defined in | Screen in Odoo |
|---|---|---|---|
| **Permission:** one action in one service | `lending` `client.submit` | The service's code (lending's `Permission` enum) | **Keycloak permissions** (read-only) |
| **Access role:** a job's bundle | `credit-officer` | **Odoo** | **Access roles** |
| **Holder:** who has the role | Jane is a credit officer | **Odoo** | The user's **Access roles** tab, or the role's **Held by** tab |

Keycloak carries the result. Each access role becomes a realm role with the same key, bundling its permissions, and is given to its holders. The lending service then reads the permissions from the person's token, with no change on its side.

**Setting up, once:**

1. **Settings → Users:** tick **Give Keycloak roles from access roles**. **Services with permissions** lists the Keycloak clients whose client roles are permissions, for example `lending` (DECISIONS D-029). It has no default.
2. **Settings → Users & Companies → Keycloak permissions:** click **Load permissions from Keycloak**. Load again whenever a service adds a permission. A permission a service drops is marked "No longer in Keycloak" and leaves its roles at the next publish. Nothing is ever deleted here.
3. **Settings → Users & Companies → Access roles → New**, one per role in the position-to-roles table (HB-10):
   - **Access role:** the name people see, e.g. *Credit officer*.
   - **Key:** the role's name in Keycloak, e.g. `credit-officer`. Lower case, digits and hyphens. It is fixed once published.
   - **Description:** what the role allows. It is sent to Keycloak too.
   - **Never held with:** roles one person may not hold together (HB-11), e.g. *Administrator* with *Access approver*.
   - **Odoo groups** tab: what holders get in Odoo.
   - **Service permissions** tab: what holders get in the services.

   Saving publishes the role to Keycloak.
4. **Give the roles:** on a user, **Access roles** tab; or on a role, **Held by** tab.
5. **Repairing:** **Publish all to Keycloak** (Access roles list) re-publishes every role and brings every linked user in line. Use it after first setting up, or if someone changed things by hand in Keycloak.

**What Odoo does from then on:**

- **Holding a role** gives its Odoo groups and its Keycloak realm role. **Losing it** (taken off, the role archived, or the user archived) takes both away.
- **Changing a role's permissions** changes its realm role in Keycloak at once. Holders' next token carries the new set.
- **Two roles marked "never held with"** can't be given to one person. Odoo refuses with a message.
- **Odoo changes only realm roles it made**, marked `managed-by=odoo` in Keycloak. Roles made by hand stay as they are. Odoo refuses to take over a hand-made role of the same name.
- **If Keycloak can't be reached**, the user form shows "Keycloak roles not applied" and Odoo retries every 10 minutes. A role that wasn't published shows its error on the role.
- **A role with holders can't be deleted.** Archive it, or take it from its holders first. Deleting an unheld role deletes its realm role in Keycloak.

**Roan Capital's roles** come in `roan_access_roles`, its own data module: install it on Roan Capital's databases only. Another institution starts empty and creates its own, or gets a module like it. It brings the eight positions agreed by Roan Capital's owner, each with its Microfinance group, its lending permissions and the roles it is never held with. It also makes the CEO the approver of access changes (DECISIONS D-028). Their lending permissions attach the first time you click **Load permissions from Keycloak**. After that, change the roles in Odoo like any other.

### Approval: a second person for every role change (D-028)

Tick **Role changes need a second person's approval** in **Settings → Users**, and choose **Approved by holders of** (Roan Capital: *Chief Executive Officer*). From then on:

1. **To give or take away a role,** open the person and use **Access roles → Request access change**. Choose the roles to give or take away, the date it takes effect and the reason, then click **Ask for approval**.
2. **The approvers get a to-do.** One of them opens the request (**Settings → Users & Companies → Access requests**) and clicks **Approve** or **Refuse**. Neither whoever asked nor the person it is for can decide it.
3. **The change applies on its date,** at once if the date has come, and reaches Keycloak.

**What Odoo refuses:**

- Changing roles directly: on the person, on the role's **Held by**, or when creating a user.
- A request that would give one person two roles never held together.
- A request that only its asker, or the person it is for, could approve.

**The record:** the request's history shows who asked, who decided, when and why.

### Keycloak sign-in only

- **Odoo's login page is skipped: staff go straight to Keycloak's sign-in page.** A visit to `/web/login` (or any page that needs a sign-in) goes to the Keycloak provider chosen above, and back to the page asked for after signing in. One sign-in page, not a page with one button and then another.
- **Odoo's page still shows where there is something to read**: a sign-in error (`?oauth_error=`). It holds the Keycloak button alone: the email and password form, the passkey button, "Don't have an account?", "Reset password" and the Odoo.com button are hidden.
- **Odoo refuses a password or passkey from anyone except administrators** (Settings access). The server refuses it, not just the page.
- **Administrators sign in with their password at `/web/login?login_form=1`.**
- **API keys keep working.** These are the lending service's Helpdesk calls and `tools/sso_setup.py`.
- **Sign-up is set to invitation only.**

### Signing out

- **Signing out of Odoo also ends the Keycloak session.** Without this, the Keycloak button would sign the person straight back in without a password.
- **This only applies to someone who signed in through Keycloak.** A password sign-in (an administrator) signs out as before.
- **By default, Keycloak shows its own "You are logged out" page.** The person then opens Odoo again to sign in.
- **Return to Odoo after signing out** (Settings → Users) sends the person back to Odoo's login page instead. Switch it on only after registering the address in Keycloak: Clients → `odoo` → Settings → Logout settings → **Valid post logout redirect URIs**, one per Odoo, for example:
  - `https://roan-odoo.dibon.co.ke/web/login`
  - `https://roan-odoo-staging.dibon.co.ke/web/login`

  **If Odoo sends an address Keycloak doesn't know, Keycloak refuses the whole sign-out**: it shows "Invalid redirect uri", and the Keycloak session stays. That's why the return is off until you say it's registered.
- **People already signed in before this version** have no ID token in their session. Keycloak asks them "Do you want to log out?" once.
- **How it works in Odoo 20.** The user menu's **Log out** sends a background request (a `fetch`) and only moves the page once it ends. A redirect straight to Keycloak fails that request, because Keycloak's sign-out page is another site and allows no such calls: the click did nothing and the Keycloak session stayed. So the request now ends on Odoo's own page, `/auth_keycloak_users/signed_out`, and the browser then goes there itself and on to Keycloak. The Keycloak address, with the ID token, waits in the signed-out session, never in a URL.

## Keycloak, before switching on

By default Odoo uses the sign-in provider's own client (`odoo`), with the secret already saved on the "Dibon SSO" provider by `tools/sso_setup.py provider`. In Keycloak, on Clients → `odoo`:

1. **Settings → Capability config.** Tick **Service accounts roles** and save.
2. **Service accounts roles tab.** Assign role → filter by clients → `realm-management` → **`manage-users`**.
3. **Client scopes tab.** Add client scope → **`kc-admin-api`** → **Default**. From Keycloak 26.8.2 (the fix for CVE-2026-19688), the admin API refuses any token without this built-in scope and the audience it adds, whatever roles the client holds: every call gets 401. As **Default**, every token of the admin client carries it and **Token scope** in Settings stays empty. As **Optional**, enter `kc-admin-api` as **Token scope**.
4. **Realm email (SMTP).** It must be set up (Realm settings → Email), or the invitation can't be sent.

**For access roles,** the admin client also needs `realm-management` → **`manage-realm`**, to create and update realm roles. Without it, publishing a role fails with 403.

**To use a separate admin client instead** (for example `dibon-setup`):

- Give it `manage-users`. It has only `view-users` and `query-users` now, which can't create a user or send an email.
- Enter it as **Admin client** in Settings.
- Put its secret in `odoo.conf` as `keycloak_admin_client_secret`, or in the environment as `KEYCLOAK_ADMIN_CLIENT_SECRET`.
- Give it the `kc-admin-api` client scope too, as in step 3 above. That is the admin API 401 in setup log §2: from Keycloak 26.8.2 a client without the scope gets 401 on every call.

## Odoo

1. **Settings → Users → Create users in Keycloak.**
   - Provider: **Dibon SSO**.
   - Leave **Admin client** empty.

   Then click **Test connection**.
2. **On an existing user** that isn't linked yet, click **Create in Keycloak**. Check that the Keycloak user exists with no roles and that the email arrives. Then sign in with Keycloak.
3. **Only then switch on Keycloak sign-in only.** First check that an administrator can sign in at `/web/login?login_form=1`.
