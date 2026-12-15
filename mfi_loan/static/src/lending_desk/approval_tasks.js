import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { Component, onWillStart, proxy, useProps } from "@odoo/owl";

import { formatWhen } from "../lending/lending_utils";
import { money } from "./lending_product";

const REQUEST_STATES = {
    IN_PROGRESS: [_t("In progress"), "info"],
    RETURNED: [_t("Returned"), "warning"],
    APPROVED: [_t("Approved"), "success"],
    DECLINED: [_t("Declined"), "danger"],
    WITHDRAWN: [_t("Withdrawn"), "secondary"],
};
const STEP_STATES = {
    WAITING: [_t("Waiting"), "secondary"],
    OPEN: [_t("Open"), "primary"],
    COMPLETE: [_t("Complete"), "success"],
    DECLINED: [_t("Declined"), "danger"],
    RETURNED: [_t("Returned"), "warning"],
    STALLED: [_t("Stalled"), "danger"],
};
const VERDICTS = { APPROVE: _t("Approve"), DECLINE: _t("Decline"), RETURN: _t("Return") };
const SUBJECTS = { "loan.application": _t("Loan application"), "product.version": _t("Product version") };

/**
 * My tasks in the Kapu approval engine (kapu-approval.v1, D-031): the steps this person
 * may decide now, and what they submitted. Read live; the decision buttons are the
 * request's own `actions` (D-008); the engine applies every rule. Each request opens its
 * Odoo record: a loan application's loan, a product version's product screen.
 */
export class MfiApprovalTasks extends Component {
    static template = "mfi_loan.ApprovalTasks";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.money = money;
        this.formatWhen = formatWhen;
        this.verdicts = VERDICTS;
        this.state = proxy({
            loading: true, busy: false, error: null, notBuilt: false,
            queue: "mine", items: [], request: null, history: [],
            comment: "", forSub: "",
        });
        const requestId = this.props.action.params?.requestId;
        onWillStart(async () => {
            await this.loadQueue();
            if (requestId) {
                await this.open(requestId);
            }
        });
    }

    async call(command, params = {}, success = "") {
        if (this.state.busy) {
            return null;
        }
        this.state.busy = true;
        this.state.error = null;
        try {
            const result = await this.orm.call("mfi.lending.desk", "approvals", [command, params]);
            if (!result.ok) {
                this.state.error = result.error;
                this.state.notBuilt = Boolean(result.notBuilt);
                return null;
            }
            if (success) {
                this.notification.add(success, { type: "success" });
            }
            return result;
        } finally {
            this.state.busy = false;
        }
    }

    async loadQueue(queue = this.state.queue) {
        this.state.queue = queue;
        this.state.loading = true;
        const result = await this.call("tasks", { queue });
        this.state.items = result?.page?.items || [];
        this.state.loading = false;
    }

    async open(requestId) {
        const result = await this.call("request", { request_id: requestId });
        if (result) {
            this.state.request = result.request;
            this.state.history = result.history?.items || [];
            this.state.comment = "";
            this.state.forSub = "";
        }
    }

    can(action) {
        return (this.state.request?.actions || []).includes(action);
    }

    get openStep() {
        const r = this.state.request;
        return r ? (r.steps || []).find((s) => s.seq === r.currentSeq) : null;
    }

    requestState(value) {
        return REQUEST_STATES[value] || [value, "secondary"];
    }

    stepState(value) {
        return STEP_STATES[value] || [value, "secondary"];
    }

    subjectLabel(value) {
        return SUBJECTS[value] || value;
    }

    roleLabel(role) {
        return String(role || "").split("/").filter(Boolean).join(" / ");
    }

    setComment(ev) {
        this.state.comment = ev.target.value;
    }

    setForSub(ev) {
        this.state.forSub = ev.target.value;
    }

    async decide(verdict) {
        const r = this.state.request;
        const result = await this.call("decide", {
            request_id: r.requestId, seq: r.currentSeq, decision: verdict,
            comment: this.state.comment, for_sub: this.state.forSub || false,
        }, _t("Decision recorded."));
        if (result) {
            await this.open(r.requestId);
            await this.loadQueue();
        }
    }

    async reopen() {
        const r = this.state.request;
        if (await this.call("reopen", { request_id: r.requestId, seq: r.currentSeq }, _t("Step reopened with today's members."))) {
            await this.open(r.requestId);
        }
    }

    async openSubject() {
        const link = this.state.request?.odoo;
        if (!link) {
            return;
        }
        if (link.model === "mfi.loan") {
            return this.action.doAction({ type: "ir.actions.act_window", res_model: "mfi.loan", res_id: link.id, views: [[false, "form"]] });
        }
        const product = await this.orm.call("mfi.lending.desk", "product_of_version", [link.versionId]);
        if (product.ok) {
            return this.action.doAction({ type: "ir.actions.client", tag: "mfi_loan.lending_product",
                params: { productId: product.productId, loanTypeId: product.loanTypeId, versionId: link.versionId } });
        }
        this.state.error = product.error;
    }
}

registry.category("actions").add("mfi_loan.approval_tasks", MfiApprovalTasks);
