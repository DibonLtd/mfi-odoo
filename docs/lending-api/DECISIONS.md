# Decisions: Microfinance in Odoo over the Kapu lending API

How `mfi_loan` moves from keeping everything in Odoo to being the staff
interface over the Kapu lending service. Each decision gives what was decided,
why, its source, and what follows from it. A new decision gets the next number.
A decision is never edited in place: replace it with a new one, and mark the
old one *Superseded by D-xxx*.

**Sources** (in `finance-main/docs/`, unless marked):
- `specs/staff-workspace.md`: Odoo is the interface.
- `architecture/README.md` §2: three authorities, and "reference by id; never copy".
- `specs/back-office.md` rule 1: no business rule in the ERP.
- `modules/business-suite.md`: BS-23.
- `specs/access-keycloak.md` §5 and §7: sign-in and token exchange.
- `journeys/manual-identity-check.md` (JN-02).
- **In this repo:** `Requirements/kapu-lending.v1.yaml`, the API contract (slice 1, individual onboarding).
- **In this repo:** `Requirements/lending.json`, its WireMock stub.

| # | Decision | Status |
|---|---|---|
| D-001 | Odoo is the interface; each feature moves to the API when its slice ships | Accepted |
| D-002 | A separate connector addon, `mfi_lending_api` | Accepted |
| D-003 | Capture in Odoo first, then an explicit push to the lending service | Accepted |
| D-004 | Reference only, with a temporary local copy of personal data | Accepted, deviation |
| D-005 | Pluggable authentication; token exchange is the production target | Accepted |
| D-006 | Idempotency keys stored per action | Accepted |
| D-007 | Reads are live and never stored; the ETag is read fresh | Accepted |
| D-008 | Screens show only the actions the API returns | Accepted |
| D-009 | The push stops at a backend draft; phone and submit need the borrower present | Accepted |
| D-010 | Business clients stay local until the API supports them | Accepted |
| D-011 | Bulk push runs in the person's own requests, never in the background | Accepted |
| D-012 | The command log holds references only; refusals in English and Swahili | Accepted |
| D-013 | Local loans are not yet gated on the backend client state | Accepted, temporary |
| D-014 | Missing API planning documents are tracked as questions | Accepted |
| D-015 | Files pass through Odoo's own call, never a route of their own | Accepted |
| D-016 | Service account by client secret for now; signed client assertion is the target | Accepted, temporary |
| D-017 | Local loans are booked in Odoo Accounting, Odoo's own objects instead of custom ones | Accepted, deviation |
| D-018 | Enterprise apps are used: Accounting, Follow-up (Documents and Sign next) | Accepted, deviation |
| D-019 | Three of the portal's rules changed to fit Accounting | Accepted, Roan Capital to confirm |
| D-020 | One posting function per event, so a sync from the lending service reuses it | Accepted |
| D-021 | OCA `auth_oidc` 19.0 ported to Odoo 20 and kept in this repository; tokens in the session only | Accepted, until OCA 20.0 |
| D-027 | One source for each layer of access: services own permissions, Odoo owns roles and who holds them, Keycloak carries them | Proposed, architect to confirm (lending plan question 19); granting refined by D-028 |
| D-029 | The lending service's Keycloak client is `lending`, no longer `lending-service` | Accepted on Odoo's side; Keycloak and the lending service to switch with it |
| D-031 | My tasks: people decide approval steps in the Kapu approval engine from Odoo (kapu-approval.v1 0.1.0-draft.1) | Accepted; the engine serves it from its slice 2 |
| D-030 | Products and loan applications in the lending service, through Odoo's own loan types and loan applications (contract 1.0.0-draft.9) | Accepted; the lending service serves them slice by slice |
| D-028 | Roan Capital's eight roles loaded as access roles; every role change approved by a second person in Odoo until the approval engine exists | Accepted, temporary (until the approval engine) |

---

## D-001 · Odoo is the interface; each feature moves to the API when its slice ships

**Decision.** `mfi_loan` becomes the staff workspace over the Kapu lending
service. Client onboarding uses the lending API now (slice 1). Loans,
approvals, disbursement, payments, collections, products and partners stay as
local Odoo records, working as they do today, until the API slice for each
exists. Each then moves to the API in a task of its own (TASKLIST phases 6
onwards).

**Why.**
- The target design: Odoo only shows and asks, the lending service lends, and Fineract records (staff-workspace §1, rules 1 to 3).
- The backend ships in slices, and Roan Capital needs the whole loan cycle working in the meantime.

**Consequences.**
- For a time, two kinds of data live side by side: references to the lending service (clients), and local records (everything else).
- Every screen states which kind it shows.
- Every feature's local model is temporary and is removed when its API arrives.

## D-002 · A separate connector addon, `mfi_lending_api`

**Decision.** All HTTP, authentication, error mapping and idempotency live in
a new addon, `mfi_lending_api`, which depends on `base` and `web` only and
holds no business rule. `mfi_loan` depends on it and holds the screens and the
mapping from Odoo fields to the API.

**Why.**
- The workspace must run on Odoo Community as well (staff-workspace rule 7; back-office rule 1).
- One connector, tested alone against the stub, serves every later slice.
- Keeping transport apart from screens keeps each small.

**Consequences.**
- New slices add operations to `LendingClient`, with tests.
- The connector never imports `mfi_loan`.

## D-003 · Capture in Odoo first, then an explicit push to the lending service

**Decision.**
- A client is captured in Odoo as today.
- A **Create in lending service** button pushes the client. A list action pushes several selected clients.
- Until pushed, a client is *local only*. Nothing is ever pushed automatically.

**Why.**
- The product owner's choice (2026-11-25): staff keep working when the service is unreachable, and existing local clients can be onboarded one by one or in bulk.
- Creating a client is an officer's command, never automatic (API `createClient`; business-suite BS-20).

**Consequences.**
- A client can be in Odoo and not yet in the lending service. The partner shows this (`mfi_lending_sync`: local, in lending service, push failed).
- Pushing checks locally first: consent recorded, an individual, date of birth, ID type. A refusal is explained and makes no call.

## D-004 · Reference only, with a temporary local copy of personal data

