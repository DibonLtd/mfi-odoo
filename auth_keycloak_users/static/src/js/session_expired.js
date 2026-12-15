import { registry } from "@web/core/registry";
import { RPCError } from "@web/core/network/rpc";
import { UncaughtPromiseError } from "@web/core/errors/error_service";

/**
 * Sign-in is Keycloak's: when the server ends the Odoo session (for example because the lending
 * service no longer accepts the person's Keycloak sign-in), skip Odoo's "Session expired" dialog
 * and reload at once. A signed-out page goes to the sign-in page, and from there to Keycloak.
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
    window.location.reload();
    return true;
}

registry.category("error_handlers").add("keycloakSessionExpired", sessionExpiredHandler, { sequence: 90 });
