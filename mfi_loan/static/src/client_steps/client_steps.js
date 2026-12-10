import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

import { Component, proxy, t, useProps } from "@odoo/owl";

import { DOCUMENT_STATES, documentLabel, readAsBase64 } from "../lending/lending_utils";

/**
 * Onboarding a new client, one step at a time, each step done in the lending
 * service before the next (individuals):
 *
 *   identity   save, then POST /v1/clients            ("Verify identity")
 *   phone      send the code, then confirm it         (phone-verification)
 *   details    save; the change goes as a PATCH       (ResPartner.write)
 *   documents  upload to the service; Odoo keeps a reference only
 *   submit     submit for checks, then the onboarding screen
 *
 * Businesses are not in the lending service yet: their steps only capture,
 * and save at the end. The form's sections carry `o_mfi_s` and
 * `o_mfi_s_<step>`; this widget says which step is shown (`data-step`) and
 * the stylesheet hides the others. Two copies share one state per record:
 * the bar and the step's panel at the top, Back / Next at the bottom (`nav`).
 */
const INDIVIDUAL = [
    { key: "identity", title: _t("Identity"), required: ["mfi_first_name", "mfi_last_name", "mfi_id_type", "mfi_id_number", "mfi_date_of_birth", "phone", "email"] },
    { key: "phone", title: _t("Phone"), panel: true },
    { key: "details", title: _t("Details") },
    { key: "documents", title: _t("Documents"), panel: true },
    { key: "submit", title: _t("Submit"), panel: true },
];
const BUSINESS = [
    { key: "b_identity", title: _t("Identity"), required: ["name", "mfi_id_number"] },
    { key: "b_contact", title: _t("Contact"), required: ["phone", "email", "mfi_contact_name"] },
    { key: "b_business", title: _t("Business") },
    { key: "b_documents", title: _t("Documents") },
];
const ACCEPTED_FILES = "image/jpeg,image/png,application/pdf";

const states = new WeakMap();

/** A client being onboarded: new, or saved but not yet in the lending service (its push
 * failed, or it was left half way): the steps resume where it stands. */
function onboarding(record) {
    const data = record.data;
    return record.isNew || (data.is_mfi_client && data.mfi_client_type !== "business" && !data.mfi_lending_client_id);
}

function stateOf(record) {
    if (!states.has(record)) {
        const resume = onboarding(record);
        states.set(record, proxy({
            active: resume, // the steps are for a client being onboarded now
            guided: resume,
            step: "identity",
            busy: false,
            error: null,
            lending: null, // the service's read: client, documents (never stored)
            codeSent: false,
            code: "",
            changingPhone: false, // the Phone step's "Change number"
            newPhone: "",
        }));
    }
    return states.get(record);
}

export class MfiClientSteps extends Component {
    static template = "mfi_loan.ClientSteps";
    props = useProps({ ...standardWidgetProps, nav: t.boolean().optional(false) });

    setup() {
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = stateOf(this.props.record);
        this.acceptedFiles = ACCEPTED_FILES;
        this.documentStates = DOCUMENT_STATES;
    }

    // ------------------------------------------------------------------
    // Where we are
    // ------------------------------------------------------------------

    get record() {
        return this.props.record;
    }

    get business() {
        return this.record.data.mfi_client_type === "business";
    }

    get steps() {
        return this.business ? BUSINESS : INDIVIDUAL;
    }

    get index() {
        return Math.max(0, this.steps.findIndex((step) => step.key === this.state.step));
    }

    get current() {
        return this.steps[this.index];
    }

    get isLast() {
        return this.index === this.steps.length - 1;
    }

    get dataStep() {
        return this.state.guided ? this.current.key : "all";
    }

    get inService() {
        return Boolean(this.record.data.mfi_lending_client_id);
    }

    stepClass(step, index) {
        if (index === this.index) {
            return "o_mfi_step_current";
        }
        return index < this.index ? "o_mfi_step_done" : "";
    }

    get nextLabel() {
        switch (this.current.key) {
            case "identity":
                return this.inService ? _t("Next") : _t("Verify identity");
            case "phone":
                return this.phoneConfirmed ? _t("Next") : _t("Skip for now");
            case "details":
                return _t("Save and continue");
            default:
                return _t("Next");
        }
    }

