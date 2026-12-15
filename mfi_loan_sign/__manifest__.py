{
    "name": "Microfinance: Odoo Sign for loan agreements",
    "version": "20.0.1.0.0",
    "summary": "Optionally send the approved loan agreement for e-signature with Odoo Sign",
    "description": """
After approval the loan agreement is printed from the lending service's offer, signed by hand and
recorded with Record signed copy (the default). With this module a loan can instead be set to
"Odoo Sign": the agreement is emailed to the borrower to sign online, and once signed, Record signed
copy opens with the signed PDF attached for the officer to confirm.
""",
    "category": "Accounting/Microfinance",
    "author": "Dibon",
    "license": "LGPL-3",
    "depends": ["mfi_loan", "sign"],
    "data": ["views/mfi_loan_views.xml"],
    "auto_install": True,
    "installable": True,
}
