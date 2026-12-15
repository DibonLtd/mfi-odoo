from odoo.tests import tagged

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
        loan.with_user(self.officer).action_mfi_send_for_signature()
        request = loan.mfi_sign_request_id
        self.assertTrue(request)
        self.assertEqual(request.request_item_ids.partner_id, loan.partner_id)
        self.assertEqual(request.reference_doc, loan)
        self.assertTrue(request.template_id.document_ids.sign_item_ids)
