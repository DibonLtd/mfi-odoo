"""The identity check from the staging test people table (docs/staging-test-people.md),
in place of the lending service's register check.

Switched on with the ``mfi_lending_api.identity_source`` setting ("table"). Like the
staging fake, only the ID number's last digit picks the register's answer, and the
names and date of birth must then match that record exactly. The answer has the
API's ``Verifications`` shape, so the onboarding screen shows it unchanged.

Keep the records below in step with docs/staging-test-people.md.
"""

import re
from datetime import date

from odoo import fields

# Last digit -> what the register holds. None: not found.
PEOPLE = {
    "0": ("Amani", "Wanjiru", "Otieno", date(1990, 1, 15)),
    "1": ("Grace", "Akinyi", "Mutua", date(1985, 6, 30)),
    "2": ("Joseph", "Kiprotich", "Chebet", date(1978, 11, 2)),
    "3": ("Fatuma", "Halima", "Said", date(1995, 3, 21)),
    "4": ("Zawadi", "Njeri", "Kamau", date(1990, 1, 15)),   # name mismatch for Amani
    "5": ("Amani", "Wanjiru", "Otieno", date(1991, 1, 15)),  # date-of-birth mismatch for Amani
    "6": None,                                                 # not found
    "7": ("Baraka", "Mwangi", "Ndungu", date(1950, 7, 7)),   # deceased
}
DECEASED = "7"
SLOW = "8"   # the register is slow: the check is still running
DOWN = "9"   # the register is down: identity retries

ID_NUMBER_RE = {
    "national_id": re.compile(r"^[0-9]{7,9}$"),
    "alien_id": re.compile(r"^[0-9]{7,9}$"),
    "passport": re.compile(r"^[A-Z]{1,2}[0-9]{6,8}$"),
}



def check(partner):
    """(outcome, field, reason) of the register check for this client.

    outcome is one of the API's: PASSED, CORRECTION_NEEDED, RUNNING, REGISTER_UNAVAILABLE.
    field and reason are set with CORRECTION_NEEDED only; reason is the field, or
    "deceased"."""
    id_type = partner.mfi_id_type
    number = (partner.mfi_id_number or "").strip().upper()
    pattern = ID_NUMBER_RE.get(id_type)
    if not pattern or not pattern.match(number):
        return "CORRECTION_NEEDED", "idNumber", "idNumber"
    if id_type == "alien_id" and number.startswith("9"):
        return "CORRECTION_NEEDED", "idNumber", "idNumber"  # comes back unknown
    digit = number[-1]
    if digit == SLOW:
        return "RUNNING", None, None
    if digit == DOWN:
        return "REGISTER_UNAVAILABLE", None, None
    if digit == DECEASED:
        return "CORRECTION_NEEDED", "idNumber", "deceased"
    record = PEOPLE.get(digit)
    if record is None:
        return "CORRECTION_NEEDED", "idNumber", "idNumber"
    first, middle, last, born = record
    entered_middle = (partner.mfi_middle_name or "").strip()
    if (partner.mfi_first_name or "").strip() != first:
        return "CORRECTION_NEEDED", "firstName", "firstName"
    if entered_middle and entered_middle != middle:
        return "CORRECTION_NEEDED", "middleName", "middleName"
    if (partner.mfi_last_name or "").strip() != last:
        return "CORRECTION_NEEDED", "lastName", "lastName"
    if partner.mfi_date_of_birth != born:
        return "CORRECTION_NEEDED", "dateOfBirth", "dateOfBirth"
    return "PASSED", None, None


def verifications(partner, client_id, state, outcome=None):
    """The ``Verifications`` the API would answer, from the table, or from the given
    (outcome, field) of another local check (the verified identities list)."""
    outcome, field = outcome or check(partner)[:2]
    now = fields.Datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "clientId": client_id,
        "state": state,
        "checks": [{"check": "REGISTER", "outcome": outcome, "field": field, "at": now}],
        "nextStep": {"CORRECTION_NEEDED": "CORRECT_FIELD", "PASSED": "NONE"}.get(outcome, "WAIT"),
        "fetchedAt": now,
        "source": "table",
    }