    // ------------------------------------------------------------------
    // Moving
    // ------------------------------------------------------------------

    async go(index) {
        this.state.error = null;
        this.state.step = this.steps[index].key;
        document.querySelector(".o_action_manager .o_content")?.scrollTo({ top: 0, behavior: "smooth" });
        if (this.steps[index].panel) {
            await this.readLending();
        }
    }

    async jump(index) {
        // Ahead of the identity step there is nothing in the service to work on.
        if (index > this.index && !this.business && !this.inService) {
            return;
        }
        await this.go(index);
    }

    back() {
        return this.go(this.index - 1);
    }

    missing() {
        const names = this.current.required || [];
        const labels = names.filter((name) => !this.record.data[name]).map((name) => this.record.fields[name].string);
        if (this.current.key === "identity" && !this.record.data.mfi_consent_to_checks) {
            labels.push(this.record.fields.mfi_consent_to_checks.string);
        }
        return labels;
    }

    async next() {
        if (this.state.busy) {
            return;
        }
        const missing = this.missing();
        if (missing.length) {
            this.notification.add(missing.join(", "), { title: _t("Fill in first"), type: "warning" });
            return;
        }
        this.state.busy = true;
        this.state.error = null;
        try {
            if (!(await this.finishStep())) {
                return;
            }
        } finally {
            this.state.busy = false;
        }
        if (this.isLast) {
            this.state.active = false; // a business: saved, the whole page now
            this.state.guided = false;
            this.notification.add(_t("Client saved."), { type: "success" });
            return;
        }
        await this.go(this.index + 1);
    }

    /** What a step does before the next one. False: stay. */
    async finishStep() {
        const key = this.current.key;
        if ((key === "identity" || key === "b_identity") && this.record.isNew && !(await this.idIsFree())) {
            return false;
        }
        if (key === "identity") {
            return this.inService ? this.record.save() : this.verifyIdentity();
        }
        if (key === "details" || this.isLast) {
            return this.record.save();
        }
        return true;
    }

    /** A person is onboarded once: say so now, not after five steps. */
    async idIsFree() {
        const existing = await this.orm.call("res.partner", "mfi_client_with_id", [this.record.data.mfi_id_number]);
        if (existing) {
            this.notification.add(
                _t("%(client)s already has this ID. Open them from Clients and add a loan application there.", {
                    client: existing.clientNo || existing.name,
                }),
                { title: _t("Already a client"), type: "warning", sticky: true }
            );
        }
        return !existing;
    }

    /** Save, then create the client in the lending service (POST /v1/clients). */
    async verifyIdentity() {
        if (!(await this.record.save())) {
            return false;
        }
        const result = await this.orm.call("res.partner", "mfi_lending_push", [[this.record.resId]]);
        await this.record.load();
        if (!result.ok) {
            this.state.error = result.error;
            return false;
        }
        this.notification.add(_t("Identity accepted: the client is in the lending service."), { type: "success" });
        for (const note of result.skipped || []) {
            this.notification.add(note, { type: "info" });
        }
        return true;
    }

    toggle() {
        this.state.guided = !this.state.guided;
    }

    // ------------------------------------------------------------------
    // The lending service: read live, commands
    // ------------------------------------------------------------------

    async readLending() {
        if (!this.record.resId || !this.inService) {
            return;
        }
        const result = await this.orm.call("res.partner", "mfi_lending_read", [[this.record.resId]]);
        if (result.ok) {
            this.state.lending = { client: result.client, documents: result.documents };
        } else {
            this.state.error = result.error;
        }
    }

