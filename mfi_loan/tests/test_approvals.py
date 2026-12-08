"""My tasks in the approval engine (kapu-approval.v1, D-031), against its contract's examples."""

from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from odoo.addons.mfi_lending_api.services import ApprovalClient
from odoo.addons.mfi_lending_api.services.config import PREFIX
from odoo.addons.mfi_lending_api.tests.test_approval import EXAMPLES, FakeEngine

from .test_lending import LendingSetup
from .test_lending_ui import SCREEN_CHECK

REQUEST = EXAMPLES["RequestAtCommittee"]
APPLICATION = REQUEST["subjectRef"]


class ApprovalSetup(LendingSetup):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_str(PREFIX + "approval_url", "http://approvals.test")
        cls.loan = cls.env["mfi.loan"].create({
            "partner_id": cls.amani.id, "product_id": cls.env.ref("mfi_loan.product_chattels").id,
            "principal": 50000, "term": "one_month", "chattels_location": "Thika",
            "chattel_ids": [(0, 0, {"description": "Sofa set", "quantity": 1, "value": 50000})]})
        cls.loan.sudo().write({"mfi_lending_application_id": APPLICATION,
                               "mfi_approval_request_id": REQUEST["requestId"]})

    def engine(self, refuse=None):
        self.stub()  # the lending service, for the loan's refresh after a decision
        fake = FakeEngine(refuse)
        patcher = patch.object(ApprovalClient, "transport", staticmethod(fake))
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def desk(self, command, user=None, **params):
        return self.env["mfi.lending.desk"].with_user(user or self.cm1).approvals(command, params)


@tagged("post_install", "-at_install")
class TestApprovals(ApprovalSetup):

    def test_my_tasks_link_to_the_odoo_loan(self):
        fake = self.engine()
        result = self.desk("tasks")
        item = result["page"]["items"][0]
        self.assertEqual(item["odoo"], {"model": "mfi.loan", "id": self.loan.id, "name": self.loan.display_name})
        self.assertIn("assignee=me", fake.calls[-1]["url"])
        submitted = self.desk("tasks", queue="submitted")
        self.assertTrue(submitted["ok"])
        self.assertIn("originator=me", fake.calls[-1]["url"])

    def test_request_with_chain_and_history(self):
        self.engine()
        result = self.desk("request", request_id=REQUEST["requestId"])
        self.assertEqual(result["request"]["steps"][0]["role"], "/credit/committee")
        self.assertTrue(result["history"]["items"])
        self.assertEqual(result["request"]["odoo"]["id"], self.loan.id)

    def test_decide_is_logged_and_audited(self):
        self.engine()
        result = self.desk("decide", request_id=REQUEST["requestId"], seq=1, decision="APPROVE", comment="Fine")
        self.assertEqual(result["request"]["state"], "APPROVED")
        log = self.env["mfi.lending.command"].sudo().search([("operation", "=", "decideStep")])
        self.assertTrue(log.idempotency_key)
        audit = self.env["mfi.audit.log"].sudo().search([("action", "=", "approval.decided")])
        self.assertEqual(audit.res_id, self.loan.id)

    def test_decline_and_return_need_a_reason(self):
        self.engine()
        for verdict in ("DECLINE", "RETURN"):
            refused = self.desk("decide", request_id=REQUEST["requestId"], seq=1, decision=verdict, comment="")
            self.assertFalse(refused["ok"])
        self.assertFalse(self.desk("decide", request_id=REQUEST["requestId"], seq=1, decision="MAYBE")["ok"])

    def test_the_engine_refuses_with_its_reason(self):
        self.engine("ProblemNotEligible")
        refused = self.desk("decide", request_id=REQUEST["requestId"], seq=1, decision="APPROVE")
        self.assertEqual(refused["error"]["code"], "not_eligible")
        self.assertIn("rule 2", refused["error"]["message"])
        self.engine("ProblemStepUp")
        refused = self.desk("decide", request_id=REQUEST["requestId"], seq=2, decision="APPROVE")
        self.assertIn("one-time code", refused["error"]["message"])

    def test_who_may_decide(self):
        self.engine()
        self.assertTrue(self.desk("tasks", user=self.auditor)["ok"])  # reads
        refused = self.desk("decide", user=self.auditor, request_id=REQUEST["requestId"], seq=1, decision="APPROVE")
        self.assertFalse(refused["ok"])  # an auditor never decides
        self.assertFalse(self.desk("reopen", user=self.cm1, request_id=REQUEST["requestId"], seq=1)["ok"])

    def test_a_failed_refresh_never_hides_a_recorded_decision(self):
        self.engine()
        with patch.object(type(self.loan), "action_mfi_lending_refresh", side_effect=RuntimeError("boom")):
            result = self.desk("decide", request_id=REQUEST["requestId"], seq=1, decision="APPROVE")
        self.assertTrue(result["ok"])
        self.assertEqual(result["request"]["state"], "APPROVED")

    def test_loan_opens_its_approval(self):
        action = self.loan.action_mfi_approval_open()
        self.assertEqual(action["tag"], "mfi_loan.approval_tasks")
        self.assertEqual(action["params"]["requestId"], REQUEST["requestId"])


MY_TASKS = """
    await wait(() => byText(".list-group-item", "Biashara loan"), "my tasks");
    byText(".list-group-item", "Biashara loan").click();
    await wait(() => byText(".card-header", "Approval chain"), "the chain");
    await wait(() => byText(".list-group-item", "credit / committee"), "the step's role");
    await wait(() => byText(".card-header", "Decisions"), "decisions so far");
    byText("button", "Approve").click();
    await wait(() => byText(".o_notification", "Decision recorded"), "decided");
"""


@tagged("post_install", "-at_install")
class TestApprovalsScreen(ApprovalSetup, HttpCase):

    def test_my_tasks_screen(self):
        fake = self.engine()
        action = self.env["ir.actions.client"].create({"name": "My tasks", "tag": "mfi_loan.approval_tasks"})
        self.browser_js(f"/odoo/action-{action.id}", SCREEN_CHECK % MY_TASKS, login="mfi_cm1", timeout=120)
        self.assertTrue([c for c in fake.calls if c["url"].endswith("/decisions")])