**Decision.**
- Once pushed, Odoo keeps the lending service's client id (`mfi_lending_client_id`) as the link.
- The local personal data (ID number, date of birth, KRA PIN, phone, addresses, next of kin) **stays, read-only, until loans move to the API**. Changes go through the API, and the local copy is updated with them.
- A local document file is deleted once the lending service reports that document `STORED`. A note records that it is stored there.

**Why.**
- The rule is "reference by id; never copy" (architecture §2), so this is a **deviation**.
- It is needed because the API returns personal data masked (last three characters), and reveal answers 501 in slice 1 (it needs step-up).
- The local loan features still need the real phone: matching M-Pesa payments, SMS and WhatsApp reminders.
- Documents are copied once only: the vault is their home (architecture §2, "Odoo never holds documents with personal data").
- The product owner chose this (2026-11-25).

**Consequences.**
- A task (LA-80) purges the local copy when loans, payments and collections run on the API, or when reveal with step-up exists. That task closes this deviation.
- Until then, the local copy is treated as Restricted: masked in lists, revealed with a password and logged, as today.

## D-005 · Pluggable authentication; token exchange is the production target

**Decision.** The connector gets its bearer token from one of three providers,
chosen in Settings:

| Mode | For | How |
|---|---|---|
| `static` | The WireMock stub, local development | A fixed token from configuration |
| `service_account` | The interim, before Keycloak sign-in to Odoo is live | Client credentials at Keycloak, audience `lending-service` |
| `token_exchange` | Production | The signed-in person's token, exchanged at Keycloak for one addressed to `lending-service` (access-keycloak §7) |

- Secrets (client secret, static token) come from `odoo.conf` or the environment, never from the database.
- An exchanged token lives in the person's HTTP session until it expires and is never written to the database.

**Why.**
- Every act must be recorded against the person (staff-workspace rule 4).
- Keycloak sign-in through OCA `auth_oidc` is not yet in this repository, and no OCA `server-auth` 20.0 branch is confirmed.
- The product owner chose both modes (2026-11-25).

**Consequences.**
- In `service_account` mode, the lending service records the service as the actor. Odoo's own audit log still names the person.
- Production must not go live on `service_account` for longer than agreed. The decision to do so is recorded on the deployment's page.
- K15 (access-keycloak §12): `auth_oidc` keeps the access token on the user record. Token exchange must read the person's token from the session instead (LA-41).

## D-006 · Idempotency keys stored per action

**Decision.**
- Every POST carries an `Idempotency-Key`.
- Odoo stores each command (`mfi.lending.command`): operation, client, key, a SHA-256 hash of the request body, outcome, HTTP status, refusal code, `traceId`, who and when.
- Retrying the same operation for the same client with the same body hash, after a pending or unavailable attempt, **reuses the key**. A changed body is a new action with a new key.

**Why.**
- The API returns the first answer for a repeated key and never acts twice. The same key with a different body is refused (`idempotency_key_reused`).
- Odoo may time out, or a person may click twice. Storing the key makes every retry safe, including bulk pushes that are run again.

**Consequences.**
- `request_in_progress` (409) is retried with the same key.
- The command log is the record of what Odoo asked for.

## D-007 · Reads are live and never stored; the ETag is read fresh

**Decision.**
- Client details, checklists, documents and verifications are fetched when a screen opens and shown with their `fetchedAt`. They are never written to Odoo's database.
- Before a PATCH or a submit, Odoo reads the client again for its `ETag`.
- A 412 `stale_version` re-reads and shows the person what changed.

**Why.** Reads are live, never stored (staff-workspace rule 1; API description).

**Consequences.**
- Lists of lending-service clients are paged live from the API (`listClients`).
- The partner list can filter on Odoo's own push outcome, but not on the backend state.

## D-008 · Screens show only the actions the API returns

**Decision.**
- The onboarding screen offers a command only when it is in the client's `actions`.
- Odoo never sets a backend state and never decides eligibility.
- Odoo's own groups decide which menus and buttons show; the API's `not_permitted` (403) is shown when the person's Keycloak roles refuse an act.

**Why.**
- "Odoo never sets a state" (API).
- Roles decide what shows (staff-workspace rule 6).
- No rule lives in the ERP (back-office rule 1).

## D-009 · The push stops at a backend draft; phone and submit need the borrower present

**Decision.**
- The push does these steps: create the client, update its contact details, upload the documents already held.
- Phone confirmation (one-time code) and submit happen in the onboarding screen, with the borrower present, one client at a time.

**Why.**
- The code goes to the borrower's phone, and submit is refused until the phone is confirmed (JN-01 §3 k).
- A bulk push therefore cannot finish onboarding.

## D-010 · Business clients stay local until the API supports them

**Decision.** Pushing a business client is refused locally with a reason.
Business clients keep working as local records.

**Why.** Slice 1 supports `type: INDIVIDUAL` only.

## D-011 · Bulk push runs in the person's own requests, never in the background

**Decision.** The bulk push is driven from the browser: one call per client,
in the person's session, with progress and a result for each. No scheduled
job pushes clients.

**Why.**
- A background job has no person's token, so it could not act as the person (D-005).
- It would also hide refusals the person must act on.

**Consequences.** Closing the browser stops a bulk push. Running it again
continues safely (D-006).

## D-012 · The command log holds references only; refusals in English and Swahili

**Decision.**
- The command log and Python logs hold references only: the operation, Odoo's record id, the lending-service id, the key, the status, the code and `traceId`. Never a request body, name, phone, ID number or file.
- The log is kept 13 months.
- Each of the API's 21 refusal codes has a message in English and Swahili. The field at fault is named, and `traceId` is shown for reporting.

**Why.**
- The call log keeps references only, for 13 months (staff-workspace §6, §7).
- Branch on `code`, never on `detail`; `detail` is for developers (API).
- Every message in English and Swahili (staff-workspace rule 10).

## D-013 · Local loans are not yet gated on the backend client state

**Decision.** A loan can still be captured locally for a client that is local
only, or not yet `ACTIVE` in the lending service.

**Why.**
- Loans are local until their slice ships (D-001).
- Gating them on a live read now would stop daily work whenever the service is unreachable.

**Consequences.** When loans move to the API, the lending service decides
(LA-60), and this decision is superseded.

## D-014 · Missing API planning documents are tracked as questions

