from odoo import fields, models


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

    mfi_lending_client_id = fields.Char(
        "Lending service client", readonly=True, copy=False, index="btree_not_null",
        help="The lending service's client this ticket is about, as the service sent it.")
    mfi_source_ref = fields.Char(
        "Lending service reference", readonly=True, copy=False,
        help="The lending service's own reference for this ticket.")
    mfi_idempotency_key = fields.Char(readonly=True, copy=False, index="btree_not_null")

    _mfi_idempotency_key_unique = models.Constraint(
        "unique(mfi_idempotency_key)",
        "A ticket was already opened with this Idempotency-Key.",
    )
