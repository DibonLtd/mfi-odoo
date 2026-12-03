# Staff access: what the lending team and the architect are asked for

From the Odoo side, 2 December 2026. The design is DECISIONS D-027 and D-028 in this folder. The module is `auth_keycloak_users`, and Roan Capital's roles are in `roan_access_roles`.

**In one paragraph.** Each service keeps its own permissions in its code. Odoo defines the institution's access roles, which bundle permissions and Odoo groups, and decides who holds each one, with a second person approving every change. Odoo publishes each access role to Keycloak as a composite realm role and maps it to its holders. The lending service reads `resource_access.lending.roles` exactly as it does today.

---

## 1 · For the lending team: create the `lending` permissions from the code

**Today.** The seven client roles (`client.read` … `client.reveal`) were typed into the sandbox realm's admin console on 26 November (`docs/keycloak-client-roles.md`, "Setting it up", step 2). The `Permission` enum and Keycloak can drift apart: a new permission in code that nobody adds in Keycloak, or a role renamed in one place only. Nothing would notice until a call got 403.

**What we ask.** Make the enum the only source, and Keycloak a copy made from it:

1. **A file generated from the enum**, kept in the repository. For example `deploy/keycloak/lending-roles.json`, one entry per `Permission` with its key and a description:

   ```json
   {"clientId": "lending", "roles": [
     {"name": "client.read", "description": "List and read clients, their documents and their verifications"},
     {"name": "client.create", "description": "Convert a lead into a client"}
   ]}
   ```

2. **A unit test that fails when the file and the enum differ.** A new permission without its role, or the other way round, then can't be merged:

   ```java
   @Test
   void keycloakRolesFileListsEveryPermission() throws Exception {
       var file = new ObjectMapper().readTree(Path.of("../deploy/keycloak/lending-roles.json").toFile());
       Set<String> inFile = new HashSet<>();
       file.get("roles").forEach(r -> inFile.add(r.get("name").asText()));
       Set<String> inCode = Arrays.stream(Permission.values()).map(Permission::key).collect(toSet());
       assertEquals(inCode, inFile);
   }
   ```

3. **The deploy applies the file to each realm.** That can be `keycloak-config-cli` in the pipeline, or a startup step with the service's own service account. The service account needs `manage-clients` for its own client only. Applying only adds and updates. Removing a permission is a reviewed change, because the access roles that include it lose it.

**What Odoo does with them.** It only reads them (**Keycloak permissions**, *Load permissions from Keycloak*). An access role includes a permission by its key. A permission the service drops is marked "No longer in Keycloak" and leaves its roles at the next publish. Odoo never creates, renames or deletes a `lending` role.

**Two small alignments:**

- **Realm role names.** `local/mock-oauth2` names its realm roles `credit-officer` and `auditor`. Roan Capital's keys are its own eight: `loan-officer`, `credit-manager`, `head-office`, `ceo`, `finance-cashier`, `collections-officer`, `auditor`, `super-admin`. Lending doesn't read realm roles, so nothing breaks. Using Roan Capital's keys in the mock keeps the examples honest.
- **The audience gap.** `docs/keycloak-client-roles.md`, "Known gaps": Odoo's own sign-in token already carried the lending service's audience (`aud: lending-service` on 26 November; `lending` after D-029). That is still open, and it is the lending side's plan question 19 (c).

---

## 2 · For the architect: sign off D-027 and D-028 (lending plan question 19)

**What is decided, pending your sign-off.**

| # | Question | Proposed answer | Where |
|---|---|---|---|
| a | Where are permissions defined? | In each service's code. Keycloak client roles are copies made from it | D-027 layer 1; §1 above |
| b | Where are the institution's roles defined? | In Odoo, as access roles. Published to Keycloak as composite realm roles marked `managed-by=odoo`. Nobody edits them in Keycloak | D-027 layer 2 |
| c | Who holds which role, and who maps it? | Decided in Odoo, approved by a second person. Odoo acts as the provisioning service of access-keycloak §6 and maps the realm role on the effective date | D-027 layer 3; D-028 point 2 |
| d | Do composite roles count as a role change under the approval engine? (plan question 19 b) | Yes. Changing which permissions an access role includes is a role definition change (HB-12). It is logged in Odoo now, limited to Settings administrators, and becomes an approval-engine request (rule 11) when the engine exists | D-028, consequences |
| e | Which roles? | Roan Capital's eight, agreed by its owner (open answer 7, FS-811), with the "never folded" pairs as conflicts | D-028 point 1 |

**What it costs, and what it relies on:**

- **Keycloak.** The admin client Odoo uses (`dibon-setup` on the sandbox) needs `manage-users` and `manage-realm` in `staff`. `manage-realm` is broad. A narrower path is fine-grained admin permissions (v2), scoped to realm roles marked `managed-by=odoo`. Your call, before production.
- **Access-keycloak §4** asks service accounts to use a signed client assertion. Odoo uses a client secret for now, as D-016 already records for the lending connector.
- **The interim second person** (D-028) is Odoo's, not the approval engine's. When the engine exists, Odoo files `access.role.change` there instead, and the engine's approval applies it. The data and the guard stay.

**Not settled here:**

- Job positions (HB-10 maps positions, not people). This waits for Roan Capital to use Odoo's Employees app.
- The nightly comparison of mappings against approvals (access-keycloak §6). It belongs to the approval engine.

**To sign off:** mark D-027 *Accepted* in `DECISIONS.md` (the table's status column), or answer with what should change.
