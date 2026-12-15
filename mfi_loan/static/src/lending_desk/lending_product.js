import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { Component, onWillStart, proxy, useProps } from "@odoo/owl";

import { formatWhen, readAsBase64 } from "../lending/lending_utils";

export const VERSION_STATES = {
    DRAFT: [_t("Draft"), "secondary"],
    SUBMITTED: [_t("In approval"), "info"],
    APPROVED: [_t("Approved"), "primary"],
    DECLINED: [_t("Declined"), "danger"],
    SCHEDULED: [_t("Scheduled"), "warning"],
    ACTIVE: [_t("Active"), "success"],
    SUPERSEDED: [_t("Superseded"), "dark"],
    FAILED: [_t("Failed"), "danger"],
};
const FREQUENCIES = ["DAILY", "WEEKLY", "MONTHLY", "AT_MATURITY"];
const PERIODS = ["DAY", "WEEK", "MONTH", "YEAR", "TERM"];

export function money(value) {
    if (!value || value.amount === undefined) {
        return "";
    }
    const amount = Number(value.amount);
    return `${value.currency || "KES"} ${Number.isFinite(amount) ? amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : value.amount}`;
}

export function rate(value) {
    return value && value.percent ? `${value.percent}% / ${String(value.per || "").toLowerCase()}` : "";
}

// Terms validate always asks for (contract ProductTerms "Required", and FS-1233 periods).
const REQUIRED = [
    "amountLimits.min.amount", "amountLimits.max.amount", "term.allowed", "interestRate.percent", "interestRate.per",
    "defaultPeriod.daysPastDue", "holidayRule", "roundingDecimals",
];

function get(object, path) {
    return path.split(".").reduce((node, key) => (node == null ? undefined : node[key]), object);
}

function set(object, path, value) {
    const keys = path.split(".");
    let node = object;
    for (const key of keys.slice(0, -1)) {
        if (node[key] == null || typeof node[key] !== "object") {
            node[key] = {};
        }
        node = node[key];
    }
    node[keys[keys.length - 1]] = value;
}

/**
 * A product's versions in the lending service (contract draft.9, D-030): draft the
 * terms, validate, preview (the loan calculator and the KID), submit for approval,
 * record CBK's letter or schedule. Read live; only the actions a version offers are
 * shown (D-008). Opened from a loan type linked to the product.
 */
