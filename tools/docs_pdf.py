#!/usr/bin/env python3
"""Build the staff PDFs in docs/: the UAT test cases and the user guide.

    python tools/docs_pdf.py            # both
    python tools/docs_pdf.py uat        # docs/UAT-test-cases.pdf (blank, to fill in)
    python tools/docs_pdf.py guide      # docs/User-guide-products-and-applications.pdf

Needs reportlab (pip install reportlab) and the DejaVu fonts (fonts-dejavu on Ubuntu),
which draw the arrows and quotes the built-in PDF fonts can't. Edit the texts below,
then rebuild: the PDFs are generated, never edited by hand.
"""

import sys
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.fonts import addMapping
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

DOCS = Path(__file__).resolve().parents[1] / "docs"
PLUM = colors.HexColor("#714B67")
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")

pdfmetrics.registerFont(TTFont("DejaVu", str(FONT_DIR / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
addMapping("DejaVu", 0, 0, "DejaVu")
addMapping("DejaVu", 1, 0, "DejaVu-Bold")

BODY = ParagraphStyle("body", fontName="DejaVu", fontSize=10, leading=14, spaceAfter=4, alignment=TA_LEFT)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.5, leading=10.5, spaceAfter=0)
HEAD = ParagraphStyle("head", parent=CELL, fontName="DejaVu-Bold", textColor=colors.white)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8.5, leading=11, textColor=colors.HexColor("#555555"))
H1 = ParagraphStyle("h1", parent=BODY, fontName="DejaVu-Bold", fontSize=18, leading=22, spaceAfter=2)
H2 = ParagraphStyle("h2", parent=BODY, fontName="DejaVu-Bold", fontSize=13, leading=17, spaceBefore=12,
                    spaceAfter=4, textColor=PLUM)
H3 = ParagraphStyle("h3", parent=BODY, fontName="DejaVu-Bold", fontSize=10.5, spaceBefore=6, spaceAfter=2)
AREA = ParagraphStyle("area", parent=BODY, fontName="DejaVu-Bold", fontSize=11.5, spaceBefore=10, spaceAfter=2)
NOTE = ParagraphStyle("note", parent=BODY, backColor=colors.HexColor("#FFF3CD"), borderPadding=6, spaceBefore=4,
                      spaceAfter=8)


def table_style():
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), PLUM),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BBBBBB")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F3F5")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ])


# ----------------------------------------------------------------------------
# UAT test cases: (area, prerequisite, [(id, test, steps, expected)])
# ----------------------------------------------------------------------------

