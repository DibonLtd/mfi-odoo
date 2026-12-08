"""The Kapu approval engine's API for people: Odoo's My tasks (kapu-approval.v1 0.1.0-draft.1).

The lending service submits requests (a loan application, a product version) with its
own credentials; people read their queues and requests and decide steps, with their own
token exchanged for the engine's audience. So Odoo makes only a person's calls: list,
get, history, decide, and an administrator's reopen. Mandates come with the engine's
slice 4 (501 until then).

Plumbing, sign-in, errors and logging are the lending client's (client.py), with the
engine's own address and audience (Settings, Kapu lending).
"""

import dataclasses

from .client import LendingClient, _id
from .config import PREFIX, LendingConfig

DEFAULT_APPROVAL_AUDIENCE = "approval-engine"


class ApprovalClient(LendingClient):

    def __init__(self, env, session=None, cfg=None):
        if cfg is None:
            params = env["ir.config_parameter"].sudo()
            cfg = dataclasses.replace(
                LendingConfig.load(env),
                base_url=(params.get_str(PREFIX + "approval_url") or "").rstrip("/"),
                audience=params.get_str(PREFIX + "approval_audience") or DEFAULT_APPROVAL_AUDIENCE,
            )
        super().__init__(env, session=session, cfg=cfg)

    def list_requests(self, *, limit=50, cursor=None, state=None, assignee=None, originator=None,
                      subject_type=None, subject_ref=None):
        """``assignee="me"``: open steps this person may decide now (My tasks);
        ``originator="me"``: what they submitted."""
        return self._call("GET", "/v1/requests", "/v1/requests", query={
            "limit": limit, "cursor": cursor, "state": state, "assignee": assignee, "originator": originator,
            "subjectType": subject_type, "subjectRef": subject_ref})

    def get_request(self, request_id):
        return self._call("GET", "/v1/requests/{id}", f"/v1/requests/{_id(request_id)}")

    def get_request_history(self, request_id, *, limit=50, cursor=None):
        return self._call("GET", "/v1/requests/{id}/history", f"/v1/requests/{_id(request_id)}/history",
                          query={"limit": limit, "cursor": cursor})

    def decide_step(self, request_id, seq, decision, comment=None, for_sub=None, *, idempotency_key):
        """APPROVE, DECLINE or RETURN the open step; ``for_sub`` to decide as a stand-in."""
        body = {"decision": decision}
        if comment:
            body["comment"] = comment
        if for_sub:
            body["forSub"] = for_sub
        return self._call("POST", "/v1/requests/{id}/steps/{seq}/decisions",
                          f"/v1/requests/{_id(request_id)}/steps/{int(seq)}/decisions", body=body,
                          idempotency_key=idempotency_key)

    def reopen_step(self, request_id, seq, *, idempotency_key):
        return self._call("POST", "/v1/steps/{id}/{seq}/reopen", f"/v1/steps/{_id(request_id)}/{int(seq)}/reopen",
                          idempotency_key=idempotency_key)