export class MfiLendingProduct extends Component {
    static template = "mfi_loan.LendingProduct";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.action = useService("action");
        const params = this.props.action.params || {};
        this.productId = params.productId;
        this.loanTypeId = params.loanTypeId;
        this.states = VERSION_STATES;
        this.frequencies = FREQUENCIES;
        this.periods = PERIODS;
        this.money = money;
        this.rate = rate;
        this.formatWhen = formatWhen;
        this.state = proxy({
            loading: true, busy: false, error: null, notBuilt: false,
            product: null, version: null, terms: {}, termsJson: "", tab: "terms", dirty: false,
            findings: null, preview: null, kid: null,
            cbk: { reference: "", dated: "", effectiveFrom: "", documentId: "" }, scheduleFrom: "",
        });
        onWillStart(() => this.load(params.versionId));
    }

    // Server ------------------------------------------------------------

    async call(command, params = {}, success = "") {
        if (this.state.busy) {
            return null;
        }
        this.state.busy = true;
        this.state.error = null;
        try {
            const result = await this.orm.call("mfi.lending.desk", "products", [command, params]);
            if (!result.ok) {
                this.state.error = result.error;
                this.state.notBuilt = Boolean(result.notBuilt);
                if (result.error?.findings?.length) {
                    this.state.findings = result.error.findings;
                }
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

    async load(versionId) {
        this.state.loading = true;
        const result = await this.call("product", { product_id: this.productId });
        if (result) {
            this.state.product = result.product;
            const versions = result.product.versions || [];
            const pick = versionId || versions.find((v) => ["DRAFT", "SUBMITTED", "APPROVED", "SCHEDULED"].includes(v.state))?.id
                || result.product.currentVersion?.id || versions[0]?.id;
            if (pick) {
                await this.openVersion(pick);
            }
        }
        this.state.loading = false;
    }

    async openVersion(versionId) {
        const result = await this.call("version", { version_id: versionId });
        if (result) {
            this.state.version = result.version;
            this.state.terms = JSON.parse(JSON.stringify(result.version.terms || {}));
            this.state.termsJson = JSON.stringify(this.state.terms, null, 2);
            this.state.dirty = false;
            if (result.version.actions?.includes("update")) {
                this.fillDefaults();
            }
            this.state.findings = null;
            this.state.preview = null;
            this.state.kid = null;
        }
    }

    can(action) {
        return (this.state.version?.actions || []).includes(action);
    }

    get versions() {
        return this.state.product?.versions || [];
    }

    stateLabel(value) {
        return (VERSION_STATES[value] || [value, "secondary"])[0];
    }

    stateTone(value) {
        return (VERSION_STATES[value] || [value, "secondary"])[1];
    }

    // Terms: the commercial core as fields, everything as JSON ------------

    value(path) {
        const v = get(this.state.terms, path);
        return v == null ? "" : v;
    }

    edit(path, ev, kind = "text") {
        let value = ev.target.value;
        if (kind === "int") {
            value = value === "" ? null : parseInt(value, 10);
        } else if (kind === "money") {
            value = value === "" ? null : { amount: Number(value).toFixed(2), currency: "KES" };
        }
        set(this.state.terms, path, value);
        this.touched();
    }

    get termsText() {
        return (get(this.state.terms, "term.allowed") || []).map((t) => `${t.length} ${t.unit}`).join(", ");
    }

    editTerms(ev) {
        const allowed = ev.target.value.split(",").map((part) => part.trim().split(/\s+/)).filter((p) => p[0])
            .map(([length, unit]) => ({ length: parseInt(length, 10), unit: (unit || "DAY").toUpperCase() }));
        set(this.state.terms, "term.allowed", allowed);
        this.touched();
    }

    hasFrequency(value) {
        return (get(this.state.terms, "repaymentFrequency.allowed") || []).includes(value);
    }

    toggleFrequency(value) {
        const allowed = new Set(get(this.state.terms, "repaymentFrequency.allowed") || []);
        allowed.has(value) ? allowed.delete(value) : allowed.add(value);
        set(this.state.terms, "repaymentFrequency.allowed", FREQUENCIES.filter((f) => allowed.has(f)));
        this.touched();
    }

    get purposesText() {
        return (get(this.state.terms, "purposes.list") || []).join(", ");
    }

    editPurposes(ev) {
        set(this.state.terms, "purposes.list", ev.target.value.split(",").map((s) => s.trim()).filter(Boolean));
        this.touched();
    }

    get covers() {
        return [["PRINCIPAL", "Principal"], ["PRINCIPAL_AND_INTEREST", "Principal and interest"]];
    }

    get collateralTypes() {
        return [["CHATTELS", "Chattels"], ["VEHICLE", "Vehicle"], ["LAND", "Land"], ["DEPOSITS", "Deposits"],
            ["GOODS_FINANCED", "Goods financed"], ["RECEIVABLES", "Receivables"], ["SALARY", "Salary"]];
    }

    get documentTypes() {
        return [["MPESA_STATEMENT", "M-Pesa statement"], ["BANK_STATEMENT", "Bank statement"],
            ["LOGBOOK", "Logbook"], ["TITLE_DEED", "Title deed"], ["VALUATION_REPORT", "Valuation report"],
            ["COLLATERAL_PHOTO", "Collateral photo"], ["KRA_PIN_CERTIFICATE", "KRA PIN certificate"],
            ["ID_DOCUMENT", "ID document"], ["CLIENT_PHOTO", "Client photo"]];
    }

    editBool(path, ev) {
        set(this.state.terms, path, ev.target.checked);
        this.touched();
    }

    hasIn(path, value) {
        return (get(this.state.terms, path) || []).includes(value);
    }

    toggleIn(path, value) {
        const list = [...(get(this.state.terms, path) || [])];
        const at = list.indexOf(value);
        at >= 0 ? list.splice(at, 1) : list.push(value);
        set(this.state.terms, path, list);
        this.touched();
    }

    listText(path) {
        return (get(this.state.terms, path) || []).join(", ");
    }

    editList(path, ev) {
        set(this.state.terms, path, ev.target.value.split(",").map((s) => s.trim()).filter(Boolean));
        this.touched();
    }

    get otherDocumentsText() {
        const known = this.documentTypes.map((m) => m[0]);
        return (this.state.terms.documents || []).filter((d) => !known.includes(d)).join(", ");
    }

    editOtherDocuments(ev) {
        const known = this.documentTypes.map((m) => m[0]);
        const kept = (this.state.terms.documents || []).filter((d) => known.includes(d));
        const others = ev.target.value.split(",").map((s) => s.trim().toUpperCase().replace(/\s+/g, "_")).filter(Boolean);
        this.state.terms.documents = [...kept, ...others];
        this.touched();
    }

    get parties() {
        return ["BORROWER", "INSTITUTION", "THIRD_PARTY", "TAX_AUTHORITY", "PARTNER"];
    }

    get fees() {
        return this.state.terms.fees || [];
    }

    addFee() {
        this.state.terms.fees = [...this.fees, { name: "", label: "", appliesTo: "EVERY_LOAN", amount: { amount: "0.00", currency: "KES" }, taken: "UPFRONT", payer: "BORROWER", receiver: "INSTITUTION", exciseDuty: true, refundable: false, atCost: false }];
        this.touched();
    }

    removeFee(index) {
        this.state.terms.fees = this.fees.filter((_, i) => i !== index);
        this.touched();
    }

    editFee(index, key, ev) {
        const fee = this.fees[index];
        if (key === "amount") {
            fee.amount = { amount: Number(ev.target.value || 0).toFixed(2), currency: "KES" };
        } else if (["exciseDuty", "refundable", "atCost"].includes(key)) {
            fee[key] = ev.target.checked;
        } else if (key === "percentOfPrincipal") {
            fee.percentOfPrincipal = ev.target.value || null;
        } else {
            fee[key] = ev.target.value;
        }
        this.touched();
    }

    touched() {
        this.state.dirty = true;
        this.state.termsJson = JSON.stringify(this.state.terms, null, 2);
    }

    editJson(ev) {
        this.state.termsJson = ev.target.value;
        try {
            this.state.terms = JSON.parse(ev.target.value);
            this.state.jsonError = "";
        } catch {
            this.state.jsonError = _t("Not valid JSON yet.");
        }
        this.state.dirty = true;
    }

    /** A draft's empty required terms start from usual values, editable before saving. */
    fillDefaults() {
        const terms = this.state.terms;
        const empty = (path) => get(terms, path) == null || get(terms, path) === "";
        const defaults = {
            "holidayRule": "NEXT_WORKING_DAY",
            "roundingDecimals": 2,
            "defaultPeriod.daysPastDue": 30,
        };
        if (get(terms, "defaultInterest.rate.percent")) {
            defaults["defaultInterest.rate.per"] = get(terms, "interestRate.per") || "DAY";
        }
        let filled = false;
        for (const [path, value] of Object.entries(defaults)) {
            if (empty(path)) {
                set(terms, path, value);
                filled = true;
            }
        }
        for (const fee of terms.fees || []) {
            if (!fee.payer) { fee.payer = "BORROWER"; filled = true; }
            if (!fee.receiver) { fee.receiver = "INSTITUTION"; filled = true; }
        }
        if (filled) {
            this.touched();  // Save turns active: the defaults are kept only once saved
        }
    }

    /** Red when the contract requires the term and it is empty, or Validate found an error on it. */
    bad(path) {
        const empty = (v) => v == null || v === "" || (Array.isArray(v) && !v.length);
        if (REQUIRED.includes(path) && empty(get(this.state.terms, path))) {
            return true;
        }
        if (path === "defaultInterest.rate.per" && get(this.state.terms, "defaultInterest.rate.percent")
            && empty(get(this.state.terms, path))) {
            return true;  // a rate always names its period (FS-1233)
        }
        return (this.state.findings || []).some((f) => f.severity === "ERROR" && f.field === path);
    }

    findingsFor(prefix) {
        return (this.state.findings || []).filter((f) => f.field === prefix || f.field?.startsWith(`${prefix}.`) || f.field?.startsWith(`${prefix}[`));
    }

    // Actions ---------------------------------------------------------------

    async save() {
        if (this.state.jsonError) {
            this.state.error = { message: this.state.jsonError };
            return;
        }
        const result = await this.call("update_terms", { version_id: this.state.version.id, terms: this.state.terms }, _t("Terms saved."));
        if (result) {
            this.state.version = result.version;
            this.state.dirty = false;
        }
    }

    async validate() {
        if (this.state.dirty) {
            await this.save();
        }
        const result = await this.call("validate", { version_id: this.state.version.id });
        if (result) {
            this.state.findings = result.validation.findings || [];
            this.state.cbkNeeded = result.validation.cbkApprovalNeeded;
            this.notification.add(this.state.findings.length ? _t("See the findings.") : _t("No findings: the terms are complete."),
                { type: this.state.findings.some((f) => f.severity === "ERROR") ? "warning" : "success" });
        }
    }

    async preview() {
        if (this.state.dirty) {
            await this.save();
        }
        const result = await this.call("preview", { version_id: this.state.version.id });
        if (result) {
            this.state.preview = result.preview;
            this.state.tab = "preview";
        }
    }

    async submit() {
        const result = await this.call("submit", { version_id: this.state.version.id }, _t("Sent for approval: two people decide it."));
        if (result) {
            await this.load(this.state.version.id);
        }
    }

    async discard() {
        if (await this.call("discard", { version_id: this.state.version.id }, _t("Draft discarded."))) {
            this.state.version = null;
            await this.load();
        }
    }

    async newVersion() {
        const current = this.state.product?.currentVersion?.id || this.state.version?.id;
        const result = await this.call("new_version", { product_id: this.productId, copy_of: current || false }, _t("New draft version, copied from the current one."));
        if (result) {
            await this.load(result.version.id);
        }
    }

    async showKid() {
        const result = await this.call("kid", { version_id: this.state.version.id });
        if (result) {
            this.state.kid = result.kid;
            this.state.tab = "kid";
        }
    }

    async uploadCbk(ev) {
        const file = ev.target.files?.[0];
        if (!file) {
            return;
        }
        const data = await readAsBase64(file);
        const result = await this.call("upload_cbk_letter", { version_id: this.state.version.id, data, content_type: file.type }, _t("CBK's letter sent."));
        if (result) {
            this.state.cbk.documentId = result.documentId;
        }
        ev.target.value = "";
    }

    async recordCbk() {
        const cbk = this.state.cbk;
        const result = await this.call("record_cbk_approval", { version_id: this.state.version.id, reference: cbk.reference, dated: cbk.dated, document_id: cbk.documentId, effective_from: cbk.effectiveFrom }, _t("CBK's approval recorded."));
        if (result) {
            await this.load(this.state.version.id);
        }
    }

    async schedule() {
        const result = await this.call("schedule", { version_id: this.state.version.id, effective_from: this.state.scheduleFrom }, _t("Scheduled."));
        if (result) {
            await this.load(this.state.version.id);
        }
    }

    setCbk(key, ev) {
        this.state.cbk[key] = ev.target.value;
    }

    setScheduleFrom(ev) {
        this.state.scheduleFrom = ev.target.value;
    }

    openApproval() {
        return this.action.doAction({ type: "ir.actions.client", tag: "mfi_loan.approval_tasks",
            name: _t("Approval"), params: { requestId: this.state.version.approvalRequestId } });
    }

    setTab(tab) {
        this.state.tab = tab;
    }
}

registry.category("actions").add("mfi_loan.lending_product", MfiLendingProduct);