UAT = [
    ("A. Sign-in and sign-out (Keycloak)",
     "Settings → Users: Keycloak provider set; Keycloak realm Frontend URL empty.",
     [("A1", "Keycloak-only login page", "Tick Keycloak sign-in only. Open /web/login.",
       "Only the SSO button. No password, passkey, sign-up, reset."),
      ("A2", "Staff sign in", "Log in with SSO as a staff user.", "Lands in Odoo, no error."),
      ("A3", "Staff password refused", "Staff user tries a password at /web/login?login_form=1.", "Refused."),
      ("A4", "Admin password works", "Administrator signs in at /web/login?login_form=1.", "Signs in."),
      ("A5", "Sign out ends Keycloak", "Log out, then click Log in with SSO.", "Keycloak asks for the password again."),
      ("A6", "Return to Odoo (optional)", "Register /web/login in Keycloak; tick Return to Odoo. Log out.",
       "Back on Odoo's login page.")]),
    ("B. Staff users in Keycloak",
     "Settings → Users: Create users in Keycloak ticked; admin client dibon-setup; Test connection OK.",
     [("B1", "Create user", "Create an internal user with an email.", "Keycloak badge: Invited. User exists in Keycloak."),
      ("B2", "Existing Keycloak user", "Check against Keycloak on a user already in Keycloak.",
       "Badge: In Keycloak (or Invited / Disabled as in Keycloak)."),
      ("B3", "Archive = disable", "Archive the user.", "Badge: Disabled. Cannot sign in."),
      ("B4", "Restore", "Unarchive the user.", "Badge: In Keycloak. Can sign in."),
      ("B5", "Users list", "Users list → Keycloak column and filters.", "Status visible; filters work.")]),
    ("C. Access roles and approval",
     "Settings → Users: Give Keycloak roles ticked; Services with permissions = lending.",
     [("C1", "Load permissions", "Keycloak permissions → Load permissions from Keycloak.", "client.* listed."),
      ("C2", "Publish roles", "Access roles → Publish all to Keycloak.", "Every role: Published."),
      ("C3", "Give a role", "User → Access roles tab → add Loan Officer.", "User gets Loan Officer group; role in Keycloak."),
      ("C4", "Conflict refused", "Give Super Admin + Chief Executive Officer to one user.", "Refused with message."),
      ("C5", "Approval on", "Tick Role changes need approval. Try to change roles directly.", "Refused."),
      ("C6", "Request and approve", "Request access change → Ask for approval; CEO approves.",
       "Role applied; chatter shows who asked and approved."),
      ("C7", "No self-approval", "Requester (or the user it is for) tries to approve.", "Refused.")]),
    ("D. Customer application link",
     "Officer has CRM rights. Staging is neutralized: copy the link from the chatter.",
     [("D1", "Send by email (default)", "CRM → Send application link → name + email → Send.",
       "Opportunity created; you = salesperson + lead generator; source = Application link."),
      ("D2", "Send by SMS / WhatsApp", "Choose SMS, or WhatsApp, with a mobile number.",
       "SMS queued / WhatsApp opens with the message ready."),
      ("D3", "Customer fills form", "Open the link on a phone; fill all; tick consent; Send.",
       "Thank-you page. Opportunity → Application tab filled."),
      ("D4", "Wrong entries", "Age under 18, bad phone, no consent.", "Errors on each field; nothing saved."),
      ("D5", "Link once only", "Open the same link again.", "“This link no longer works”."),
      ("D6", "Goes to onboarding", "Open the opportunity after D3.",
       "Stage Qualified; to-do: Review the customer's application; Onboard client button. No loan application yet."),
      ("D7", "Existing client", "Send a link to an existing client; they fill it with their ID number.",
       "Linked to that client, not onboarded again; chatter says so.")]),
    ("E. Review list, onboarding and metrics", "An opportunity from D3.",
     [("E1", "Applications to review", "CRM → Sales → Applications to review.", "D3's opportunity listed."),
      ("E2", "Smart buttons", "Open the opportunity.", "Applications (0), Onboarding (status), Contact."),
      ("E3", "Onboarding pre-filled", "Onboard client.",
       "Names, ID, DOB, KRA, address, business, next of kin filled."),
      ("E4", "Action done", "Save the client.",
       "Status Onboarding; Continue onboarding button; review to-do marked done; leaves the review list."),
      ("E4b", "Onboarding finished", "Finish the steps until the client is Active in the lending service.",
       "Status Onboarded; New loan application appears (refused before Active)."),
      ("E4c", "Client smart buttons", "Open the client.", "Opportunities, Onboarding and Applications buttons."),
      ("E5", "Lead source + generator", "Any opportunity form / list.", "Lead source and Lead generator shown."),
      ("E6", "Report", "CRM → Reporting → Lead generators.",
       "Per person: onboarded count, hours to fill / onboard / lead to client.")]),
    ("F. Onboarding in the lending service",
     "Settings → Kapu lending: Audience = lending; Document upload hosts empty (no vault).",
     [("F1", "Verify identity", "New client steps → Verify identity.", "Client created in the lending service."),
      ("F2", "Change phone", "Phone step → Change number → Save number → Send code.",
       "New number saved; code goes to it; verify again."),
      ("F3", "Documents (no vault)", "Documents step → upload ID and photo.",
       "Upload succeeds; files kept on the client in Odoo."),
      ("F4", "Submit", "Submit to lending service.", "Accepted; checks appear on the onboarding screen."),
      ("F5", "Name correction", "Client returned with names to correct.", "First, middle and last name fields highlighted."),
      ("F6", "Phone code limits", "Send codes too fast / out of hours.", "Clear message with the retry time.")]),
    ("G. ID check from lists (no API)",
     "Settings → Kapu lending → ID verification = Staging test people table.",
     [("G1", "Auto-fill from list", "New client: ID type National ID, number 12345670.",
       "Amani Wanjiru Otieno, 15 Jan 1990 filled in."),
      ("G2", "Mismatch blocks submit", "Change the date of birth, then Submit.", "Refused: date of birth does not match."),
      ("G3", "Verified identities", "Microfinance → Clients → Verified identities: add a person. New client: enter their ID.",
       "Details filled from the list.")]),
    ("H. Products (lending service)",
     "The lending service serves products. Credit manager signed in.",
     [("H1", "Load products", "Configuration → Products → Loan types → Load products from the lending service.",
       "Each product linked or added, with version, state and rate."),
      ("H2", "New version", "Loan type → Versions → New version.", "A draft, copied from the current terms."),
      ("H3", "Edit and save terms", "Change the rate and a fee → Save.", "Saved; the change shows after Refresh."),
      ("H4", "Validate", "Validate.", "Findings listed against each term, or “none”."),
      ("H5", "Preview", "Preview.", "Sample loans: instalments, total, net payout, APR; the KID."),
      ("H6", "Submit", "Submit for approval.", "State: In approval; an Approval link appears."),
      ("H7", "CBK letter / schedule", "CEO: upload CBK's letter, reference, dates → Record (or Schedule a date).",
       "State: Scheduled; Active on its date."),
      ("H8", "Drafter can't approve", "The drafter opens My tasks.", "The version's request is not in To decide.")]),
    ("I. Loan applications (lending service)",
     "Client onboarded in the lending service; loan type linked to a product. Loan officer signed in.",
     [("I1", "Quote", "New loan application → Purpose → Quote.", "Instalment, total, net payout and APR filled."),
      ("I2", "Create", "Add a guarantor and a security item → Create in lending service.",
       "State Draft; guarantor and item sent."),
      ("I3", "Guarantor consent", "Guarantor → Ask consent → type the code they read out.", "Consent: Given."),
      ("I4", "Missing items", "Submit with a required document missing.", "Refused, naming what is still needed."),
      ("I5", "Submit", "Attach it → Submit for approval.", "State In approval; Approval button appears."),
      ("I6", "Signed copy", "Once approved: Record signed copy (signers, terms code, scan, attest).",
       "Recorded; scan in chatter; Signed once all are in."),
      ("I7", "Wrong terms code", "Record a copy with a different terms code.", "Refused: print the documents again."),
      ("I8", "Withdraw", "On a draft: Withdraw with a reason.", "State Withdrawn; reason in chatter.")]),
    ("J. My tasks (approval engine)",
     "Settings → Kapu lending: Approval engine address set. Committee member signed in.",
     [("J1", "To decide", "My tasks → To decide (approval engine).", "Requests waiting for me, with amount and step."),
      ("J2", "A request", "Open one.", "Its chain, decisions so far, history; a link to the loan or product."),
      ("J3", "Approve", "Approve.", "Decision recorded; the request moves on or closes."),
      ("J4", "Return / decline needs a reason", "Return without a comment.", "Refused: say why."),
      ("J5", "Originator can't decide", "The loan's officer opens My tasks.", "Not in To decide; refused if tried."),
      ("J6", "Money step", "Approve a step that moves money.", "Asks to sign in again with the one-time code."),
      ("J7", "I submitted", "My tasks → I submitted.", "What I submitted, with its state.")]),
]


