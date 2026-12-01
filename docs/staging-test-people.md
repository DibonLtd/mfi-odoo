# Testing identity checks in staging

Staging never calls the real Prembly; it calls a fake. Everyone below is **made up**, so this sheet is
safe to share.

## How the fake works

- It reads only the **ID number**. The number's **last digit** picks the answer.
- The names and date of birth on the client must then match that digit's record **exactly**.
- If any field differs, the identity case is **blocked for good**. To try again, correct the client and
  start a new case.

Odoo can run this same check itself, without asking the lending service: **Settings → Kapu lending →
ID verification → Staging test people table**. The onboarding screen then shows the result as soon as the
client is created, and Odoo refuses to submit a client the check would block. Set it back to **Lending
service** to use the service's own check. The table is in `mfi_loan/services/identity_table.py`. Keep it the
same as this sheet.

## For a successful check

Use one of these people:

| ID ends in | First name | Middle name | Last name | Date of birth |
|---|---|---|---|---|
| 0 | Amani | Wanjiru | Otieno | 15 Jan 1990 |
| 1 | Grace | Akinyi | Mutua | 30 Jun 1985 |
| 2 | Joseph | Kiprotich | Chebet | 2 Nov 1978 |
| 3 | Fatuma | Halima | Said | 21 Mar 1995 |

The middle name can be left out. If you enter one, it must be the one in the table.

### Ready-to-use ID numbers

| Person | National ID (7 to 9 digits) | Alien ID | Passport (1 or 2 letters, then 6 to 8 digits) |
|---|---|---|---|
| Amani | `12345670` | `12345670` | `AK1234560` |
| Grace | `22345671` | `22345671` | `AK2234561` |
| Joseph | `32345672` | `32345672` | `AK3234562` |
| Fatuma | `42345673` | `42345673` | `AK4234563` |

You can make up your own numbers: any valid number ending in the right digit works. **Alien IDs:** don't
start the number with 9. Those come back as "unknown".

## For the other outcomes

Enter Amani's details (Amani Wanjiru Otieno, 15 Jan 1990) with an ID number ending in:

| Last digit | What happens |
|---|---|
| 4 | **Name mismatch.** The register holds Zawadi Njeri Kamau. The case is blocked |
| 5 | **Date-of-birth mismatch.** The register says 15 Jan 1991. The case is blocked |
| 6 | **Not found** |
| 7 | **Deceased.** The register holds Baraka Mwangi Ndungu, 7 Jul 1950 |
| 8 | **The register is slow** (15 seconds). Identity retries; the case finishes later |
| 9 | **The register is down.** Identity retries |

## Common slips

- The date of birth typed month/day instead of day/month, or the wrong year.
- The middle name typed in the first-name field.
- An ID number ending in the wrong digit for the person entered.

## Note

Passport results in staging are a best guess: Prembly has not yet been seen answering a passport query
live. Prefer national ID numbers when testing.
