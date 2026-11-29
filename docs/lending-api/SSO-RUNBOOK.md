# Keycloak sign-in and the lending service: runbook

How Roan staging was connected to Keycloak and the Kapu lending service
(done and working on 2026-11-29), written so production can be set up the same way.

Each step lists what to do, the command, and what you should see. Steps marked
**(staging: done)** were done on staging; on production, do them again with
the production values in the table below.

Background and decisions: [KEYCLOAK.md](KEYCLOAK.md), [DECISIONS.md](DECISIONS.md) D-005, D-021, D-022.

## Values

| | Staging (working) | Production |
|---|---|---|
| Odoo URL | `https://roan-odoo-staging.dibon.co.ke` | `https://roan-odoo.dibon.co.ke` |
| Odoo database | `odoo_roan_odoo_staging` | *check in `odoo.conf` (`db_name`)* |
| Server | `all-odoo-server` (`168.144.22.7`), shared with other clients' Odoo | same server |
| Odoo container | `odoo-roan-odoo-staging` | `odoo-roan-odoo` |
| `odoo.conf` on the server | `/opt/odoo/instances/roan-odoo-staging/config/odoo.conf` | *expected* `/opt/odoo/instances/roan-odoo/config/odoo.conf`; confirm in step B1 |
| Code on the server | `/opt/odoo/instances/roan-odoo-staging/extra-addons/mfi_odoo` | *expected* `/opt/odoo/instances/roan-odoo/extra-addons/...`; confirm in step B1 |
| nginx site | `/etc/nginx/sites-enabled/roan-odoo-staging.dibon.co.ke` | **two files** define `roan-odoo.dibon.co.ke`: `/etc/nginx/conf.d/roan-odoo.conf` and `/etc/nginx/sites-enabled/roan-odoo.dibon.co.ke`. Find the one that serves 443 (step B3) |
| Keycloak | `https://auth-sandbox.dibon.co.ke`, realm `staff` | *the same Keycloak, or a production one: ask the Keycloak admin*. If it's another Keycloak, do part A there too |
| Lending service | `https://lending.staging.dibon.co.ke` | *ask the MFI team* |

> **Shared server.** Other clients' Odoo instances run on `all-odoo-server`. Touch only the Roan containers, files and nginx site named here. A reload of nginx doesn't drop other sites; never `restart` nginx or the Docker service.

## Before you start

- [ ] **Production Odoo build.** Community and Enterprise must come from the same build. The `account_reports` upgrade error showed they don't match on production. Fix that first.
- [ ] **Code.** Production runs at least commit `2701984` (branch `20.1`): `auth_oidc`, `mfi_lending_api` and `mfi_loan` as tested on staging.
- [ ] **Access.**
  - The DigitalOcean droplet console for `all-odoo-server`: DigitalOcean → **Droplets** → **all-odoo-server** → **Access** → **Launch Droplet Console**.
  - A Keycloak admin account.
  - An Odoo administrator with an **API key** (Odoo → avatar → **My Profile** → **Account Security** → **New API Key**). Revoke the key when you are done.
- [ ] **From the MFI team:** the production lending URL. If their service is IP-allowlisted, they must allow the server's outbound IP, `168.144.22.7`.
- [ ] **Backups.** Every step below makes its own backup of the file it changes.

Never paste a secret (client secret, API key, password) into chat, a ticket or a commit.

---

## A · Keycloak (staging: done)

In the Keycloak admin console (`https://<keycloak>/admin/master/console/`), switch the realm (top left) to **staff**.

### A1. The `odoo` client

**Clients → odoo** (create it if this Keycloak has none: **Create client**, type OpenID Connect, client ID `odoo`).

| Setting | Value |
|---|---|
| Client authentication | **On** (confidential; authenticator: client secret) |
| Standard flow | **On** |
| Implicit flow | Off |
| Direct access grants | Off |
| Service account roles | Off |
| Standard Token Exchange | **On** (Keycloak 26.2 or later) |
| Advanced → Proof Key for Code Exchange method | **S256** |
| Front-channel logout | On |
| Valid redirect URIs | `https://roan-odoo.dibon.co.ke/auth_oauth/signin` and `https://roan-odoo-staging.dibon.co.ke/auth_oauth/signin` |
| Web origins | `https://roan-odoo.dibon.co.ke`, `https://roan-odoo-staging.dibon.co.ke` |
| Consent required | Off |

