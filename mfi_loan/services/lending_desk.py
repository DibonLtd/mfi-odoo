"""What the products and applications screens share (contract draft.9).

As for onboarding (services/lending.py): every read is live and never stored (D-007);
every command that changes something goes through the command log with its own
Idempotency-Key (D-006); an edit or submit reads the record first for its ETag
(If-Match, D-007); a screen shows only the actions a read offers (D-008). Each
public method returns ``{"ok": True, ...}`` or ``{"ok": False, "error": {...}}``,
never raises, so the screen can name what went wrong.

The lending service builds these parts slice by slice: a call answering 404 on a
route it doesn't serve yet says so ("not available in the lending service yet"),
as onboarding's steps did (D-022).
"""

import logging

from odoo.addons.mfi_lending_api.services import LendingClient, LendingError, LendingRefusal

from ..models import rules
from .lending import STEP_NOT_BUILT, failure, local_failure

_logger = logging.getLogger(__name__)

UPLOAD_CONTENT_TYPES = ("image/jpeg", "image/png", "application/pdf")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def money(amount, currency="KES"):
    """The contract's money: a string with two decimals, never a float."""
    return {"amount": f"{float(amount or 0):.2f}", "currency": currency}


class LendingDesk:
    """One screen's calls to the lending service, as the signed-in person."""

    #: a cheap list call on this part of the service, to tell "not built yet" from "no such record"
    probe = None

    def __init__(self, env):
        self.env = env
        self.Command = env["mfi.lending.command"]
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = LendingClient.for_request(self.env)
        return self._client

    def _run(self, operation, body, call, lending_ref=None):
        """A command, logged with its Idempotency-Key (a retry sends the same key)."""
        return self.Command._run(operation, self.env["res.partner"], body, call, lending_ref=lending_ref)

    def _not_built(self):
        """True when this part of the service answers 404 on its own list: not built yet."""
        try:
            self.probe(self.client)
        except LendingRefusal as error:
            return error.status == 404
        except LendingError:
            return False
        return False

    def _do(self, permission, fn):
        if not rules.allowed(self.env, permission):
            return local_failure(self.env._("You do not have permission to do this."))
        try:
            return dict(fn() or {}, ok=True)
        except LendingRefusal as error:
            if error.status == 404 and error.code == "not_found" and self.probe and self._not_built():
                return dict(local_failure(self.env._(STEP_NOT_BUILT)), notBuilt=True)
            return failure(self.env, error)
        except LendingError as error:
            return failure(self.env, error)
        except ValueError as error:  # a malformed id from the screen
            return local_failure(str(error))

    def _check_file(self, content, content_type):
        if content_type not in UPLOAD_CONTENT_TYPES:
            return self.env._("Only JPEG, PNG or PDF files are accepted.")
        if len(content) > MAX_UPLOAD_BYTES:
            return self.env._("The file is larger than 10 MB.")
        return None

    def _send_file(self, requested, content, content_type):
        """PUT the file to the upload address the service gave (no vault host configured:
        kept in Odoo instead, see mfi_lending_api's put_upload)."""
        self.client.put_upload(requested.data["uploadUrl"], content, content_type)
        return requested.data["documentId"]
