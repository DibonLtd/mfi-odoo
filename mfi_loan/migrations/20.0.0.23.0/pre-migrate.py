"""Loan categories become a list staff can add to: keep each loan type's old category, so the
post-migration links it to its prepopulated category (the column is recomputed from it)."""


def migrate(cr, version):
    cr.execute("ALTER TABLE mfi_product ADD COLUMN IF NOT EXISTS mfi_old_category varchar")
    cr.execute("UPDATE mfi_product SET mfi_old_category = category")