On the sandbox the client also lists `https://oauth.pstmn.io/v1/callback`, left over from testing with Postman. **Remove it** before production use.

**Credentials** tab → copy the **Client secret**. Odoo needs it twice: in `odoo.conf` (step B4) and in the provider (step C2). Keep it in a password manager. Don't regenerate it once Odoo uses it, or sign-in stops until both places are updated.

### A2. The lending-service audience (this was the fix for "did not accept your sign-in")

The lending service accepts only tokens whose audience is `lending-service`.

1. **Client scopes** → `lending-service-audience`. If it's missing, **Create client scope** with name `lending-service-audience`, protocol OpenID Connect, then:
   - **Mappers** → **Configure a new mapper** → **Audience**.
   - Name: `lending-service`. Included client audience: `lending-service`.
   - **Add to access token: On.** Add to ID token: Off. Add to token introspection: On.
2. **Clients → odoo → Client scopes** tab → add `lending-service-audience` as **Default**, not Optional.

> On staging the scope first sat as **Optional**. Keycloak then refused the token exchange for audience `lending-service`, and Odoo showed "The lending service did not accept your sign-in". Moving it to **Default**, then signing out and in again, fixed it.

### A3. The `lending-service` client and roles

Usually set up by the MFI team. Check **Clients → lending-service → Roles**. There should be seven roles:

`client.read`, `client.create`, `client.update`, `client.phone`, `client.documents`, `client.submit`, `client.reveal`

The service reads roles **only** from this client (`resource_access.lending-service.roles` in the token), not from realm roles.

### A4. Staff accounts

For each person (**Users → <user>**):
- **Details:** email set, **Email verified: On**, no unexpected **Required user actions**.
- **Credentials:** a password (Temporary: on, so they choose their own at first sign-in). MFA, as your policy requires.
- **Role mapping** → **Assign role** → filter by clients → `lending-service` roles:
  - loan officers and onboarding staff: all seven;
  - auditors: `client.read` only.

  Prefer a group per position with these roles, and put users in groups.
- Note each user's **ID** (the `sub`, shown on the Details tab). Step C3 needs it.

Realm settings that work on the sandbox: access token 5 minutes, SSO session idle 30 minutes, SSO session max 10 hours, user registration off, brute-force protection on.

---

## B · The server (staging: done)

Run these in the droplet console. Each block only reads, unless it says it changes something. Look at the output before going on.

### B1. Find the container, its config and its code (reads only)

```bash
docker ps --format '{{.Names}}  |  {{.Image}}  |  {{.Status}}' | grep -i roan
C=odoo-roan-odoo          # production; staging was odoo-roan-odoo-staging
docker inspect $C --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'
```

Expected:
- the line ending `-> /etc/odoo/odoo.conf` gives the config file on the server;
- the line ending `-> /mnt/extra-addons` gives the code folder.

```bash
CONF=<the path before "-> /etc/odoo/odoo.conf">
grep -nE "^\[|db_name|proxy_mode|kapu_lending|addons_path" $CONF | sed 's/\(kapu_lending_client_secret *=\).*/\1 (hidden)/'
docker exec $C python3 -c "import jose; print('python-jose ok')"
```

`python-jose` must be present; `auth_oidc` needs it.

### B2. `proxy_mode` (changes the config)

Staging already had `proxy_mode = True`. If production doesn't:

```bash
cp $CONF $CONF.bak-$(date +%F-%H%M)
grep -q '^proxy_mode' $CONF && sed -i 's/^proxy_mode.*/proxy_mode = True/' $CONF || sed -i '/^\[options\]/a proxy_mode = True' $CONF
grep -n proxy_mode $CONF
```

### B3. nginx must send `X-Forwarded-Host` (this was the fix for "Invalid parameter: redirect_uri")

Odoo 20 believes the proxy's `https` only when nginx also sends `X-Forwarded-Host`. Without it, Odoo builds `http://…/auth_oauth/signin`, and Keycloak refuses that redirect URI.

Find the file that really serves the site. `grep -r` misses files in `sites-enabled`, because they are links, so ask nginx itself:

```bash
nginx -T 2>/dev/null | grep -nE "^# configuration file|server_name .*roan" | grep -B1 "roan"
```

Production shows two files for `roan-odoo.dibon.co.ke`. Use the one whose `server` block has `listen 443 ssl`:

```bash
F=<that file>
grep -nE "listen|server_name|proxy_pass|X-Forwarded" $F
```