def build_uat(out):
    doc = SimpleDocTemplate(str(out), pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="UAT test cases: Roan Odoo", author="Dibon")
    width = landscape(A4)[0] - 24 * mm
    cols = [12 * mm, 42 * mm, 78 * mm, 78 * mm, 18 * mm, width - 228 * mm]
    title = ParagraphStyle("t", parent=H1)
    story = [Paragraph("UAT test cases: Roan Odoo staging", title),
             Paragraph(f"roan-odoo-staging.dibon.co.ke · {date.today():%d %b %Y} · Mark each case Pass or Fail; "
                       "note anything odd. H–J need the lending service and approval engine to serve them.", SMALL),
             Spacer(1, 4 * mm)]
    total = 0
    for name, prereq, cases in UAT:
        rows = [[Paragraph(h, HEAD) for h in ("ID", "Test", "Steps", "Expected", "Pass / Fail", "Notes")]]
        rows += [[Paragraph(f"<b>{c[0]}</b>", CELL), Paragraph(c[1], CELL), Paragraph(c[2], CELL),
                  Paragraph(c[3], CELL), "", ""] for c in cases]
        total += len(cases)
        table = Table(rows, colWidths=cols, repeatRows=1)
        table.setStyle(table_style())
        story.append(KeepTogether([Paragraph(name, AREA), Paragraph(f"Before: {prereq}", SMALL), table]))
    sign = Table([["Tested by", "", "Date", "", "Result", f"___ / {total} passed"]],
                 colWidths=[22 * mm, 60 * mm, 14 * mm, 40 * mm, 16 * mm, width - 152 * mm])
    sign.setStyle(TableStyle([("LINEBELOW", (1, 0), (1, 0), 0.5, colors.black),
                              ("LINEBELOW", (3, 0), (3, 0), 0.5, colors.black),
                              ("FONTNAME", (0, 0), (-1, -1), "DejaVu"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [Spacer(1, 8 * mm), sign]
    doc.build(story)
    return total


# ----------------------------------------------------------------------------
# User guide: products, loan applications, My tasks
# ----------------------------------------------------------------------------

def steps(items):
    return ListFlowable([ListItem(Paragraph(text, BODY), leftIndent=14) for text in items],
                        bulletType="1", bulletFontName="DejaVu-Bold", bulletFontSize=10, leftIndent=14)


def build_guide(out):
    story = [
        Paragraph("Products, loan applications and My tasks", H1),
        Paragraph(f"How to use them in Odoo · Roan Capital · {date.today():%d %b %Y}", SMALL),
        Spacer(1, 4 * mm),
        Paragraph("<b>Before you start:</b> the lending service and the approval engine don't serve these yet. Until "
                  "they do, these screens say <i>“not available yet”</i>. Everything else works as before.", NOTE),

        Paragraph("Products", H2),
        Paragraph("For the credit manager and head office.", SMALL),
        Paragraph("Link the loan types", H3),
        Paragraph("Microfinance → Configuration → Products → <b>Loan types</b> → <b>Load products from the lending service</b>. "
                  "Each product appears as a loan type, with its version, state and rate.", BODY),
        Paragraph("Start a new product", H3),
        Paragraph("On a loan type, click <b>Create in lending service</b>. Its limits and daily rate become the first "
                  "draft.", BODY),
        Paragraph("Change a product's terms", H3),
        Paragraph("On its row, click <b>Versions</b>, then:", BODY),
        steps([
            "<b>New version.</b> This copies the current terms into a draft.",
            "Edit the <b>Terms</b> tab: amounts, terms offered, repayment frequency, interest, fees, grace, default "
            "interest, purposes. Everything else is in the <b>All terms</b> tab. Click <b>Save</b>.",
            "Click <b>Validate</b>. Each problem is shown against its term; fix them until none are left.",
            "Click <b>Preview</b>. This shows sample loans: instalments, total repayable, net payout, APR, and the KID.",
            "Click <b>Submit for approval</b>. Two people approve it in My tasks, never the person who drafted it.",
            "Once approved, the <b>CEO or head office</b> does one of two things. If a price or credit term changed: "
            "upload <b>CBK's letter</b>, enter its reference and date, and the date it takes effect. Otherwise: "
            "<b>Schedule</b> it for a date.",
            "The version becomes <b>Active</b> on that date. Click <b>KID</b> to see the key information document.",
        ]),

        Paragraph("Loan applications", H2),
        Paragraph("For the loan officer. The client must already be onboarded in the lending service, and the loan "
                  "type must be linked to a product.", SMALL),
        steps([
            "<b>New loan application</b> as usual: client, loan type, amount, term. Enter the <b>Purpose</b> on the "
            "<b>Lending service</b> tab.",
            "Click <b>Quote</b>. The lending service's own calculator fills in the instalment, total, net payout and "
            "APR.",
            "Add <b>guarantors</b> (several allowed) and <b>security items</b> (any type: chattels, vehicle, land…). "
            "Attach documents under <b>Checks and documents</b>.",
            "Click <b>Create in lending service</b>. Guarantors and security go with it, and anything added later "
            "goes straight away.",
            "On each guarantor, click <b>Ask consent</b>. A code goes to the guarantor's own phone; type the code "
            "they read out.",
            "Click <b>Submit for approval</b>. Any documents not yet sent go first. If something is still missing, "
            "it's shown at the top of the tab.",
            "<b>Approved?</b> The documents are signed on paper. For each one, click <b>Record signed copy</b>: the "
            "document, its signers, the terms code printed on it, and the scan. Tick that you saw the signatures. "
            "The application becomes <b>Signed</b> once all of them are in.",
            "Changed your mind? Use <b>Withdraw</b>, with a reason.",
        ]),
        Paragraph("<b>Refresh</b> re-reads the application. The <b>In the lending service</b> filter on the loans "
                  "list finds these loans.", BODY),

        Paragraph("My tasks (approval engine)", H2),
        Paragraph("For anyone who approves: committee members, head office, the CEO, finance.", SMALL),
        steps([
            "Microfinance → <b>My tasks</b> → <b>To decide (approval engine)</b>. <b>To decide</b> lists what waits for you; "
            "<b>I submitted</b>, what you asked for.",
            "Open a request: its approval chain (who decides at each step), the decisions so far, and its history. "
            "<b>Open … in Odoo</b> takes you to the loan or product.",
            "Click <b>Approve</b>, <b>Return</b> (send it back to fix something) or <b>Decline</b>. Returning or "
            "declining needs a comment: the person who asked reads it.",
            "On a committee step you may change your vote until the step closes. Standing in for an away member? "
            "Choose them under <b>Decide for</b>.",
        ]),
        Paragraph("The engine enforces the rules: whoever asked never approves; nobody approves two steps in a row; "
                  "approving anything that moves money asks you to sign in again with your code. A loan in approval "
                  "also has an <b>Approval</b> button. Loans decided in Odoo itself keep the existing <b>Approvals</b> "
                  "menu.", BODY),
    ]
    roles = [
        ["Role", "Products", "Applications", "My tasks"],
        ["Credit manager, head office", "Draft and submit", "Create and submit", "Decide"],
        ["CEO, head office", "Record CBK's letter, schedule", "—", "Decide"],
        ["Loan officer", "View", "Create and submit", "Decide (never their own)"],
        ["Finance, collections", "View (finance)", "View", "Decide"],
        ["Auditor", "View", "View", "View only"],
    ]
    table = Table([[Paragraph(c, HEAD if r == 0 else CELL) for c in row] for r, row in enumerate(roles)],
                  colWidths=[48 * mm, 44 * mm, 40 * mm, 42 * mm])
    table.setStyle(table_style())
    story.append(KeepTogether([Paragraph("Who can do what", H2), table,
                               Paragraph("The approval engine decides who may decide each step, by role.", SMALL)]))
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title="Products, loan applications and My tasks: user guide",
                            author="Dibon")
    doc.build(story)


if __name__ == "__main__":
    which = sys.argv[1:] or ["uat", "guide"]
    if "uat" in which:
        print(build_uat(DOCS / "UAT-test-cases.pdf"), "UAT cases → docs/UAT-test-cases.pdf")
    if "guide" in which:
        build_guide(DOCS / "User-guide-products-and-applications.pdf")
        print("guide → docs/User-guide-products-and-applications.pdf")
