"""The page a customer opens from an application link (models/crm_lead_apply.py).

Public, outside the back office, with Odoo's frontend layout (no Website app needed).
A link works for one submission and until it expires; after that the page says so,
without saying which opportunity it was for.
"""

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request

from ..models.crm_lead_apply import ID_TYPES, check_application

# The form's sections: (title, [(field, label, required, input type, width, placeholder, autocomplete)]).
# "select" is the ID type (id_types); the consent checkbox is written out in the template.
SECTIONS = [
    ("You", [
        ("mfi_first_name", "First name", True, "text", "col-md-4", "", "given-name"),
        ("mfi_middle_name", "Middle name", False, "text", "col-md-4", "", "additional-name"),
        ("mfi_last_name", "Last name", True, "text", "col-md-4", "", "family-name"),
        ("mfi_id_type", "ID type", True, "select", "col-md-4", "", ""),
        ("mfi_id_number", "ID number", True, "text", "col-md-4", "", ""),
        ("mfi_date_of_birth", "Date of birth", True, "date", "col-md-4", "", "bday"),
        ("phone", "Mobile number", True, "tel", "col-md-4", "0712 345 678", "tel"),
        ("email_from", "Email", False, "email", "col-md-4", "", "email"),
        ("mfi_kra_pin", "KRA PIN", False, "text", "col-md-4", "A123456789B", ""),
    ]),
    ("Where you live", [
        ("mfi_county", "County", False, "text", "col-md-6", "", ""),
        ("city", "Town", False, "text", "col-md-6", "", "address-level2"),
        ("mfi_street", "Street or road", False, "text", "col-md-6", "", "street-address"),
        ("mfi_landmark", "Landmark", False, "text", "col-md-6", "", ""),
    ]),
    ("Your business and the loan", [
        ("mfi_business_type", "Business", False, "text", "col-md-6", "e.g. Mama mboga", ""),
        ("mfi_business_location", "Where the business is", False, "text", "col-md-6", "", ""),
        ("expected_revenue", "Amount you need (KES)", False, "number", "col-md-6", "", ""),
        ("mfi_loan_purpose", "What it is for", False, "text", "col-md-6", "", ""),
    ]),
    ("Next of kin", [
        ("mfi_kin_name", "Full name", False, "text", "col-md-4", "", ""),
        ("mfi_kin_relationship", "Relationship", False, "text", "col-md-4", "", ""),
        ("mfi_kin_phone", "Mobile number", False, "tel", "col-md-4", "", ""),
    ]),
]

FIELDS = ("mfi_first_name", "mfi_middle_name", "mfi_last_name", "mfi_id_type", "mfi_id_number",
          "mfi_date_of_birth", "mfi_kra_pin", "phone", "email_from", "mfi_county", "city", "mfi_street",
          "mfi_landmark", "mfi_business_type", "mfi_business_location", "expected_revenue", "mfi_loan_purpose",
          "mfi_kin_name", "mfi_kin_relationship", "mfi_kin_phone", "mfi_applicant_consent")


class MfiApply(http.Controller):

    @http.route("/mfi/apply/<string:token>", type="http", auth="public", methods=["GET", "POST"],
                sitemap=False, csrf=True)
    def apply(self, token, **post):
        lead = request.env["crm.lead"]._mfi_apply_lead(token)
        if not lead:
            return request.render("mfi_loan.apply_unavailable", {"company": request.env.company})
        values, problems = self._prefill(lead), {}
        if request.httprequest.method == "POST":
            values = {key: post.get(key, "") for key in FIELDS}
            values["mfi_applicant_consent"] = bool(post.get("mfi_applicant_consent"))
            problems = check_application(request.env, values)
            if not problems:
                try:
                    with request.env.cr.savepoint():  # nothing half-saved if a rule refuses
                        lead._mfi_apply_submit(values)
                except (ValidationError, UserError) as error:  # a race or a rule the page doesn't know
                    problems = {"": error.args[0]}
                else:
                    return request.render("mfi_loan.apply_thanks", {"company": lead.company_id or request.env.company,
                                                                    "name": values["mfi_first_name"]})
        return request.render("mfi_loan.apply_form", {
            "token": token, "values": values, "problems": problems, "id_types": ID_TYPES, "sections": SECTIONS,
            "company": lead.company_id or request.env.company,
        })

    @staticmethod
    def _prefill(lead):
        """What staff already know: the name, phone and email they typed when sending."""
        first = lead.mfi_first_name
        middle, last = lead.mfi_middle_name, lead.mfi_last_name
        if not first and lead.contact_name:
            parts = lead.contact_name.split()
            first, last = parts[0], (parts[-1] if len(parts) > 1 else "")
            middle = " ".join(parts[1:-1])
        return {"mfi_first_name": first or "", "mfi_middle_name": middle or "", "mfi_last_name": last or "",
                "phone": lead.phone or "", "email_from": lead.email_from or "", "city": lead.city or "",
                "mfi_id_type": "national_id",
                "expected_revenue": int(lead.expected_revenue) if lead.expected_revenue else ""}
