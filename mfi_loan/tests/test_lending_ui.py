"""The lending screens in a real browser, answered by the stub's own examples."""

from odoo.tests import HttpCase, tagged

from .test_lending import LendingSetup

SCREEN_CHECK = """
(async () => {
    const wait = async (test, what) => {
        for (let i = 0; i < 200; i++) {
            const found = test();
            if (found) { return found; }
            await new Promise((r) => setTimeout(r, 100));
        }
        throw new Error("not found: " + what);
    };
    const $ = (sel) => document.querySelector(sel);
    const byText = (sel, text) => [...document.querySelectorAll(sel)].find((e) => e.textContent.includes(text));
    %s
    await document.fonts.ready;
    const wide = [...document.querySelectorAll(".oi[data-icon]")].filter((e) => {
        const glyph = parseFloat(getComputedStyle(e, "::before").width);
        return glyph > parseFloat(getComputedStyle(e).fontSize) * 1.8;
    }).map((e) => e.dataset.icon);
    if (wide.length) { throw new Error("icons drawn as text: " + wide.join(", ")); }
    console.log("test successful");
})();
"""

ONBOARDING = """
    await wait(() => byText(".card-header", "Checklist"), "checklist");
    await wait(() => byText("li", "Phone confirmed"), "checklist item");
    if (!byText(".badge", "Draft")) { throw new Error("state badge"); }
    if (!byText(".o_mfi_lending", "•••••670")) { throw new Error("masked ID"); }
    if (byText("button", "Submit") && !byText("button", "Submit").disabled) {
        throw new Error("submit offered though not in actions");
    }
    byText("button", "Send code").click();
    await wait(() => byText(".o_notification", "Code sent"), "code sent notification");
    const input = $("input[inputmode=numeric]");
    input.value = "12";
    input.dispatchEvent(new Event("input"));
    byText("button", "Confirm").click();
    await wait(() => byText(".o_mfi_lending_error", "6 digits"), "local code check");
"""

CLIENTS = """
    await wait(() => byText("td", "Amani"), "live list row");
    if (!byText(".badge", "Under review")) { throw new Error("held badge"); }
"""

PUSH = """
    await wait(() => byText(".o_mfi_lending_push", "In the lending service"), "pushed row");
    await wait(() => byText(".o_mfi_lending_push", "consent"), "refused row with reason");
"""

WIZARD = """
    await wait(() => byText(".o_mfi_stepper", "Identity"), "the steps");
    if ($("div[name=mfi_next_of_kin_ids]")?.offsetParent) { throw new Error("details shown at the identity step"); }
    const fill = async (name, value) => {
        const input = await wait(() => $(`div[name=${name}] input`), name);
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
    };
    await fill("mfi_first_name", "Neema");
    await fill("mfi_last_name", "Achieng");
    await fill("mfi_id_number", "34567890");
    await fill("mfi_date_of_birth", "04/12/1990");
    await fill("phone", "0722 111 333");
    await fill("email", "neema@example.com");
    $("div[name=mfi_consent_to_checks] input").click();
    await new Promise((r) => setTimeout(r, 300));
    byText(".o_mfi_steps_bottom button", "Verify identity").click();
    await wait(() => byText(".o_notification", "Identity accepted"), "created in the lending service");
    await wait(() => byText(".o_mfi_step_panel", "6-digit code"), "the phone step");
    byText(".o_mfi_step_panel button", "Send code").click();
    await wait(() => byText(".o_notification", "Code sent"), "code sent");
    await wait(() => $(".o_mfi_code_input"), "code input");
"""

PRODUCT_SCREEN = """
    await wait(() => byText(".list-group-item", "v"), "the versions");
    await wait(() => byText(".card-body strong", "Version"), "a version");
    await wait(() => byText("label", "Interest rate"), "the terms as fields");
    const validate = await wait(() => byText("button", "Validate"), "validate offered");
    validate.click();
    await wait(() => byText(".card-header", "Findings"), "the findings");
    byText("button", "Preview").click();
    await wait(() => byText(".card-header", "APR"), "the calculator");
    byText(".nav-link", "All terms").click();
    await wait(() => $("textarea.font-monospace"), "every term");
"""


@tagged("post_install", "-at_install")
class TestLendingUi(LendingSetup, HttpCase):

    def setUp(self):
        super().setUp()
        self.transport = self.stub()

    def _client_action(self, tag, params):
        action = self.env["ir.actions.client"].create({"name": "Lending test", "tag": tag, "params": params})
        return f"/odoo/action-{action.id}"

    def _run(self, url, steps):
        self.browser_js(url, SCREEN_CHECK % steps, login="mfi_officer", timeout=120)

    def test_onboarding_screen(self):
        self.amani.mfi_lending_push()
        self._run(self._client_action("mfi_loan.lending_onboarding", {"partner_id": self.amani.id}), ONBOARDING)
        self.assertTrue([c for c in self.transport.calls if c["url"].endswith("/phone-verification")])

    def test_live_clients_list(self):
        self._run(self._client_action("mfi_loan.lending_clients", {}), CLIENTS)

    def test_bulk_push_dialog(self):
        ids = (self.amani | self.client).ids
        self._run(self._client_action("mfi_loan.lending_push", {"ids": ids}), PUSH)
        self.assertEqual(self.amani.mfi_lending_sync, "in_backend")
        self.assertEqual(self.client.mfi_lending_sync, "local")

    def test_product_versions_screen(self):
        url = self._client_action("mfi_loan.lending_product", {"productId": "7d2f1c3a-1b2c-4d5e-8f9a-0b1c2d3e4f50"})
        self.browser_js(url, SCREEN_CHECK % PRODUCT_SCREEN, login="mfi_cm1", timeout=120)
        self.assertTrue([c for c in self.transport.calls if c["url"].endswith("/validate")])
        self.assertTrue([c for c in self.transport.calls if c["url"].endswith("/preview")])

    def test_onboarding_steps(self):
        self._run("/odoo/action-mfi_loan.action_mfi_client_new", WIZARD)
        posts = [c["url"] for c in self.transport.calls if c["method"] == "POST"]
        self.assertTrue(any(url.endswith("/v1/clients") for url in posts), posts)
        self.assertTrue(any(url.endswith("/phone-verification") for url in posts), posts)
        client = self.env["res.partner"].search([("mfi_id_number", "=", "34567890")])
        self.assertTrue(client.mfi_lending_client_id)
