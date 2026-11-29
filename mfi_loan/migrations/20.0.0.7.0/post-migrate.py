"""CRM came in with 20.0.0.7.0. Its stages already existed, so the module's
noupdate data skipped them: open onboarding from Qualified on, as a new
install does (data/mfi_crm_data.xml)."""

from odoo import SUPERUSER_ID, api

STAGES = ("crm.stage_lead2", "crm.stage_lead3", "crm.stage_lead4")


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in STAGES:
        stage = env.ref(xmlid, raise_if_not_found=False)
        if stage:
            stage.mfi_onboarding = True