**Decision.** The API description cites documents this repository does not
hold: `staff-api-plan.md` (plan questions 2, 3, 6 and 18, proposals A1 and A2)
and `docs/tasks/step-2-conventions.md`.

- Where they leave a behaviour open, Odoo follows the contract and its examples.
- The gap is listed in HANDOFF.md's questions for the backend team.

**Consequences.**
- The document-type catalogue is not fixed. Odoo's mapping of its document kinds to the API's types is configuration in one place (`DOCUMENT_TYPES`), so it can change without touching screens.

## D-015 · Files pass through Odoo's own call, never a route of their own

**Decision.** A file uploaded from the onboarding screen travels, base64
encoded, in the screen's ordinary call to Odoo (`mfi_lending_command`,
`upload_file`). Odoo then:
1. checks the type (JPEG, PNG or PDF) and the size (10 MB, proposed);
2. asks the lending service for an upload address;
3. sends the file there;
4. reports it sent.

The file is never written to Odoo's database or filestore on the way. The
address must be HTTPS, on a host listed in the settings, and receives no token
of ours.

**Why.**
- No extra HTTP route to secure.
- The person's session and rights apply as for every other command.
- The vault is the document's home (architecture §2).
- A browser-direct upload to the vault would need the vault to accept Odoo's origin, which is not in the contract (Q-04).

## D-016 · Service account by client secret for now; signed client assertion is the target

**Decision.** The `service_account` mode signs in with the `odoo` client's
secret, read from `odoo.conf` or the environment.

**Why.** It works with Keycloak as configured today, without key handling in
Odoo.

**Consequences.**
- access-keycloak §4 asks service accounts to use a signed client assertion, with the key in OpenBao.
- That change is tracked as LA-44. It touches only `services/auth.py`.

## D-017 · Local loans are booked in Odoo Accounting, Odoo's own objects instead of custom ones

**Decision.** Until loans move to the lending service, a local loan is booked in
Accounting, following the pattern of Odoo's `account_loans` but on the lending
side. Nobody computes a schedule: everything comes from the loan type's defaults.

| Event | Odoo object |
|---|---|
| Loan type | `mfi.product` holds the defaults. It links a principal product and an interest product (`product.product`, no tax), so reports group by loan type |
| Disbursement | A customer invoice (`mfi_kind = loan`): principal on the principal account, interest on interest income. Its payment term, "Daily over N days", made once per term, splits the receivable into one dated line per day. Then an outbound payment of the net amount into the principal account, and deducted fees moved to fee income. The principal account then clears |
| Upfront fees | A fee invoice (`fee`) paid by the recorded reference |
| Repayment | An `account.payment`, reconciled with the loan's open receivable lines, oldest due first |
| Unmatched money | A payment with no client. **Apply to a loan** reconciles it later; bank statements reconcile in Accounting |
| Reversal | The payment goes back to draft and its entry is cancelled, never deleted. The loan reopens |
| Default interest | A daily invoice (`penalty`) for the days accrued |
| Early settlement | A credit note (`settlement`) for the interest not charged |
| Write-off | A credit note (`write_off`) to the write-off account |
| Arrears, ageing, PAR | Computed from the open receivable lines; Accounting's Aged Receivable |
| Reminders | Accounting's follow-up levels (SMS), whose daily run is the "send automatically" switch |
| Contacts, promises | Activities on the loan (Visit, Promise to pay, Call) and the chatter |

