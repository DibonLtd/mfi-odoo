"""A client's finances moved to the loan application (D-024). Odoo keeps the
dropped columns on res_partner: copy them once onto each client's latest
application that has none, so nothing recorded is lost."""

COLUMNS = {  # res_partner column: mfi_loan column
    "mfi_daily_income": "daily_income",
    "mfi_stock_value": "stock_value",
    "mfi_stock_turnover": "stock_turnover",
    "mfi_mpesa_cashflow_6m": "mpesa_cashflow_6m",
    "mfi_bank_cashflow_6m": "bank_cashflow_6m",
    "mfi_current_loans_count": "current_loans_count",
    "mfi_current_loans_value": "current_loans_value",
}


def migrate(cr, version):
    cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'res_partner'")
    present = {row[0] for row in cr.fetchall()}
    pairs = {old: new for old, new in COLUMNS.items() if old in present}
    if not pairs:
        return
    sets = ", ".join(f"{new} = COALESCE(NULLIF(l.{new}, 0), p.{old})" for old, new in pairs.items())
    cr.execute(f"""
        UPDATE mfi_loan l SET {sets}
          FROM res_partner p
         WHERE p.id = l.partner_id
           AND l.id = (SELECT max(id) FROM mfi_loan WHERE partner_id = p.id)
    """)
