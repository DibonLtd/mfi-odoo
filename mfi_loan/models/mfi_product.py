from odoo import api, fields, models
from odoo.exceptions import ValidationError

CATEGORIES = [
    ("chattels", "Chattels mortgage"),
    ("logbook", "Logbook (vehicle)"),
    ("title_deed", "Title deed (land)"),
]
# What secures a loan category: drives the collateral details and documents a loan asks for.
SECURITIES = CATEGORIES + [("none", "No collateral details")]


class MfiLoanCategory(models.Model):
    _name = "mfi.loan.category"
    _description = "Loan category"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    security = fields.Selection(
        SECURITIES, required=True, default="none",
        help="What secures loans of this category: chattels, a vehicle's logbook or a land title deed "
        "ask for their details and documents on the loan; the others ask none.")

    _name_unique = models.Constraint("unique(name)", "A loan category with this name already exists.")


class MfiProduct(models.Model):
    _name = "mfi.product"
    _description = "Loan product"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    category_id = fields.Many2one("mfi.loan.category", "Loan category", required=True, ondelete="restrict",
                                  default=lambda self: self.env.ref("mfi_loan.loan_category_chattels",
                                                                    raise_if_not_found=False))
    category = fields.Selection(related="category_id.security", store=True, string="Security")
    daily_rate = fields.Float(
        digits=(6, 4), required=True, default=0.01,
        help="Interest per day as a fraction of the principal: 0.01 is 1% a day. "
        "New applications only; existing loans keep the terms they were issued on.",
    )
    penalty_rate = fields.Float(
        "Default interest", digits=(6, 4), required=True, default=0.01,
        help="Per day, on each daily instalment past its due date and unpaid.",
    )
    min_interest_days = fields.Integer(
        "Minimum interest days on prepayment", required=True, default=14,
    )
    min_amount = fields.Float("Minimum amount", required=True, default=3000)
    max_amount = fields.Float("Maximum amount", required=True, default=100000)
    # Accounting: every loan of this type posts with these products, so Accounting
    # reports group by loan type (DECISIONS D-017). Made automatically when empty.
    product_id = fields.Many2one("product.product", "Principal product", copy=False,
                                 help="Principal lines of this loan type, on the loan principal account.")
    interest_product_id = fields.Many2one("product.product", "Interest product", copy=False,
                                          help="Interest lines of this loan type, on the interest income account.")

    def _mfi_products(self):
        """The loan type's products, made from the company's accounts where missing."""
        self.ensure_one()
        accounting = self.env.company._mfi_accounting()
        Product = self.env["product.product"]
        values = {}
        if not self.product_id:
            values["product_id"] = Product._mfi_service(
                self.env._("Loan principal: %s", self.name), accounting.principal).id
        if not self.interest_product_id:
            values["interest_product_id"] = Product._mfi_service(
                self.env._("Loan interest: %s", self.name), accounting.interest).id
        if values:
            self.sudo().write(values)
        return self.product_id, self.interest_product_id

    @api.constrains("min_amount", "max_amount", "daily_rate", "penalty_rate")
    def _check_limits(self):
        for product in self:
            if product.min_amount <= 0 or product.max_amount < product.min_amount:
                raise ValidationError(self.env._("The amount range of %s is not valid.", product.name))
            if product.daily_rate < 0 or product.penalty_rate < 0:
                raise ValidationError(self.env._("Rates cannot be negative."))
