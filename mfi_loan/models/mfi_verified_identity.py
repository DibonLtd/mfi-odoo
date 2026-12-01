"""Verified identities: people whose ID details are already known, keyed in by hand.

Entering a listed ID number on a client fills in the names and date of birth.
During onboarding the client is checked against the list, and Odoo refuses a submit
the register would fail, so no paid lookup is spent on it. The lending service
still runs its own checks on submit: the API has no way to skip them.

Only head office and administrators see the list. Officers never browse it; the
client form looks one number up (sudo).
"""

import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

ID_TYPES = [("national_id", "National ID"), ("alien_id", "Alien ID"), ("passport", "Passport")]


def normal_number(number):
    return re.sub(r"\s+", "", number or "").upper()


class MfiVerifiedIdentity(models.Model):
    _name = "mfi.verified.identity"
    _description = "Verified identity"
    _order = "last_name, first_name, id"
    _rec_name = "id_number"

    id_type = fields.Selection(ID_TYPES, "ID type", required=True, default="national_id")
    id_number = fields.Char("ID number", required=True, index=True)
    first_name = fields.Char("First name", required=True)
    middle_name = fields.Char("Middle name")
    last_name = fields.Char("Last name", required=True)
    date_of_birth = fields.Date("Date of birth", required=True)
    note = fields.Char("Note", help="Where the details were verified, for example the register check of a past client.")
    active = fields.Boolean(default=True)

    _id_unique = models.Constraint("unique(id_type, id_number)", "This ID is already on the list.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._normalise(vals)
        return super().create(vals_list)

    def write(self, vals):
        return super().write(self._normalise(dict(vals)))

    @staticmethod
    def _normalise(vals):
        if "id_number" in vals:
            vals["id_number"] = normal_number(vals["id_number"])
        for key in ("first_name", "middle_name", "last_name"):
            if isinstance(vals.get(key), str):
                vals[key] = vals[key].strip()
        return vals

    @api.constrains("date_of_birth")
    def _check_date_of_birth(self):
        today = fields.Date.context_today(self)
        if any(record.date_of_birth >= today for record in self):
            raise ValidationError(self.env._("The date of birth must be in the past."))

    @api.model
    def _find(self, id_type, number):
        """The active entry for this ID, or an empty recordset. Reads as superuser."""
        number = normal_number(number)
        if not (id_type and number):
            return self.browse()
        return self.sudo().search([("id_type", "=", id_type), ("id_number", "=", number)], limit=1)

    def _check(self, partner):
        """(outcome, field) of this entry against the client's details: PASSED, or
        CORRECTION_NEEDED with the first field that differs."""
        self.ensure_one()
        entered_middle = (partner.mfi_middle_name or "").strip()
        if (partner.mfi_first_name or "").strip() != self.first_name:
            return "CORRECTION_NEEDED", "firstName"
        if entered_middle and entered_middle != (self.middle_name or ""):
            return "CORRECTION_NEEDED", "middleName"
        if (partner.mfi_last_name or "").strip() != self.last_name:
            return "CORRECTION_NEEDED", "lastName"
        if partner.mfi_date_of_birth != self.date_of_birth:
            return "CORRECTION_NEEDED", "dateOfBirth"
        return "PASSED", None
