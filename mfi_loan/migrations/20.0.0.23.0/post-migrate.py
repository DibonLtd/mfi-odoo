"""Link each loan type to the prepopulated category of its old kind (chattels, logbook, title deed)."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for old in ("chattels", "logbook", "title_deed"):
        category = env.ref(f"mfi_loan.loan_category_{old}")
        cr.execute("UPDATE mfi_product SET category_id = %s, category = %s WHERE mfi_old_category = %s",
                   [category.id, category.security, old])
    chattels = env.ref("mfi_loan.loan_category_chattels")
    cr.execute("UPDATE mfi_product SET category_id = %s, category = 'chattels' WHERE category_id IS NULL",
               [chattels.id])
    cr.execute("ALTER TABLE mfi_product DROP COLUMN mfi_old_category")
    cr.execute("ALTER TABLE mfi_product ALTER COLUMN category_id SET NOT NULL")
    env.invalidate_all()
