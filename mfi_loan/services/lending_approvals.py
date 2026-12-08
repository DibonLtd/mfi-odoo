"""My tasks: deciding steps in the Kapu approval engine (kapu-approval.v1, D-031).

The lending service submits a request for each act that needs approval (a loan
application, a product version); people decide its steps here, with their own token
exchanged for the engine's audience. The engine applies the rules (the originator never
decides, nobody decides two steps in a row, committee quorums, stand-ins, step-up for
steps that move money); Odoo shows the actions a request offers this person (D-008)
and links each request to its Odoo record: a loan application's loan, a product
version's loan type.
"""

import logging

from odoo.addons.mfi_lending_api.services import ApprovalClient

from ..models import rules
from .lending_desk import LendingDesk

_logger = logging.getLogger(__name__)

VERDICTS = ("APPROVE", "DECLINE", "RETURN")


class Approvals(LendingDesk):

    @property
    def client(self):
        if self._client is None:
            self._client = ApprovalClient.for_request(self.env)
        return self._client

    @staticmethod
    def probe(client):
        client.list_requests(limit=1, assignee="me")

    def tasks(self, queue="mine", cursor=None):
        """``mine``: steps I may decide now; ``submitted``: requests I submitted."""
        def run():
            query = {"assignee": "me"} if queue == "mine" else {"originator": "me"}
            page = self.client.list_requests(cursor=cursor, **query).data
            for item in page.get("items") or []:
                item["odoo"] = self._link(item)
            return {"page": page}
        return self._do("approvals.read", run)

    def request(self, request_id):
        def run():
            request = self.client.get_request(request_id).data
            request["odoo"] = self._link(request)
            history = self.client.get_request_history(request_id).data
            return {"request": request, "history": history}
        return self._do("approvals.read", run)

    def decide(self, request_id, seq, decision, comment=None, for_sub=None):
        def run():
            if refused := self._one_actor():
                return {"local": refused}
            if decision not in VERDICTS:
                return {"local": self.env._("Approve, decline or return.")}
            if decision in ("DECLINE", "RETURN") and not (comment or "").strip():
                return {"local": self.env._("Say why: the originator reads it.")}
            body = {"decision": decision, "comment": (comment or "").strip() or None, "forSub": for_sub or None}
            response = self._run("decideStep", dict(body, request=request_id, step=seq),
                                 lambda key: self.client.decide_step(request_id, seq, decision, body["comment"],
                                                                     for_sub, idempotency_key=key),
                                 lending_ref=request_id)
            rules.audit(self.env, "approval.decided", self._records(response.data),
                        {"request": request_id, "step": seq, "decision": decision})
            request = response.data
            request["odoo"] = self._link(request)
            self._refresh_subject(request)
            return {"request": request}
        return self._local(self._do("approvals.decide", run))

    def _one_actor(self):
        """With the service account every decision reaches the engine as the same actor, so its
        rules (the originator never decides, nobody decides two steps in a row) can't hold:
        decisions are made only as the person (token exchange), or against the stub."""
        if self.client.cfg.auth_mode == "service_account":
            return self.env._("Approval decisions need each person's own sign-in: set the lending connection "
                              "to token exchange (Settings → Kapu lending).")
        return None

    def reopen(self, request_id, seq):
        def run():
            if refused := self._one_actor():
                return {"local": refused}
            response = self._run("reopenStep", {"request": request_id, "step": seq},
                                 lambda key: self.client.reopen_step(request_id, seq, idempotency_key=key),
                                 lending_ref=request_id)
            return {"request": response.data}
        return self._do("approvals.reopen", run)

    # Odoo's own records ---------------------------------------------------

    def _records(self, request):
        """The Odoo record a request is about, if Odoo has it."""
        ref = (request or {}).get("subjectRef")
        if request and request.get("subjectType") == "loan.application" and ref:
            return self.env["mfi.loan"].sudo().search([("mfi_lending_application_id", "=", ref)], limit=1)
        return None

    def _link(self, request):
        """Where to open the request's subject in Odoo: {model, id, name} or None."""
        loan = self._records(request)
        if loan:
            return {"model": "mfi.loan", "id": loan.id, "name": loan.display_name}
        if request.get("subjectType") == "product.version":
            return {"model": "product.version", "versionId": request.get("subjectRef"), "name": request.get("summary")}
        return None

    def _refresh_subject(self, request):
        """After a decision, the loan's copy of its lending state follows (an approval may close it)."""
        loan = self._records(request)
        if loan and request.get("state") in ("APPROVED", "DECLINED"):
            try:
                with self.env.cr.savepoint():
                    loan.with_user(self.env.user).action_mfi_lending_refresh()
            except Exception:  # noqa: BLE001
                # The decision is recorded in the engine whatever happens here: never report it as
                # failed. The loan's copy refreshes on its next read; the cause goes to the log.
                _logger.warning("approval %s decided; refreshing loan %s failed", request.get("requestId"), loan.id,
                                exc_info=True)

    @staticmethod
    def _local(result):
        if result.get("local"):
            return {"ok": False, "error": {"kind": "local", "code": "local", "message": result["local"],
                                           "field": None, "traceId": None, "status": None}}
        return result