If `X-Forwarded-Host` is missing (it was missing on staging), add it under each `X-Forwarded-Proto` line, then test and reload. The reload happens only if the test passes:

```bash
cp -L $F /root/$(basename $F).nginx.bak-$(date +%F)
sed -i --follow-symlinks 's|^\(\s*\)proxy_set_header X-Forwarded-Proto \$scheme;|&\n\1proxy_set_header X-Forwarded-Host $host;|' $F
grep -n "X-Forwarded" $F
nginx -t && systemctl reload nginx
```

Expected: `X-Forwarded-Host` appears once per `location` (`/` and `/websocket`), and the test says `syntax is ok`. The "conflicting server name … ignored" warnings come from other sites' duplicate configs; they were there before and are harmless.

### B4. The lending client secret in `odoo.conf` (changes the config)

Odoo uses the `odoo` client secret (step A1) to exchange each person's sign-in for a lending-service token. The command asks for it without showing it, and keeps it out of the shell history:

```bash
cp $CONF $CONF.bak-$(date +%F-%H%M)
read -rsp "Paste the odoo client secret, then press Enter: " KS; echo
sed -i '/^kapu_lending_client_secret/d' $CONF
sed -i "/^\[options\]/a kapu_lending_client_secret = $KS" $CONF
unset KS
grep -nE "proxy_mode|kapu_lending" $CONF | sed 's/\(kapu_lending_client_secret *=\).\+/\1 (set)/'
```

Expected: `kapu_lending_client_secret = (set)` and `proxy_mode = True`.

### B5. Restart only this Odoo

```bash
docker restart $C
sleep 20; docker logs --since 1m $C 2>&1 | grep -E "ERROR|CRITICAL|Traceback|HTTP service" | tail -8
```

Expected: `HTTP service running on 0.0.0.0:8069` and no traceback.

### B6. The code on the server

On staging, `extra-addons` holds links into `mfi_odoo/`, a copy of this repository made by the deploy, not a git checkout. To confirm production has the right version, compare a file's checksum with the commit:

```bash
cd <code folder> && sha256sum mfi_loan/services/lending.py mfi_lending_api/services/client.py auth_oidc/__manifest__.py; cd ~
```

On a developer machine: `git show 2701984:mfi_loan/services/lending.py | sha256sum` (and so on for each file). The values must match.

---

## C · Odoo (staging: done)

These run from a developer machine with the repository, against the Odoo URL, using the administrator's API key. Nothing here needs the server console.

```bash
export ODOO_URL=https://roan-odoo.dibon.co.ke ODOO_DB=<database> ODOO_LOGIN=<admin login>
read -rsp "Odoo API key: " ODOO_API_KEY; echo; export ODOO_API_KEY
```

### C1. Install or upgrade the modules

Odoo → **Apps** → remove the "Apps" filter → install or **Upgrade**, in this order: `auth_oidc`, `mfi_lending_api`, `mfi_loan`.

Staging was upgraded through the API: `ir.module.module` → `button_immediate_upgrade` with the modules' ids.

### C2. The sign-in provider

```bash
export KEYCLOAK_ISSUER=https://auth-sandbox.dibon.co.ke/realms/staff   # production: its Keycloak
read -rsp "odoo client secret: " KEYCLOAK_CLIENT_SECRET; echo; export KEYCLOAK_CLIENT_SECRET
python3 tools/sso_setup.py provider
```

This creates or updates the provider named `Dibon SSO`:
- authorization code flow, with PKCE and a nonce for each sign-in;
- client `odoo`, users linked by `sub`;
- button text **Log in with SSO**;
- sign-up set to "on invitation", so a Keycloak account alone never creates an Odoo user.

It prints the redirect URI to check against step A1.

### C3. Link the users

Make a CSV (git-ignored: `tools/users.csv`) with one row per person:

```csv
sub,email,name,groups
<Keycloak user ID>,<email>,<name>,base.group_user mfi_loan.group_mfi_loan_officer
```

Groups are XML ids. The Microfinance groups are `mfi_loan.group_mfi_admin`, `group_mfi_head_office`, `group_mfi_credit_manager`, `group_mfi_loan_officer`, `group_mfi_auditor`, and the others in `mfi_loan/security/mfi_security.xml`.

```bash
python3 tools/sso_setup.py users tools/users.csv            # dry run: prints CREATE / LINK / UPDATE
python3 tools/sso_setup.py users tools/users.csv --apply    # writes
```