**Deleted:**
- `mfi.loan.installment`, `mfi.payment` and `mfi.collection.note`;
- the allocation and reallocation engine;
- the reminder cron;
- the report wizard (income is Accounting's Profit and Loss);
- a planned M-Pesa reconciliation model. Not needed: each loan invoice's payment reference is the loan number, which Odoo's standard statement matching already uses.

Accounts, journals and products are made per company the first time they are
needed (`res.company._mfi_accounting`), from its chart.

**Why.**
- The product owner asked to reuse Odoo instead of building our own (2026-11-25).
- `account_loans` books borrowing only (interest as an expense, monthly `pyloan` schedules), so its pattern is reused and the module is not.

**Consequences.**
- Odoo holds loan balances, against architecture §2. This is interim: when loans move to the lending service (LA-60), the core holds them, and Odoo receives what is fetched for analysis (D-020).
- Microfinance roles read only the journal entries that carry a loan (an `ir.access` domain). Finance gets invoicing rights; Auditors get read-only Accounting.

## D-018 · Enterprise apps are used: Accounting, Follow-up (Documents and Sign next)

**Decision.** `mfi_loan` depends on `account_accountant` and `account_followup`.
Documents and Sign come with the client clean-up (TASKLIST LR-20 onwards).

**Why.** Roan Capital runs Enterprise. The product owner chose them (2026-11-25).

**Consequences.** This deviates from staff-workspace rule 7 (Community only). The
connector, `mfi_lending_api`, stays Community-only.

## D-019 · Three of the portal's rules changed to fit Accounting

These are rules from the old portal's code, questioned rather than copied.
**Roan Capital's finance lead to confirm.**

1. **Instalments.** They are equal to the cent, with the last taking the remainder (433.33 × 29 + 433.43 on KES 13,000 over 30 days). Before, they were rounded up to whole shillings (434 × 29 + 414). Odoo's payment term computes them this way. A KES 1 cash rounding was rejected: it needs a rounding account and changes what is owed.
2. **Order of payment.** A payment now goes to the oldest due line first, so instalments before the default interest charged on them. The portal took default interest first. CBK's lender regulations (reg 56(3)) ask for principal, then fees and charges, then interest, which the new order follows more closely.
3. **Interest recognised at disbursement.** Interest is credited to income when the loan is booked, not day by day. This is simple and fits 14- and 30-day loans. Deferring it (unearned interest, recognised monthly) is a task to add if the accountant asks.

The loan's priced fees (`mfi.loan.fee`) are kept, not cut as planned. The quote
and the agreement need them before any invoice exists, so they are a snapshot,
not a duplicate.

## D-020 · One posting function per event, so a sync from the lending service reuses it

**Decision.** Each money event is posted by one method of the loan:
- `_mfi_post_loan` (disbursement);
- `_mfi_register_payment` and `_mfi_apply` (repayments);
- `_accrue_penalty` and `_mfi_post_charge` (default interest, settlement rebate, write-off).

Screens, wizards and the sample data call only these.

**Why.**
- The data will come from the MFI backend: once loans move to the lending service, Odoo stops deciding and keeps what it fetches, for analysis (product owner, 2026-11-25).
- A sync then calls the same functions with the fetched loans and repayments, and every report keeps reading one ledger.

**Consequences.** When the sync arrives, the local workflow's checks are bypassed
for fetched loans (the service has already decided). The postings stay the same.

## D-021 · OCA `auth_oidc` 19.0 ported to Odoo 20 and kept in this repository; tokens in the session only

**Decision.** Keycloak sign-in uses OCA's `auth_oidc`
(OCA/server-auth 19.0, commit 357c210), ported to Odoo 20 and kept at the root
of this repository until OCA publishes 20.0. It is a generic OpenID Connect
client, and Keycloak is its provider. The port changes:

- **Imports.** `werkzeug.urls` is gone in Werkzeug 3 and is replaced by `urllib.parse`; `tools.ormcache` becomes `api.ormcache`. The Font Awesome classes on the two Azure presets are removed.
- **PKCE and nonce per sign-in.** The verifier and the nonce are made for each sign-in and kept in the session. Upstream had one fixed verifier per provider, and its nonce was never checked. The ID token's nonce is now checked.
- **No provider token in the database (access-keycloak K15).** Odoo's own sign-in still compares a secret stored on the user (`oauth_access_token`) right after the redirect. That secret is now a random one-time value. Keycloak's access and refresh tokens go into the person's session (`auth_oidc/session.py`).
- **No secrets on the login page.** The client secret and verifier are removed from the providers handed to it.
- **No demo provider.** The demo provider (it linked users by username) is dropped.

`mfi_lending_api` reads the session keys, renews the access token with the
refresh token, and exchanges it for the lending service's audience. It does not
depend on `auth_oidc`: the session keys are the contract.

**Why.**
- Odoo 20's own `auth_oauth` uses the implicit flow and stores the access token on the user, which access-keycloak §4 and K15 forbid.
- OCA had no 20.0 release (2026-11-27).
- The product owner chose to port it.

**Consequences.**
- When OCA publishes 20.0, compare it with this port, keep the session-token change (or contribute it upstream), and remove the copy.
- Keycloak access tokens last minutes, so the refresh token is what keeps MFI calls working through a working day. It lasts as long as the Keycloak session.

## D-022 · Contract 1.0.0-draft.3, and steps the service lists before it has built them

**Decision.** Odoo follows `kapu-lending.v1.yaml` 1.0.0-draft.3 and works
with the lending service as it is built (`lending-main`, slice 1 part 1: create,
list, read and update a client).

- **Corrections (proposal A1, Q-02).** `PATCH /v1/clients/{id}` takes the identity details: names, ID type and number, date of birth, KRA PIN. The onboarding screen opens its edit form on the field a check marked `CORRECTION_NEEDED`. Odoo checks a date of birth in the past and the KRA PIN's form before sending. If the service accepts a change that Odoo's own rules then refuse, the screen warns instead of undoing the accepted change.
- **New codes.** `internal_error` (500) is shown with its reference and can be retried like any unavailable answer. `request_not_supported` is reported as a fault in Odoo.
- **Tracing.** Each call sends a W3C `traceparent` whose trace id is the one Odoo logs, so one reference finds both sides.
- **Phone in the list.** The live list no longer shows a phone: `ClientSummary` dropped it.
- **Unbuilt steps.** The service lists `send_phone_code`, `request_document_upload` and `send_upload_link` in a draft's `actions` before it has built them; those calls answer `404 not_found`. Odoo treats a 404 on a step as "not available yet" when the client itself still reads (`_step_not_built`, `_client_exists`):
  - the push still succeeds, and the held ID and photo stay in Odoo until uploads exist;
  - the screen opens, with "documents not offered yet" in place of the list;
  - a step button answers "This step is not available in the lending service yet".

**Why.** The service is delivered in slices behind one contract. A 404 on a step under a client that exists says the step is missing, not that the record is. Failing the whole push or screen for it would block onboarding that the built part already supports.

**Consequences.**
- When a step is built, nothing changes in Odoo: the call succeeds and the guard is never reached.
- If the service later answers `501 not_implemented` for unbuilt steps, as the contract describes, the message already exists (`not_implemented`).
- Roles: the service reads only `resource_access.lending-service.roles` (`client.read`, `client.create`, `client.update`, `client.phone`, `client.documents`, `client.submit`, `client.reveal`). Staff need these client roles in Keycloak, besides their Odoo groups.

## D-023 · CRM in front of onboarding; the client keeps its lead (`leadRef`)

**Decision.** An enquiry is a CRM lead, worked through Odoo's own pipeline.
Once the opportunity reaches a stage marked **Ready for onboarding**
(Qualified, Proposition and Won by default; set per stage in CRM →
Configuration → Stages), **Onboard client** opens a new client form filled from
it: name split into first, middle and last, phone, email, town. Saving it links
both ways: the opportunity's customer is the client, and the client keeps the
opportunity (`mfi_lead_id`, "Onboarded from"). Then **New loan application**
on the opportunity opens an application for that client, with the
opportunity's expected revenue as the amount. Applications are counted on the
opportunity, as quotations are in Sales.

- **`leadRef`.** "Create in lending service" sends `leadRef: "odoo-lead-<id>"` for a client onboarded from an opportunity (contract: `CreateClient.leadRef`, at most 100 characters), and nothing for one that was not. The opportunity shows its reference. Like the identity details, it cannot change once the client is in the service.
- **Dependency.** `mfi_loan` now depends on `crm` (closes the "Blocked by" of LA-69).
- **Rights.** Onboarding and new applications need the same Microfinance roles as on the client form. The opportunity fields on the client and the loan show only to people with CRM access.
- **Not automatic.** Nothing marks the opportunity won or lost: the officer does, as in Sales.
- **Onboarded once.** Onboarding takes the basic details once; a client then has any number of loan applications, as an opportunity has quotations. A returning client's new opportunity is linked to the existing client (matched by phone, then email) instead of onboarding again, and goes straight to New loan application. The onboarding steps check the ID number at step 1 and stop if that ID is already a client.
- **Guided steps, each done in the lending service (D-026).**

**Why.** Reuse Odoo's CRM (pipeline, activities, lost reasons, reports)
instead of a lead model of our own. The lending service refuses a second
client made from the same lead and names the first, so a reference that never
changes is enough to find it.

**Consequences.** On upgrade, CRM is installed if it was not, and a migration
marks Qualified, Proposition and Won as ready for onboarding.

## D-024 · Statements and finances belong to each loan application; onboarding needs the ID once

**Decision.** Onboarding records what does not change: identity, contact,
business and bank, next of kin, and the ID once. Each loan application records
what does:
- its own fresh 6-month M-Pesa or bank statement, attached to the application, checked when it goes to the officer and again before approval ("Still outstanding");
- the client's finances now (tab *Cash flow*): daily income, stock value and turnover, M-Pesa and bank cash flow over 6 months, loans elsewhere.

The client's required documents are the national ID (individual), or the
registration certificate and the director's ID (business). A passport photo is
still accepted and sent to the lending service, but no longer required by Odoo.

**Why.** Statements and cash flow are a snapshot. Taken at onboarding, they are
stale by the next loan.

**Consequences.**
- Statements already attached to a client stay there but no longer count: the next application needs a fresh one. Statements were never sent to the lending service, so the push is unchanged.
- The finance fields left the client. A migration (20.0.0.8.0) copies each client's recorded figures onto their latest application.
- The lending service may still ask for the photo in its own checklist; the onboarding screen shows what it asks for.

## D-025 · The lending service opens Helpdesk tickets with an Odoo API key

**Decision.** A new module `mfi_helpdesk` adds `POST /api/mfi/v1/tickets` (see
[HELPDESK-API.md](HELPDESK-API.md)). The lending service signs each call with
the API key of a dedicated portal user in the group *Microfinance: lending
service API (open tickets)*. The key's scope (`mfi_helpdesk`) limits it to this
route. The ticket is written as that user, with no other rights. A ticket names
the service's `clientId`; when Odoo has that client, it is the ticket's
customer. An `Idempotency-Key` makes retries safe. Errors are problem details
with `code` and `field`, as in the lending API.

**Why.** Odoo 20 checks bearer API keys on a route by itself
(`auth="bearer"`, `bearer_scope`), so no token validation needs to be built.
The kinds of ticket (complaint, query, request) are tags, because Odoo 20's
Helpdesk has no ticket types.

**Consequences.**
- Revoke and rotate the key in Odoo (the user's Account Security tab).
- If the lending service wants Keycloak for every call, replace the API key with a client-credentials token checked against the realm's keys. Only the controller's authentication changes.
- The sample data's Helpdesk tickets now use tags too: they failed silently on Odoo 20.

## D-026 · Onboarding steps, each completed in the lending service before the next

**Decision.** A new individual client is onboarded in five steps on the client
form (`static/src/client_steps`), Back / Next, *Show whole page* at any time:

| Step | What the officer does | Lending service call |
|---|---|---|
| 1 Identity | Names as on the ID, ID type and number, date of birth, KRA PIN, phone, email, consent. **Verify identity** | Odoo saves, then `POST /v1/clients` (with `leadRef`), then a `PATCH` with the email |
| 2 Phone | **Send code**, type the code the client reads out, **Verify** | `POST …/phone-verification`, then `…/confirm` |
| 3 Details | Address, business and bank, next of kin. **Save and continue** | `PATCH /v1/clients/{id}` |
| 4 Documents | Upload the ID, photo and KRA PIN certificate, or text the client a link | `POST …/documents`, `PUT` to the upload address, `…/complete`; or `POST …/upload-links` |
| 5 Submit | A checklist of what the service verifies, then **Submit to lending service** (offered only when the service lists `submit`) | `POST …/submit`, then the onboarding screen follows `…/verifications` |

A step the service refuses stays on that step with the refusal. A step the
service has not built yet says so and can be skipped. A business client is
not in the service yet: its steps only capture, and save at the end.

- **Documents go to the lending service; Odoo keeps a reference.** An upload leaves an `mfi.client.document` with the service's document id and no file, so Odoo's own check (documents complete) counts it. Once a client is in the service, its document list in Odoo is read-only.
- **Details after the push.** Email, address, business and next of kin may now be changed in Odoo after the push: each change is sent at once as a `PATCH`, and refused with the service's answer (the change is not saved) when the service refuses it, for example once the client is submitted. Names, ID, date of birth, KRA PIN and phone still change only through the onboarding screen (corrections).

**Why.** Roan Capital wants each verification visible at its step: identity
when the ID is entered, the phone with its code, then the documents, then
submit. The contract's flow has the same order.

**Consequences.** The file passes through Odoo's server on its way to the
upload address (the contract allows the browser to send it directly; this
needs CORS on the upload host). It is never stored.

## D-027 · One source for each layer of access: services own permissions, Odoo owns roles and who holds them, Keycloak carries them

**Decision.** Access has three layers. Each is defined in exactly one place
and copied, never retyped, everywhere else (module `auth_keycloak_users`).

| Layer | Example | Defined in (the one source) | Copied to, by whom |
|---|---|---|---|
| 1 · **Permission**: one action in one system | `client.submit`; Odoo's *Loan Officer* group | **Each system's own code.** The lending service's `Permission` enum (`lending-domain`), which names its `lending-service` client roles; Odoo's groups in each module's XML | The `lending-service` client roles in Keycloak, set up with the service. Odoo reads them (**Keycloak permissions**) and never makes, renames or deletes one |
| 2 · **Access role**: a job's bundle of permissions | `credit-officer` = Odoo *Loan Officer* + `client.read`, `client.create`, `client.update`, `client.phone`, `client.documents`, `client.submit` | **Odoo**: one *Access role* record per role in the institution's position-to-roles table (handbook HB-10), with its Odoo groups, its service permissions and the roles it is never held with (HB-11) | A Keycloak **realm role** with the same key, a composite of those permissions and marked `managed-by=odoo`, published by Odoo |
| 3 · **Holder**: who has which role | Jane is a `credit-officer` | **Odoo**: the user's *Access roles*, or the role's *Held by* | The realm role mapped to the user in Keycloak, by Odoo |

How it reaches each system:

- **Odoo.** Each access role has an Odoo group of its own that implies the role's groups. Holding the role means being in that group, so Odoo gives and takes away the rights itself. Nothing else has to be kept in step.
- **Keycloak.** Odoo creates or updates the realm role and its composites, and maps it to each holder. Odoo changes only realm roles it made, marked by the attribute `managed-by=odoo`. A role made by hand in Keycloak is never touched, and Odoo refuses to take over one of the same name.
- **The lending service.** No change. Keycloak expands the composite, so the person's token carries `resource_access.lending-service.roles` with exactly the role's permissions. Lending reads them as today and keeps no map (`docs/keycloak-client-roles.md`).
- **The approval engine** (when built). It reads the institution's role names from `realm_access.roles`, as access-keycloak §6 expects.

**Why.**

- **One place to change anything.** A new permission is a code change in its service. A role's contents, or who holds it, is a change in Odoo. Nobody edits Keycloak by hand, so there is nothing to forget.
- **It is what the parts already assume.** Lending wants institution roles as composite realm roles of its client roles, and no map of its own (plan question 19). Finance's handbook puts the position-to-roles table in Odoo (HB-10) and makes Odoo the start of joiners, movers and leavers (JN-18). Access-keycloak §6 has "the provisioning service" map roles; Odoo is that service in R1.
- **Odoo and Keycloak can't drift.** Before this, Odoo's groups and Keycloak's roles were two lists kept by hand.

**Source.**

- `lending-main/docs/keycloak-client-roles.md` and the `Permission` enum.
- `finance-main/docs/specs/access-keycloak.md` §6.
- `finance-main/docs/handbook/roles-and-positions.md` (HB-10, HB-11, HB-12).
- `finance-main/docs/journeys/staff-access.md` (JN-18).

**Consequences.**

- **Granting is direct for now.** Access-keycloak §6 and JN-18 step 3 say a role is granted only after a second person approves it (`access.role.change` in the approval engine), and a nightly comparison flags any mapping without an approval. Until the approval engine exists, Odoo grants when a holder is set, and the audit is Odoo's own log of user and group changes. When it exists, setting a holder becomes a request: Odoo maps the role only once it is approved, on its effective date. Only `_keycloak_sync_roles` changes.
- **The role list is Roan Capital's to confirm.** Odoo's current groups (Loan Officer, Credit Manager, Head Office, CEO, Finance, Collections, Auditor, Super Admin) don't line up with HB-10 (`credit-officer`, `committee`, `head-office-committee`, `finance`, `finance-lead`, `collections`, `complaints`, `compliance`, `partner-manager`, `auditor`, `administrator`, `access-approver`). The access roles should follow Roan Capital's own list (its delivery map, open answer 7). Each one names the Odoo groups it gives, so the groups themselves need not change.
- **Lending's permissions should be created from its code.** On the sandbox they were added in the admin console by hand (26 Nov). If they came from the service's own setup, for example a realm import generated from `Permission`, layer 1 would truly have one source. For the lending team.
- **Positions next.** HB-10 maps job positions, not people, to roles. When Roan Capital uses Odoo's Employees app, an access role can be attached to a job position, so recording someone in a position sets their roles. Until then, roles are set on the user.
- **A published key never changes.** People's tokens and the approval chains use it. To rename a role, make a new one and move its holders.
- **The admin client needs `manage-users`, and `manage-realm` to create realm roles.** Without `manage-realm`, publishing fails with 403. Keycloak's own rule still applies: a client can only grant roles it may manage.

## D-028 · Roan Capital's eight roles loaded as access roles; every role change approved by a second person in Odoo until the approval engine exists

Refines D-027's first two consequences. Nothing else in D-027 changes.

**Decision.**

1. **The role list is Roan Capital's own eight positions.** Its owner agreed them (`finance-main/docs/customers/roan-capital.md` §7, open answer 7, FS-811). Module `roan_access_roles` loads them once as access roles. It is Roan Capital's own data: installed by hand on its databases only, never by itself, so another institution's database gets no Roan role. They are Odoo data (`noupdate`), changed in Odoo afterwards like any other access role.

   | Key | Odoo group | Lending permissions | Never held with |
   |---|---|---|---|
   | `loan-officer` | Loan Officer | `client.read`, `create`, `update`, `phone`, `documents`, `submit` | — |
   | `credit-manager` | Credit Manager | the same (it may originate) | `finance-cashier` |
   | `head-office` | Head Office | `client.read` | `finance-cashier` |
   | `ceo` | Chief Executive Officer | `client.read` | `finance-cashier` |
   | `finance-cashier` | Finance / Cashier | `client.read` | `credit-manager`, `head-office`, `ceo` |
   | `collections-officer` | Collections Officer | `client.read` | — |
   | `auditor` | Auditor | `client.read` | every other role |
   | `super-admin` | Super Admin | none | none |

   The conflicts come from the same section's "never folded":
   - Whoever prepares a payout never approved the loan, so `finance-cashier` is never held with a loan approver.
   - The user administrator may also be the CEO (Roan, 10 December 2026; before, `super-admin` was never held with `ceo`). The CEO still approves role changes, and approving one's own request stays refused.
   - The auditor is outside the staff and changes nothing, so it is held alone.

   `client.reveal` is in no role until step-up exists (lending plan question 3). The lending permissions attach the first time they are loaded from Keycloak (`permission_keys`). From then on, each role's own list is the only one.
2. **A second person approves every role change** while "Role changes need a second person's approval" is on (`keycloak.access.request`):
   - **Requests only.** A person's access roles change only through an access request: who it is for, roles to give or take away, a reason, and a date it takes effect. A direct change is refused, on the user, on the role's *Held by*, and when creating a user.
   - **Conflicts are refused when asked.** A request that would give one person two roles never held together is refused before anyone decides (HB-11).
   - **Who decides.** A holder of the approver role decides. For Roan Capital that is `ceo` ("approves role changes", §7, four staff). With no approver role set, an Odoo administrator decides. Never whoever asked, nor the person it is for. If no one else can decide, the request can't be asked.
   - **When it applies.** On approval, the change applies on its date, by the scheduled action, never before (JN-18 steps 3 and 6). It then reaches Keycloak as in D-027.
   - **The record.** Every step is in the request's chatter: who asked, who decided, when and why. The approvers get a to-do.
   - **No forging.** The state, the decision and who asked can't be written directly, only by the request's buttons. A request can't change once asked.

**Why.** D-027 left the role list and the second person open. Both are answered: the role list by Roan Capital (§7), and the second person by access-keycloak §6 and JN-18. Waiting for the approval engine would have meant granting roles with no second person in the meantime, which the controls forbid.

**Consequences.**

- **When the approval engine exists,** `action_submit` files an `access.role.change` there instead, and the engine's approval calls `_apply`. The requests, their effective dates and the guard stay. The engine's nightly comparison then has an approval behind every mapping Odoo made.
- **Changes to the role definitions** (a role's groups or permissions, HB-12) are not yet requests. They are logged in Odoo, and only Settings administrators can make them. The approval engine's rule 11 covers them later.
- **With three or four staff,** one person holds several roles (§7, FS-982). The conflicts above are switched off for now (Roan, 10 Dec 2026): any roles may be held together; the "Never held with" field stays, so they can be set again under Access roles. The approval engine's own rule against deciding one's own request is the one this follows now.

## D-029 · The lending service's Keycloak client is `lending`, no longer `lending-service`

**Decision.** Odoo addresses the lending service's tokens to the Keycloak client **`lending`**. The person's lending permissions are that client's roles (`resource_access.lending.roles`).

- `mfi_lending_api`: the **Audience** setting defaults to `lending`.
- `roan_access_roles`: Roan Capital's roles include `lending:client.read` and the rest.
- Access roles (D-027) take their permissions from the service named in **Services with permissions**, now `lending`.

**Why.** The client is being renamed in Keycloak (2026-12-03).

**The switch has to happen in all three places together:**

| Where | Today | Change to | If it is out of step |
|---|---|---|---|
| Keycloak (`staff` realm) | client `lending-service` with the seven `client.*` roles; the audience mapper `lending-service-audience` on `odoo` | a client `lending` with the same seven roles; an Audience mapper for `lending` on `odoo`; token exchange to `lending` allowed | Keycloak refuses Odoo's token exchange |
| Lending service | `spring.security.oauth2.resourceserver.jwt.audiences=lending-service`; `ActorArgumentResolver.CLIENT_ID = "lending-service"` | both `lending`; the contract's and stub's wording follows | **401** on every call (wrong audience), or **403** on every call (permissions read from the old client) |
| Odoo | Settings → Kapu lending → **Audience**: `lending-service` (saved on staging) | `lending`. A new database gets it by default | as above |

**Order:**
1. Create `lending` in Keycloak beside `lending-service`.
2. Switch the lending service.
3. Change **Audience** in Odoo at the same moment, and in **Services with permissions** (Settings → Users), then **Load permissions from Keycloak** and **Publish all to Keycloak**.
4. Remove `lending-service` once nothing calls it.

**Consequences.**

- Saved settings are **not** changed by the upgrade. A database keeps the audience it has until an administrator changes it. That is how step 3 lines up with step 2.
- Access roles already published with `lending-service` permissions keep them until the permissions are loaded from the new client and the roles re-published. Roan Capital's data module ships with `lending:` keys.
- Lending's own documentation (`docs/keycloak-client-roles.md`) and the contract name `lending-service` throughout. They change with the service, for the lending team.

## D-030 · Products and loan applications in the lending service, through Odoo's own loan types and loan applications (contract 1.0.0-draft.9)

**Decision.** Contract draft.9 adds products (versions, validate, preview, approval, CBK's letter, scheduling, the KID) and loan applications (quotes, guarantors with consent codes, collateral, documents, submit, withdraw, the offer and its signed copies). Odoo reaches them through its own models where they fit, and builds a screen only where none does:

| Lending service | In Odoo | Why |
|---|---|---|
| Product | **Loan type** (`mfi.product`), linked by `mfi_lending_product_id` | Loans, fee bands and accounting products already use it. *Load products from the lending service* links or adds loan types; *Create in lending service* starts a product from a loan type |
| Product versions: terms, validate, preview, submit, CBK letter, schedule, KID | The **Product versions** screen (`static/src/lending_desk`), opened from the loan type | Versions are drafts the service holds and decides; no Odoo record fits |
| Application | **Loan application** (`mfi.loan`), linked by `mfi_lending_application_id` | Chatter, activities, the CRM opportunity, documents, lists, reports and accounting work as they do |
| Guarantors | **`mfi.loan.guarantor`** lines on the loan | The contract allows several, each with its own register check and consent |
| Collateral | The loan's **chattel lines** (`mfi.loan.chattel`), now any collateral type | Already the loan's security |
| Application documents | The loan's **documents** (`mfi.client.document`), with *Evidence for* a collateral item | Already on the loan |
| Quote, offer | Read live: the quote's summary kept on the loan; the offer in the *Record signed copy* wizard | They change as the service decides |

- **The service decides.** A linked loan shows the lending service's state (`mfi_lending_state`) and only the actions it offers (D-008). The local approval chain and pricing stay for loans decided in Odoo.
- **Copies for Odoo's lists and reports.** Odoo keeps the state, the quote's summary, what is still missing, and the guarantors' and collateral's state. They are refreshed when the loan is refreshed and every 30 minutes for open applications. This is a deviation from D-007 of the same kind as D-004.
- **Calls** go through `services/lending_products.py` and `services/lending_applications.py`. Commands are logged with their Idempotency-Key (D-006). An edit or submit reads first for its ETag (D-007). A 404 on a part the service doesn't serve yet says "not available in the lending service yet".
- **Permissions** are the service's own: `product.read`, `product.draft`, `product.submit`, `product.cbk`, `application.read`, `application.create`, `application.update` and `application.submit`, mapped to Odoo groups in `rules.PERMISSIONS`. Roan Capital's Credit Manager owns products; two other people approve them. The service checks the person's roles again.
- **Approving or declining** is not in lending's contract: it is the approval engine's, with its own contract.

**Why.** Odoo already has loan types and loan applications with everything around them (accounting, CRM, chatter, reports). Parallel screens would split one loan's story in two. Reusing them keeps one record per loan, while the lending service stays the authority.

**Source.** `Requirements/kapu-lending.v1.yaml` 1.0.0-draft.9 and its stub `Requirements/lending.json`; the lending team's note of 4 December 2026.

**Consequences.**

- **Not served yet.** The lending service doesn't serve products or applications yet (only the stub does). On staging these show "not available in the lending service yet" until each slice ships.
- **Product terms.** The commercial core (amounts, terms, frequency, interest, fees, grace, default interest, loans at once, purposes) has fields. Every other term is edited in *All terms* and checked by the service's own *Validate*, which names each term at fault.
- **Loan terms.** An Odoo loan sends its principal and its term in days with daily repayments, as Roan Capital's loans are. Other frequencies come with the product terms that offer them.
- **Signed copies.** A signed copy is recorded with its signers by role (borrower, guarantor, loan officer, legal representative) and its scan is attached in the loan's chatter. The lending service can't check signatures; whoever approves the payout sees the copies (MF-11).

## D-031 · My tasks: people decide approval steps in the Kapu approval engine from Odoo (kapu-approval.v1 0.1.0-draft.1)

**Decision.** The approval engine answers one question: may this act happen yet? The lending service submits a request for each act (a loan application, a product version). The engine freezes the institution's chain of steps on it, and people decide each step. Odoo makes only a **person's** calls, as the contract assigns them:

| Call | In Odoo |
|---|---|
| `GET /v1/requests?assignee=me` / `originator=me` | **My tasks** (Microfinance → Lending): *To decide* and *I submitted* |
| `GET /v1/requests/{id}`, `/history` | The request: its chain (steps, roles, quorum), decisions and history |
| `POST .../steps/{seq}/decisions` | **Approve / Return / Decline**, as myself or as a stand-in for an away member; a reason is required to return or decline |
| `POST /v1/steps/{id}/{seq}/reopen` | **Reopen** a stalled committee step (administrators) |

- **Not in Odoo:** submit, resubmit, withdraw and preview belong to the lending service, on its own credentials. Mandates come with the engine's slice 4.
- **Each request opens its Odoo record.** A loan application opens its loan; a product version opens the Product versions screen. A loan shows **Approval** once the lending service names its request (`approvalRequestId`, kept as `mfi_approval_request_id`); a product version in approval shows it too.
- **The engine applies every rule:** the originator never decides (rule 2), nobody decides two steps in a row (rule 3), quorums, stand-ins, and step-up for steps that move money. Odoo shows only the actions a request offers (D-008). It names the engine's reason when it refuses (`not_eligible` carries it in `detail`). It keeps out only who never decides (auditors).
- **Connection:** `mfi_lending_api`'s `ApprovalClient` shares the lending client's sign-in, errors and logging, with the engine's own address and audience (`approval-engine`) in Settings. Exchanged tokens are cached per audience, so a lending token is never sent to the engine. Decisions go through the command log with their Idempotency-Key (D-006), and into the audit log against the loan.
- **A recorded decision is never reported as failed:** the loan's refresh after it is best-effort and logged.

**Why.** Lending's contract leaves approving to the engine ("My tasks calls the approval engine directly"). Odoo is where staff work, and each request belongs to a loan or product they already have open.

**Source.** `Requirements/kapu-approval.v1.yaml` 0.1.0-draft.1 (8 December 2026).

**Consequences.**

- **Step-up (from the engine's slice 3):** a step that moves money needs a fresh sign-in with a one-time code. Odoo says so; signing the person in again at that level from the screen is still to build.
- **Loans decided in Odoo keep Odoo's own approval chain** (Approvals); only loans in the lending service use My tasks.
- **Until the engine serves requests** (its slice 2), My tasks says "not available yet".


## D-032 · An application link leads to onboarding, never straight to a loan (8 December 2026)

**Decision.** What a customer fills in on the application link starts **onboarding**, as for a walk-in:

- **On submission** the opportunity moves to the first stage ready for onboarding (Qualified), and the review to-do says *Onboard client*. **Onboard client** opens the onboarding steps (the client form), filled from what the customer entered.
- **Already a client?** Matched by ID number, then phone, then email, at submission and at Onboard client. The opportunity is linked to that client and goes on from where the client's onboarding stands. It is never onboarded twice, and the chatter says so.
- **A loan application waits for onboarding.** With the lending service on, *New loan application* appears only once the client is in the lending service. It checks, live, that the client is `ACTIVE` (contract draft.10: opened in Kapu Core). Until then the opportunity shows **Continue onboarding**, and its application status is **Onboarding**. **Onboarded** (and its time, for the lead generator's turnaround) means onboarding is finished.
- **Smart buttons both ways.** The opportunity has Applications, Onboarding and Contact. The client has Opportunities, Onboarding (in the lending service or only in Odoo) and Applications.

**Why.** Lending lends only to an active client (`client_not_active`). Staff should see the next step, not find out from a refusal.

## D-033 · Contract draft.10: active clients are read from Kapu Core (8 December 2026)

**Decision.** `Requirements/kapu-lending.v1.yaml` and the stub are draft.10.

- An `ACTIVE` client's names and masked IDs come live from the core. The clients list shows a note when the page says `coreUnavailable`, and names Odoo's own client on those rows.
- The onboarding screen shows `coreClientId`. A 503 `dependency_unavailable` names Kapu Core among the services that may not have answered.
- Odoo still stores none of it (D-007).

## D-034 · A role picked on the user form is the access role, in Keycloak too (9 December 2026)

**Decision.** A person holds an access role when they have the role itself (its *Access role:* group, from the Access roles tab or a request), **or** every group the role gives, picked on the user form (Settings → Users: Microfinance → Loan Officer).

The second way counts alike everywhere:
- Odoo maps the role's realm role in Keycloak, when the user is created and whenever their groups change.
- The Access roles tab shows the role.
- The never-together rule applies (HB-11).
- With approval on, the change needs an approved request.

Groups every internal user has (`base.group_user`, `base.group_user_regular`) never count, so a role is never held by default. Taking a role away on the Access roles tab also removes the groups it gave, unless another kept role gives them.

**Why.** Staff set roles on the user form, as in any Odoo. Before, only the Access roles tab reached Keycloak, so a user given Loan Officer on the form had no role in Keycloak.

**Consequence.** A user holding never-together groups, such as Auditor with any other role, or CEO with Super Admin, is refused on the next save. Clear those first.
