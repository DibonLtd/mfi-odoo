import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

import { Component, proxy, t, useProps } from "@odoo/owl";

/**
 * A new client, one step at a time. The form's sections carry `o_mfi_s` and
 * `o_mfi_s<n>`; this widget only says which step is shown (`data-step`), and
 * the stylesheet hides the others. Nothing is saved before the last step.
 * "Show whole page" shows the ordinary form. Saved clients open whole.
 *
 * Two copies share one state per record: the bar at the top (`nav` unset)
 * and the Back / Next buttons at the bottom (`nav="1"`).
 */
const STEPS = [
    { key: 1, title: _t("Identity"), icon: "badge" },
    { key: 2, title: _t("Contact"), icon: "call" },
    { key: 3, title: _t("Business"), icon: "storefront" },
    { key: 4, title: _t("Next of kin"), icon: "group", individualOnly: true },
    { key: 5, title: _t("Documents"), icon: "description" },
];
// What must be filled in before Next, per step and client type.
const REQUIRED = {
    individual: { 1: ["mfi_first_name", "mfi_last_name", "mfi_id_type", "mfi_id_number"], 2: ["phone", "email"] },
    business: { 1: ["name", "mfi_id_number"], 2: ["phone", "email", "mfi_contact_name"] },
};

const states = new WeakMap();

function stateOf(record) {
    if (!states.has(record)) {
        states.set(record, proxy({ guided: record.isNew, step: 1 }));
    }
    return states.get(record);
}

export class MfiClientSteps extends Component {
    static template = "mfi_loan.ClientSteps";
    props = useProps({ ...standardWidgetProps, nav: t.boolean().optional(false) });

    setup() {
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.state = stateOf(this.props.record);
    }

    get shown() {
        return this.props.record.isNew;
    }

    get steps() {
        const business = this.props.record.data.mfi_client_type === "business";
        return STEPS.filter((step) => !(business && step.individualOnly));
    }

    get index() {
        return Math.max(0, this.steps.findIndex((step) => step.key === this.state.step));
    }

    get isLast() {
        return this.index === this.steps.length - 1;
    }

    get dataStep() {
        return this.state.guided ? String(this.state.step) : "all";
    }

    stepClass(step, index) {
        if (step.key === this.state.step) {
            return "o_mfi_step_current";
        }
        return index < this.index ? "o_mfi_step_done" : "";
    }

    go(step) {
        this.state.step = step.key;
        this.scrollTop();
    }

    scrollTop() {
        document.querySelector(".o_action_manager .o_content")?.scrollTo({ top: 0, behavior: "smooth" });
    }

    missing() {
        const record = this.props.record;
        const type = record.data.mfi_client_type === "business" ? "business" : "individual";
        const names = REQUIRED[type][this.state.step] || [];
        return names.filter((name) => !record.data[name]).map((name) => record.fields[name].string);
    }

    async next() {
        const missing = this.missing();
        if (missing.length) {
            this.notification.add(missing.join(", "), { title: _t("Fill in first"), type: "warning" });
            return;
        }
        if (this.state.step === 1) {
            // A person is onboarded once: say so now, not after five steps.
            const existing = await this.orm.call("res.partner", "mfi_client_with_id", [
                this.props.record.data.mfi_id_number,
            ]);
            if (existing) {
                this.notification.add(
                    _t("%(client)s already has this ID. Open them from Clients and add a loan application there.", {
                        client: existing.clientNo || existing.name,
                    }),
                    { title: _t("Already a client"), type: "warning", sticky: true }
                );
                return;
            }
        }
        this.go(this.steps[this.index + 1]);
    }

    back() {
        this.go(this.steps[this.index - 1]);
    }

    async save() {
        const missing = this.missing();
        if (missing.length) {
            this.notification.add(missing.join(", "), { title: _t("Fill in first"), type: "warning" });
            return;
        }
        if (await this.props.record.save()) {
            this.state.guided = false;
            this.notification.add(_t("Client saved. Next: create them in the lending service."), { type: "success" });
            this.scrollTop();
        }
    }

    toggle() {
        this.state.guided = !this.state.guided;
    }
}

registry.category("view_widgets").add("mfi_client_steps", {
    component: MfiClientSteps,
    extractProps: ({ attrs }) => ({ nav: Boolean(attrs.nav) }),
});
