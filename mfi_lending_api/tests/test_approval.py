"""The approval engine's API for people (kapu-approval.v1), against the contract's own examples."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import yaml

from odoo.tests import tagged

from ..services import ApprovalClient
from ..services.client import TransportResponse
from ..services.config import PREFIX
from ..services.errors import REFUSAL_MESSAGES, LendingRefusal
from .common import LendingCase

CONTRACT = yaml.safe_load((Path(__file__).parent / "fixtures" / "kapu-approval.v1.yaml").read_text())  # a copy of Requirements/
EXAMPLES = {name: example["value"] for name, example in CONTRACT["components"]["examples"].items()}
REQUEST = EXAMPLES["RequestAtCommittee"]["requestId"]
KEY = "6f1c2d3e-4a5b-4c6d-8e7f-9a0b1c2d3e4f"


class FakeEngine:
    """Answers like the approval engine, from its contract's examples."""

    def __init__(self, refuse=None):
        self.refuse = refuse  # an example name: ProblemNotEligible, ProblemStepUp...
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        if self.refuse:
            problem = EXAMPLES[self.refuse]
            return TransportResponse(problem["status"], {"Content-Type": "application/problem+json"},
                                     json.dumps(problem).encode())
        path = url.split("?")[0].split("://", 1)[1].split("/", 1)[1]
        answer = {
            r"v1/requests": "MyTasksPage",
            r"v1/requests/[^/]+": "RequestAtCommittee",
            r"v1/requests/[^/]+/history": "HistoryPage",
            r"v1/requests/[^/]+/steps/\d+/decisions": "RequestApproved",
        }
        for pattern, name in answer.items():
            if re.fullmatch(pattern, path):
                return TransportResponse(200, {"Content-Type": "application/json"}, json.dumps(EXAMPLES[name]).encode())
        return TransportResponse(404, {}, json.dumps({"code": "not_found", "status": 404}).encode())


@tagged("post_install", "-at_install")
class TestApprovalClient(LendingCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_str(PREFIX + "approval_url", "http://approvals.test")

    def engine(self, refuse=None):
        fake = FakeEngine(refuse)
        patcher = patch.object(ApprovalClient, "transport", staticmethod(fake))
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_my_tasks_request_history(self):
        fake = self.engine()
        client = ApprovalClient(self.env)
        tasks = client.list_requests(assignee="me").data
        self.assertTrue(tasks["items"])
        self.assertIn("assignee=me", fake.calls[-1]["url"])
        self.assertTrue(fake.calls[-1]["url"].startswith("http://approvals.test/v1/requests"))
        request = client.get_request(REQUEST).data
        self.assertEqual(request["actions"], ["decide"])
        self.assertTrue(client.get_request_history(REQUEST).data["items"])

    def test_decide(self):
        fake = self.engine()
        decided = ApprovalClient(self.env).decide_step(REQUEST, 1, "APPROVE", "Collateral confirmed",
                                                       idempotency_key=KEY)
        self.assertEqual(decided.data["state"], "APPROVED")
        call = fake.calls[-1]
        self.assertEqual(call["headers"]["Idempotency-Key"], KEY)
        self.assertEqual(json.loads(call["body"]), {"decision": "APPROVE", "comment": "Collateral confirmed"})

    def test_refusals_name_the_reason(self):
        self.engine("ProblemNotEligible")
        with self.assertRaises(LendingRefusal) as caught:
            ApprovalClient(self.env).decide_step(REQUEST, 1, "APPROVE", idempotency_key=KEY)
        self.assertIn("rule 2", caught.exception.message(self.env))  # the engine's reason is shown
        self.engine("ProblemStepUp")
        with self.assertRaises(LendingRefusal) as caught:
            ApprovalClient(self.env).decide_step(REQUEST, 2, "APPROVE", idempotency_key=KEY)
        self.assertEqual(caught.exception.code, "step_up_required")
        self.assertIn("one-time code", caught.exception.message(self.env))

    def test_every_refusal_code_has_a_message(self):
        codes = set(CONTRACT["components"]["schemas"]["RefusalCode"]["enum"])
        self.assertFalse(codes - set(REFUSAL_MESSAGES), "approval engine codes without a message")

    def test_own_audience(self):
        client = ApprovalClient(self.env)
        self.assertEqual(client.cfg.audience, "approval-engine")
        self.assertEqual(client.cfg.base_url, "http://approvals.test")
