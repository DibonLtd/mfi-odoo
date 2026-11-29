{
    "name": "Microfinance Helpdesk API",
    "version": "20.0.0.1.0",
    "summary": "Lets the Kapu lending service open Helpdesk tickets in Odoo",
    "description": """
An API for the Kapu lending service (the MFI backend) to open a Helpdesk ticket
in Odoo: POST /api/mfi/v1/tickets, signed with an Odoo API key of an
integration user. A ticket names the lending service's client; when Odoo has
that client, the ticket is linked to it. Repeating a request with the same
Idempotency-Key returns the ticket already opened. See
docs/lending-api/HELPDESK-API.md in the repository.
""",
    "category": "Services/Helpdesk",
    "author": "Dibon",
    "license": "LGPL-3",
    "depends": ["helpdesk", "mfi_loan"],
    "data": [
        "security/mfi_helpdesk_security.xml",
        "views/helpdesk_ticket_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
}