    async command(name, params = {}, success = "") {
        if (this.state.busy) {
            return null;
        }
        this.state.busy = true;
        this.state.error = null;
        try {
            const result = await this.orm.call("res.partner", "mfi_lending_command", [[this.record.resId], name, params]);
            if (!result.ok) {
                this.state.error = result.error;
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

    get actions() {
        return this.state.lending?.client?.actions || [];
    }

    get phoneConfirmed() {
        return Boolean(this.state.lending?.client?.phoneConfirmed);
    }

    async sendCode() {
        if (await this.command("send_phone_code", {}, _t("Code sent to the client's phone."))) {
            this.state.codeSent = true;
        }
    }

    async confirmCode() {
        const code = (this.state.code || "").trim();
        if (!/^[0-9]{6}$/.test(code)) {
            this.state.error = { message: _t("The code has 6 digits.") };
            return;
        }
        if (await this.command("confirm_phone", { code }, _t("Phone verified."))) {
            this.state.code = "";
            this.state.codeSent = false;
            await this.readLending();
        }
    }

    onCode(ev) {
        this.state.code = ev.target.value;
    }

    /** A draft's phone can change (contract: PATCH, only while DRAFT); the new one is confirmed again. */
    get canChangePhone() {
        return this.state.lending?.client?.state === "DRAFT";
    }

    startPhoneChange() {
        this.state.newPhone = "";
        this.state.error = null;
        this.state.changingPhone = true;
    }

    cancelPhoneChange() {
        this.state.changingPhone = false;
    }

    onNewPhone(ev) {
        this.state.newPhone = ev.target.value;
    }

    async savePhone() {
        const phone = (this.state.newPhone || "").trim();
        if (!phone) {
            this.state.error = { message: _t("Enter the new phone number.") };
            return;
        }
        const result = await this.command("update_contact", { values: { phone } },
            _t("Phone changed. Send a code to the new number."));
        if (result) {
            this.state.changingPhone = false;
            this.state.codeSent = false; // a code sent to the old number is void
            this.state.code = "";
            await this.record.load(); // Odoo's copy of the phone, as the service now has it
            await this.readLending();
        }
    }

    get documentTypes() {
        const types = ["ID_DOCUMENT", "CLIENT_PHOTO"];
        if (this.record.data.mfi_kra_pin) {
            types.push("KRA_PIN_CERTIFICATE");
        }
        return types;
    }

    documentLabel(type) {
        return documentLabel(type);
    }

    /** The service's latest document of a type, if any. */
    documentOf(type) {
        const items = (this.state.lending?.documents?.items || []).filter((d) => d.documentType === type);
        return items[items.length - 1];
    }

    get documentsUnavailable() {
        return Boolean(this.state.lending?.documents?.unavailable);
    }

    async upload(type, ev) {
        const file = ev.target.files?.[0];
        ev.target.value = "";
        if (!file) {
            return;
        }
        if (!ACCEPTED_FILES.split(",").includes(file.type)) {
            this.state.error = { message: _t("Only JPEG, PNG or PDF files are accepted.") };
            return;
        }
        const data = await readAsBase64(file);
        const params = { documentType: type, contentType: file.type, data };
        if (await this.command("upload_file", params, _t("Sent to the lending service."))) {
            await this.readLending();
        }
    }

    async sendLink() {
        const documentTypes = this.documentTypes.filter((type) => !this.documentOf(type));
        if (!documentTypes.length) {
            return;
        }
        await this.command("send_upload_link", { documentTypes, channel: "SMS" },
            _t("Upload link texted to the client."));
    }

    /** What the service verifies, and whether it is ready (the Submit step). */
    get readiness() {
        const items = [
            { label: _t("Identity: client created in the lending service"), done: this.inService },
            { label: _t("Phone verified"), done: this.phoneConfirmed },
        ];
        for (const type of this.documentTypes) {
            const doc = this.documentOf(type);
            items.push({
                label: documentLabel(type),
                done: Boolean(doc && doc.state !== "REJECTED"),
                note: doc ? DOCUMENT_STATES[doc.state] || doc.state : _t("Not sent"),
            });
        }
        return items;
    }

    get canSubmit() {
        return this.actions.includes("submit");
    }

    async submit() {
        if (await this.command("submit", {}, _t("Submitted: the checks are running."))) {
            this.state.active = false;
            const action = await this.orm.call("res.partner", "action_mfi_lending_open", [[this.record.resId]]);
            await this.action.doAction(action);
        }
    }

    finishLater() {
        this.state.active = false;
        this.state.guided = false;
    }
}

registry.category("view_widgets").add("mfi_client_steps", {
    component: MfiClientSteps,
    extractProps: ({ attrs }) => ({ nav: Boolean(attrs.nav) }),
});
