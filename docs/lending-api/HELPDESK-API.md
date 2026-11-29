# Odoo Helpdesk API: opening a ticket from the lending service

The Kapu lending service (the MFI backend) opens a Helpdesk ticket in Odoo with
one call. Odoo module: `mfi_helpdesk`. Decision: D-025.

## The call

```http
POST https://<odoo-host>/api/mfi/v1/tickets
Authorization: Bearer <Odoo API key>
Content-Type: application/json
Idempotency-Key: <unique per ticket, at most 100 characters>   (recommended)
```

```json
{
  "subject": "M-Pesa payment not showing on my loan",
  "description": "Paid KES 1,000 via Paybill on Tuesday evening.",
  "type": "COMPLAINT",
  "priority": "HIGH",
  "clientId": "0b7e5a52-6f0c-4d8e-9c1a-3f2b7d9e4a11",
  "reference": "CASE-2026-0042",
  "contact": { "name": "Amani Otieno", "phone": "+254712345678", "email": "amani@example.com" }
}
```

| Field | Required | Rule | In Odoo |
|---|---|---|---|
| `subject` | yes | text, up to 200 characters | the ticket's subject |
| `description` | no | plain text, up to 10,000 characters; any HTML is shown as text | description |
| `type` | no | `COMPLAINT`, `QUERY` or `REQUEST` | a tag of that name, made if missing |
| `priority` | no | `LOW`, `MEDIUM`, `HIGH` or `URGENT`; default `LOW` | priority |
| `clientId` | no | the lending service's client id, up to 100 characters | linked to the Odoo client with that id; kept on the ticket either way |
| `reference` | no | your own reference, up to 100 characters | "Lending service reference" |
| `contact` | no | `name` (200), `phone` (32), `email` (200) | the customer's details; used only when Odoo has no client with `clientId` |

Any other field is refused (`unknown_field`). The ticket goes to the team set
in **Settings → Kapu lending → Helpdesk team**, or the first team if none is set.

**When Odoo does not have the client.** The ticket is still opened, with the
`contact` details. As for any Helpdesk ticket, Odoo makes a contact from the
email address. That contact is not a microfinance client.

## Answers

**201 Created**: the ticket was opened. **200 OK**: a ticket was already opened
with this `Idempotency-Key`, and this is that ticket (the body sent again is
not read). Both return:

```json
{
  "id": 42,
  "number": "42",
  "subject": "M-Pesa payment not showing on my loan",
  "stage": "New",
  "team": "Client care",
  "clientId": "0b7e5a52-6f0c-4d8e-9c1a-3f2b7d9e4a11",
  "clientLinked": true,
  "reference": "CASE-2026-0042",
  "createdAt": "2026-11-29T09:15:02Z"
}
```

`clientLinked` says whether Odoo has that client.

**Errors** are problem details (`application/problem+json`), with a `code`,
and the `field` at fault where there is one:

```json
{ "type": "urn:odoo-mfi:problem:invalid_field", "title": "priority must be one of LOW, MEDIUM, HIGH, URGENT.",
  "status": 400, "detail": "priority must be one of LOW, MEDIUM, HIGH, URGENT.", "code": "invalid_field", "field": "priority" }
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_body` | the body is not a JSON object |
| 400 | `missing_field` | `subject` is missing or empty |
| 400 | `invalid_field` | wrong type, too long, or not one of the listed values; `field` names it (`contact.phone` for a contact detail, `Idempotency-Key` for the header) |
| 400 | `unknown_field` | a field this API does not take |
| 401 | (none) | no key, or a wrong or expired key. This answer comes from Odoo itself and is not problem details |
| 403 | `not_permitted` | the key's user is not in the integration group |
| 503 | `not_configured` | Odoo has no Helpdesk team |

Retry a 5xx or a timeout with the **same** `Idempotency-Key`: you get the
ticket already opened, never a second one.

## Setting it up (Odoo admin, once per environment)

1. **Install** the module `mfi_helpdesk` (Apps; it brings Helpdesk).
2. **Choose the team.** Settings → Kapu lending → *Helpdesk team*.
3. **Make the integration user.** Settings → Users → New:
   - Name: `Lending service (API)`; login, e.g. `lending-api@roan.example`.
   - User type: **Portal**. Portal users are not billed as internal users and see no back-office screen.
   - Under the technical groups (developer mode), tick **Microfinance: lending service API (open tickets)**. Nothing else.
   - Leave it without a password. Nobody signs in as it.
4. **Make its API key.** Odoo makes a user's key only from that user's own session, so use the server shell (replace the login):

   ```bash
   docker exec -i <odoo-container> odoo shell -d <database> --no-http <<'PY'
   user = env["res.users"].search([("login", "=", "lending-api@roan.example")])
   print(env["res.users.apikeys"].with_user(user).sudo()._generate("mfi_helpdesk", "Lending service tickets", None))
   env.cr.commit()
   PY
   ```

   The key is shown once. Hand it to the lending service team through your secrets channel, never in chat or a ticket. The scope `mfi_helpdesk` means this key opens tickets and does nothing else in Odoo's API.
5. **Check it** from the lending service's network:

   ```bash
   curl -sS -X POST https://<odoo-host>/api/mfi/v1/tickets \
     -H "Authorization: Bearer $ODOO_TICKET_KEY" -H "Content-Type: application/json" \
     -H "Idempotency-Key: setup-check-1" -d '{"subject": "Setup check: please close"}'
   ```

   Expect `201` and a ticket in the team's pipeline. Close it.

**Revoking.** Settings → Users → the integration user → *Account Security* →
delete the key (or archive the user). Make a new key the same way.

## Why an Odoo API key, not a Keycloak token

The lending service calls Odoo as a machine, with no person behind the call.
Odoo 20 checks API keys on a route by itself (`auth="bearer"`), with a scope
that limits the key to this one route. A Keycloak service token would need
token validation added to Odoo for one route. If the lending service later
wants one credential scheme for every call, switch to a Keycloak
client-credentials token checked against the realm's keys (D-025).
