/* global odoo */
import { registry } from "@web/core/registry";
import { RPCError } from "@web/core/network/rpc";
import { UncaughtPromiseError } from "@web/core/errors/error_service";

/**
 * Sign-in is Keycloak's: when the session has expired (for example the person's Keycloak sign-in
 * has ended while using the lending service), skip Odoo's "Session expired" dialog and go through
 * Sign out at once. It ends the Keycloak session as well, so Keycloak shows its sign-in page
 * instead of signing the person straight back in.
 */
const EXPIRED = "odoo.http.session.SessionExpiredException";

function sessionExpiredHandler(env, error, originalError) {
    if (!(error instanceof UncaughtPromiseError) || !(originalError instanceof RPCError)) {
        return false;
    }
    if (originalError.exceptionName !== EXPIRED) {
        return false;
    }
    error.unhandledRejectionEvent.preventDefault();
    // Sign out is a POST with the CSRF token; a submitted form is a page navigation, so Odoo's
    // Sign out redirects on to Keycloak's end-session page and then its sign-in page.
    const form = document.createElement("form");
    form.method = "POST";
    form.action = "/web/session/logout";
    for (const [name, value] of [["csrf_token", odoo.csrf_token], ["redirect", "/web/login"]]) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = value;
        form.appendChild(input);
    }
    document.body.appendChild(form);
    form.submit();
    return true;
}

registry.category("error_handlers").add("keycloakSessionExpired", sessionExpiredHandler, { sequence: 90 });
