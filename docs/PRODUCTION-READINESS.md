# Production readiness: Roan Odoo

Checked on 8 December 2026 against `lending-main` (contract 1.0.0-draft.10), `finance-main` (specs, journeys, delivery plan) and a code review of every module in this repository.

## Fixed in this pass

| Area | Fix |
|---|---|
| CRM → onboarding | A filled-in application link moves the opportunity to onboarding (Qualified). An existing client (same ID, phone or email) is linked, not onboarded again. A loan application waits until the client is Active in the lending service. Opportunity and client both have Opportunities / Onboarding / Applications smart buttons (D-032). |
| Contract draft.10 | Active clients read from Kapu Core: `coreUnavailable` note on the clients list, `coreClientId` on onboarding, and the 503 message names the core (D-033). |
| Personal data | Date of birth, KRA PIN, alternate phone, bank account, contact person's ID and phone, and next of kin's ID are readable only by the onboarding roles (finance also sees the bank account). Before, any internal user could read them, bypassing the audited *View personal details*. |
| Public application form | It no longer changes an existing contact's phone or email (that bypassed the phone change in onboarding, and crashed for clients already in the lending service). 29 February, malformed dates and amounts such as `nan` or `1e308` give a message instead of a server error. Nothing is half-saved when a rule refuses. |
| Keycloak sign-in | A sign-in must answer the nonce and PKCE verifier its own session asked for. A replayed token pair from a fresh session is refused, and there is no fallback to a fixed verifier. A second login tab no longer breaks a sign-in in progress. |
| Approvals | Decisions are refused under the shared service account. The engine's rules (the originator never decides, nobody decides two steps in a row) need each person's own token. |
| Multi-company | Loans are visible only within the user's companies. |
| Nightly jobs | One loan whose penalty can't be posted no longer blocks the others or fails every night. One access request that can no longer apply no longer blocks the others. |

## Must be settled before production (decisions, not code)

1. **Where the loan book lives.** `mfi_loan` books loans, repayments and penalties in Odoo Accounting (D-017 to D-020). finance-main says Odoo holds no balances (staff-workspace §3.1). Either Roan signs off the Odoo book for the pilot (LR-10, D-019), or local booking is switched off when the lending service's payout and repayment slices ship. Running both would mean two books.
2. **Connection mode is `token_exchange`.** `static` is for the stub and sandbox only. The service account can't carry who decided.
3. **Document vault.** With *Document upload hosts* empty, files stay in Odoo, but the lending service still records them as uploaded. Set the vault host before real clients are onboarded.
4. **ID verification setting stays on *Lending service*.** The *Staging test people* table is for staging only. In production it would show fake checks as passed.

## Gaps still to build

| # | Gap | Source | Whose |
|---|---|---|---|
| 1 | Complaints register: 48 h / 7 d / 30 d clocks, warnings, handler never the person complained about, compliance team, 7-year retention, reg 40(6) monthly export | finance-main `journeys/complaint.md`, `business-suite.md` BS-01 | Odoo (Helpdesk SLA policies) |
| 2 | Unplaced-payment ticket type with an SLA for the accountant | `journeys/unplaced-payment.md` | Odoo setup; the sender is another service |
| 3 | Odoo Sign for borrowers and guarantors (one-time code); today a scanned signed copy is recorded | `modules/mfi.md` MF-34, BS-02 | Odoo; filing in the vault waits for the vault |
| 4 | Step-up sign-in on approval steps that move money | staff-workspace §3.3, A3 | Odoo + Keycloak; the engine (slice 3) |
| 5 | Swahili: `mfi_loan` has no `sw.po`; `mfi_lending_api`'s is unreviewed | staff-workspace §3.10, A7 | Odoo + Roan review |
| 6 | Joiners, movers and leavers from Employees (a leaver disabled within minutes; mismatch alerts) | `journeys/staff-access.md`, BS-12 | Odoo |
| 7 | Retention and purge of personal data held locally; independent security review (LA-53) | staff-workspace §7, D-004 | Odoo + a reviewer other than the author |
| 8 | Consent per person, channel and purpose; messages through Dibon messaging | `specs/messaging.md` MS-11 | Odoo model now; routing when messaging exists |
| 9 | Roan's products, fees and permission table still ship in `mfi_loan` (generic-module rule) | DECISIONS, memory rule | Odoo: move to a Roan data module |
| 10 | Screens with no API yet: payouts, repayments, arrears and collections, partners (LA-62 to LA-67) | lending contract | Lending service first |

**Later (phase 2 / R2):** back-office gateway and its events, general ledger summary from the core, CRB lookups, the CBK complaints report beyond the monthly export, metrics and alerts, MCP read access, website *Request a loan*.