Existing users with the same email are linked, not duplicated. New users get no Odoo password.

### C4. The lending-service connection

Odoo → **Settings → Kapu lending**, or set the system parameters through the API as on staging:

| Parameter | Value |
|---|---|
| `mfi_lending_api.enabled` | `True` |
| `mfi_lending_api.base_url` | the lending URL (staging: `https://lending.staging.dibon.co.ke`) |
| `mfi_lending_api.auth_mode` | `token_exchange` |
| `mfi_lending_api.token_url` | `<issuer>/protocol/openid-connect/token` |
| `mfi_lending_api.client_id` | `odoo` |
| `mfi_lending_api.audience` | `lending-service` |
| `mfi_lending_api.upload_hosts` | the host of the service's upload links (once documents are live; ask the MFI team) |

The secret is never a setting: it comes from `odoo.conf` (step B4).

### C5. The login page (optional)

Each way in can be hidden on its own. Hidden ways still work:
- Settings → General Settings → Integrations → **Hide password login** / **Hide passkey login**;
- Settings → Users → **OAuth Providers** → **Show on login page**, per provider (for example, hide "Sign in with Odoo.com").

`/web/login?login_form=1` always shows everything, for an administrator when Keycloak is down. Keep at least one administrator who can sign in with a password.

---

## D · Check it works

1. **The redirect URI is HTTPS.** From any computer:
   ```bash
   curl -s https://roan-odoo.dibon.co.ke/web/login | grep -oE "redirect_uri=https?%3A%2F%2F[^&\"]*" | head -1
   ```
   Expected: `redirect_uri=https%3A%2F%2Froan-odoo.dibon.co.ke%2Fauth_oauth%2Fsignin`.
2. **The lending service answers.**
   ```bash
   curl -s https://<lending URL>/v1/clients
   ```
   Expected: a 401 problem with `"code":"unauthenticated"` and a `traceId`. That's the service itself, refusing a call without a token.
3. **Sign in.** In a private window: the Odoo login page → **Log in with SSO** → Keycloak → back in Odoo as that person.
4. **Read from the lending service.** **Microfinance → Clients → Lending service clients** opens with a list, possibly empty, and no error.
5. **Create a client.** On staging only, with made-up details: a client with consent → **Create in lending service** → "Created in the lending service". On production, onboard the first real client together with the MFI team.

---

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| Keycloak page: **Invalid parameter: redirect_uri** | Odoo sends an `http://` redirect URI | `proxy_mode = True` (B2) **and** `X-Forwarded-Host` in nginx (B3); check with D1. Or the URI is missing from the client's redirect URIs (A1) |
| Back in Odoo: "Access Denied", or "You do not have access to this database" | No Odoo user linked to this Keycloak `sub` | Step C3 for that person |
| "The lending service did not accept your sign-in" | Keycloak refused the token exchange | `lending-service-audience` must be a **Default** scope of `odoo` (A2); Standard Token Exchange on (A1); the secret in `odoo.conf` must match the client (B4). Then **log out and sign in again**: the old session keeps the old token |
| "Sign in with SSO to use the lending service" | This person signed in with a password or passkey | Log out and use **Log in with SSO** |
| An error that quotes a **Reference** (trace id) | The lending service itself refused | Give the reference to the MFI team. A refusal for permission means the person lacks `lending-service` roles (A4) |
| "The lending service could not be reached" | Network, allowlist, or the service is down | `curl` from the server: `docker exec $C python3 -c "import urllib.request as u; print(u.urlopen('https://<lending URL>/v1/clients').status)"`: a 401 error means it's reachable. Otherwise ask the MFI team to allow `168.144.22.7` |
| "This step is not available in the lending service yet" | The service lists the step but hasn't built it | Expected until the MFI team delivers it (D-022) |

The connector writes one line per call to the Odoo log: `lending <METHOD> <path> -> <status> in <ms> trace=<id>`.

```bash
docker logs --since 10m $C 2>&1 | grep "lending "
```

## After setup

- [ ] Revoke the Odoo API key used for this setup.
- [ ] Disable the Keycloak helper client `dibon-setup`, if one was used for the admin API.
- [ ] Remove the Postman redirect URI from the `odoo` client (A1).
- [ ] Before production use: LA-45 in [TASKLIST.md](TASKLIST.md), so that only an SSO sign-in can change anything in the lending service.
