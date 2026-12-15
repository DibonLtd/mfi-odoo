import io
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools.pdf import PdfFileWriter

from odoo.addons.mfi_loan.tests.test_lending_desk import LendingSetup, TestLendingInOdooModels


@tagged("post_install", "-at_install")
class TestOdooSign(LendingSetup):
    """The approved agreement can go to Odoo Sign instead of being printed; by hand stays the default."""

    _linked_loan = TestLendingInOdooModels._linked_loan

    def test_manual_by_default_and_odoo_sign_on_request(self):
        self.stub()
        loan = self._linked_loan()
        self.assertEqual(loan.mfi_signing, "manual")
        loan.action_mfi_lending_create()
        loan.partner_id.email = "amani@example.com"
        loan.mfi_signing = "odoo_sign"
        # Tests render reports as HTML (no wkhtmltopdf): a real one-page PDF stands in for the agreement.
        writer = PdfFileWriter()
        writer.addBlankPage(595, 842)
        pdf = io.BytesIO()
        writer.write(pdf)
        Report = type(self.env["ir.actions.report"])
        with patch.object(Report, "_render_qweb_pdf", return_value=(pdf.getvalue(), "pdf")):
            loan.with_user(self.officer).action_mfi_send_for_signature()
        request = loan.mfi_sign_request_id
        self.assertTrue(request)
        items = request.sudo().request_item_ids
        self.assertEqual(len(items), 1, items.read(["partner_id", "role_id", "state"]))
        self.assertEqual(items.partner_id, loan.partner_id, items.read(["partner_id", "role_id", "state"]))
        self.assertEqual(request.sudo().reference_doc, loan)
        self.assertTrue(request.sudo().template_id.document_ids.sign_item_ids)  # the signature box
