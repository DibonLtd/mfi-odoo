from odoo import fields, models
from odoo.exceptions import UserError

from ..services.keycloak_admin import DEFAULT_LIFESPAN_HOURS, PREFIX, SSO_ONLY_PARAM, KeycloakAdmin, KeycloakError, Settings


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    keycloak_users_enabled = fields.Boolean("Create users in Keycloak", config_parameter=PREFIX + "enabled")
    keycloak_users_provider_id = fields.Many2one(
        "auth.oauth.provider", "Keycloak provider", config_parameter=PREFIX + "provider_id",
        help="The sign-in provider whose realm gets the users. Its token address gives the Keycloak address and realm.")
    keycloak_users_client_id = fields.Char(
        "Admin client", config_parameter=PREFIX + "client_id",
        help="Leave empty to use the provider's own client and secret (odoo). Otherwise a Keycloak client "
             "whose secret goes in odoo.conf as keycloak_admin_client_secret. Either way the client needs "
             "service accounts switched on and the realm-management role manage-users.")
    keycloak_users_scope = fields.Char(
        "Token scope", config_parameter=PREFIX + "scope",
        help="Only if the realm needs one to reach the admin API: a client scope that adds the admin API's audience.")
    keycloak_users_lifespan_hours = fields.Integer(
        "Invitation valid (hours)", default=DEFAULT_LIFESPAN_HOURS, config_parameter=PREFIX + "lifespan_hours")

    keycloak_roles_enabled = fields.Boolean(
        "Give Keycloak roles from access roles", config_parameter=PREFIX + "roles_enabled",
        help="Access roles (Settings → Users & Companies → Access roles) are published to Keycloak as realm "
             "roles holding their service permissions, and given to the people who hold them in Odoo. "
             "Realm roles not made by Odoo are never touched.")
    keycloak_role_clients = fields.Char(
        "Services with permissions", config_parameter=PREFIX + "role_clients",
        help="The Keycloak clients whose client roles are service permissions, separated by commas.")

    keycloak_approval_required = fields.Boolean(
        "Role changes need a second person's approval", config_parameter=PREFIX + "approval_required",
        help="A person's access roles change only through an access request, approved by someone else "
             "(access-keycloak §6). Direct changes are refused.")
    keycloak_approver_role_id = fields.Many2one(
        "keycloak.access.role", "Approved by holders of", config_parameter=PREFIX + "approver_role_id",
        help="The access role whose holders decide access requests, e.g. the chief executive. Empty: Odoo "
             "administrators. Never whoever asked, nor the person it is for.")

    keycloak_logout_return = fields.Boolean(
        "Return to Odoo after signing out", config_parameter=PREFIX + "logout_return",
        help="After the Keycloak sign-out, send the person back to Odoo's login page. Switch on only once "
             "<odoo address>/web/login is in the Keycloak client's Valid post logout redirect URIs: otherwise "
             "Keycloak refuses the sign-out and the session stays.")

    keycloak_sso_only = fields.Boolean(
        "Keycloak sign-in only", config_parameter=SSO_ONLY_PARAM,
        help="The login page shows only the Keycloak button, and Odoo refuses a password or passkey from "
             "anyone but administrators. Administrators sign in with a password at /web/login?login_form=1. "
             "API keys keep working.")

    def set_values(self):
        super().set_values()
        if self.keycloak_sso_only:
            # Sign-up would make accounts that can't sign in: invitation only.
            self.env["ir.config_parameter"].sudo().set_str("auth_signup.invitation_scope", "b2b")

    def action_keycloak_check_all_users(self):
        self.execute()
        return self.env["res.users"].action_keycloak_check_all()

    def action_keycloak_users_test(self):
        self.ensure_one()
        self.execute()
        try:
            KeycloakAdmin(Settings.load(self.env)).find("odoo-connection-test")
        except KeycloakError as error:
            raise UserError(str(error)) from None
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "success", "message": self.env._("Keycloak answered: Odoo can manage its users.")}}
