"""Every opportunity gets a lead generator (the person who brought it): for those made
before this field, the salesperson, else whoever created it. Opportunities whose contact
is already a client get their onboarding date, as best known: the client's creation."""


def migrate(cr, version):
    cr.execute("""
        UPDATE crm_lead SET mfi_lead_generator_id = COALESCE(user_id, create_uid)
         WHERE mfi_lead_generator_id IS NULL
    """)
    cr.execute("""
        UPDATE crm_lead l SET mfi_onboarded_at = p.create_date
          FROM res_partner p
         WHERE l.partner_id = p.id AND p.is_mfi_client AND l.mfi_onboarded_at IS NULL
    """)
    # The status and turnaround follow from those dates: recompute them for every opportunity.
    from odoo import SUPERUSER_ID, api  # noqa: PLC0415

    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env["crm.lead"].with_context(active_test=False).search([])
    for name in ("mfi_application_state", "mfi_hours_lead_to_client"):
        env.add_to_compute(leads._fields[name], leads)
    env.flush_all()
