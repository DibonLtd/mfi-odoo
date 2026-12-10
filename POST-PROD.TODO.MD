# Before production: manual steps

Things people must decide or configure; none of them is code. The code still to build is in [docs/lending-api/TASKLIST.md](docs/lending-api/TASKLIST.md), "Production readiness" (LA-82 to LA-93). Background: [docs/PRODUCTION-READINESS.md](docs/PRODUCTION-READINESS.md).

## Decisions

- [ ] **Where the loan book lives.** `mfi_loan` books loans, repayments and penalties in Odoo Accounting (D-017 to D-020). finance-main says Odoo holds no balances (staff-workspace §3.1). Choose one:
  - Roan signs off the Odoo book for the pilot (LR-10, D-019), or
  - local booking is switched off when the lending service's payout and repayment slices ship.

  Never run both: that makes two books.
- [ ] **Step-up for approvals.** Raise with the approval engine team: an exchanged token never counts as step-up, so steps that move money can't be approved from Odoo until it's agreed how a person proves a fresh sign-in (LA-85).
- [ ] **Roan's open answers.** Where Roan keeps its books (open answer 24), Odoo edition and licence (34), and the role list (7).

## Deploy

- [ ] Commit today's work (branch `20.1`; all uncommitted).
- [ ] Deploy and upgrade the modules. A module is upgraded only when its version changed:

  | Module | Version |
  |---|---|
  | mfi_loan | 20.0.0.20.0 |
  | mfi_lending_api | 20.0.0.7.0 |
  | auth_oidc | 20.0.1.4.0 |
  | auth_keycloak_users | 20.0.2.3.1 |
  | roan_access_roles | 20.0.1.2.0 |
- [ ] Rebuild `~/odoo20/venv` on the server if it is missing packages (reportlab is needed only for `tools/docs_pdf.py`).

## Odoo settings (Settings → Kapu lending)

- [ ] **Connection mode: token exchange.** `static` is for the stub and sandbox only. The service account can't carry who decided, and approval decisions are refused under it.
- [ ] **Audience: `lending`.**
- [ ] **Approval engine:** its address, and audience `approval-engine`.
- [ ] **Document upload hosts:** the vault's host. While empty, files stay in Odoo, but the lending service records them as uploaded.
- [ ] **ID verification: Lending service.** Never *Staging test people table* in production: it shows fake checks as passed.
- [ ] Settings → Users: *Keycloak sign-in only* ticked; *Create users in Keycloak* and *Give Keycloak roles* ticked; *Role changes need approval* as Roan decides.

## Keycloak (staff realm)

- [ ] Give `dibon-setup` the `manage-realm` role (the `kc-admin-api` scope).
- [ ] Clear the realm Frontend URL.
- [ ] Register Odoo's post-logout redirect URIs (`/web/login`).
- [ ] Set up SMTP, for invitations and password resets.
- [ ] Add the attribute `managed-by=odoo` to the auditor realm role.
- [ ] Create the `approval-engine` client. Add its audience mapper on `odoo-dedicated`, and allow Odoo's standard token exchange to it.
- [ ] Check an exchanged token carries `resource_access.lending.roles`. Without them every call gets 403 `not_permitted`.

## Roan

- [ ] Review the Swahili translations (LA-86).
- [ ] Run the UAT sheet ([docs/UAT-test-cases.pdf](docs/UAT-test-cases.pdf), 65 cases). Sections H–J need the lending service and the approval engine to serve products, applications and requests.
- [ ] Independent security review by someone other than the author (LA-53).
