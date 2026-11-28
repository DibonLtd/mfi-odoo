# Keycloak setup log: staff realm (sandbox)

- **Date:** 27 November 2026
- **Keycloak:** https://auth-sandbox.dibon.co.ke (version **26.8.2**)
- **Realm:** `staff` (display name "Staff (sandbox)")
- **Signed in as:** `temp-admin` (a temporary admin account)
- **Done by:** Claude, working in the Keycloak admin console in the browser

No secrets are written in this file.

---

## 1. Created the `dibon-setup` client (service account)

The `dibon-setup` client was created in realm `staff`, under Clients, then Create client.

| Setting | Value |
|---|---|
| Client type | OpenID Connect |
| Client ID | `dibon-setup` |
| Client authentication | On |
| Authorization | Off |
| Authentication flow | Service accounts roles only (Standard flow, Direct access grants and the rest are unticked) |
| Login settings | Left empty |

**Service account roles.** These five client roles from `realm-management` were assigned:

- `manage-clients`
- `view-clients`
- `view-users`
- `query-users`
- `view-realm`

The service account also has `default-roles-staff`, which Keycloak adds automatically.

**Client secret:** under Clients, then dibon-setup, then Credentials. The secret was not copied or recorded here.

---

## 2. Troubleshooting the admin API 401

**Symptom:** calls to `/admin/realms/...` with a client-credentials token from `dibon-setup` came back 401.

### 2a. Enabled refresh tokens for client credentials

On `dibon-setup`, Advanced tab, OpenID Connect Compatibility Modes section:

- **Use refresh tokens for client credentials grant:** switched **On** and saved. Keycloak confirmed "Client successfully updated".

### 2b. Checked realm settings (read-only, nothing changed)

Realm settings, General tab:

- **Frontend URL:** empty
- **Admin Permissions** (fine-grained admin permissions): Off

Both were ruled out as the cause.

### 2c. Added the `kc-admin-api` scope to `dibon-setup`

The realm has a client scope called `kc-admin-api`. Its description says it "Grants access to the Keycloak Admin REST API by adding its required audience to the token."

- On `dibon-setup`, Client scopes tab, it was added as **Optional**.
- It was not added to any other client.
- Because it's Optional, it only goes into the token when the token request asks for `scope=kc-admin-api`.

**Status:** waiting for a retest with a new token that requests `scope=kc-admin-api`.

---

## 3. Configured the `odoo` client for Odoo sign-in

An `odoo` client already existed in the realm (name "odoo client", description "odoo client for financial services platform"). It was **updated, not recreated**.

**Settings that were already correct and left unchanged:**

| Setting | Value |
|---|---|
| Client authentication | On |
| Standard flow | Ticked |
| Standard Token Exchange | Ticked |
| Other flows | Unticked |
| Require PKCE | On, method **S256** (shown under Capability config in this version) |

**What was added and saved** (Keycloak confirmed "Client successfully updated"):

- Valid redirect URIs:
  - `https://roan-odoo.dibon.co.ke/auth_oauth/signin`
  - `https://roan-odoo-staging.dibon.co.ke/auth_oauth/signin`
- Web origins:
  - `https://roan-odoo.dibon.co.ke`
  - `https://roan-odoo-staging.dibon.co.ke`

---

## 4. Let Odoo tokens include the MFI backend's audience

The MFI backend's client ID is **`lending-service`** ("finance lending service client").

1. Created the client scope **`lending-service-audience`**:
   - Type: None
   - Protocol: OpenID Connect
   - Other fields: left at their defaults ("Include in token scope" is Off)
2. Added a mapper to that scope:
   - Mapper type: Audience
   - Name: `lending-service`
   - Included Client Audience: `lending-service`
   - Add to access token: On
   - Add to token introspection: On
   - Add to ID token: Off
3. Added `lending-service-audience` to the **`odoo`** client as **Optional**.

---

## 5. Still to do

- [ ] Copy the `odoo` client secret (Clients, then odoo, then Credentials) and add it to `~/.dibon-access.env` on your computer:
  `echo 'ODOO_CLIENT_SECRET=<paste>' >> ~/.dibon-access.env`
- [ ] Retest the admin API with a `dibon-setup` token requested with `scope=kc-admin-api`.
- [ ] If it still returns 401, get the Keycloak server log from around a failed call. Look for lines with `401`, `Failed authentication` or `Token is not active`. This needs SSH or someone with access to the server.
- [ ] Security: replace the temporary `temp-admin` account with a permanent admin account, then delete the temporary one.

## 6. Quick reference

| Item | Value |
|---|---|
| Keycloak URL | https://auth-sandbox.dibon.co.ke |
| Keycloak version | 26.8.2 |
| Realm | `staff` |
| Setup client | `dibon-setup` |
| Odoo client | `odoo` |
| MFI backend client | `lending-service` |
| Audience scope | `lending-service-audience` (Optional on `odoo`) |
| Admin API scope | `kc-admin-api` (Optional on `dibon-setup`) |
| Odoo production | https://roan-odoo.dibon.co.ke |
| Odoo staging | https://roan-odoo-staging.dibon.co.ke |
