{
    "name": "Microfinance: Roan Capital's access roles",
    "version": "20.0.1.0.0",
    "summary": "Roan Capital's eight roles as access roles: Odoo groups, lending permissions, conflicts, approver",
    "description": """
Roan Capital's role list (finance-main customers/roan-capital.md §7, open answer 7,
agreed by the owner, FS-811): its eight positions, each as an access role
(auth_keycloak_users, DECISIONS D-027) giving the matching Microfinance group and
the lending service's permissions, with the pairs never held together, and the CEO
as the approver of access changes. Loaded once; change them in Odoo afterwards.
""",
    "category": "Hidden",
    "author": "Dibon",
    "license": "LGPL-3",
    "depends": ["mfi_loan", "auth_keycloak_users"],
    "data": ["data/access_roles.xml"],
    "auto_install": True,
    "installable": True,
}
