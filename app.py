# app.py: the entry point for InvoiceFlow.
# Run it with:  streamlit run app.py
#
# You first pick who you are (AP executive, Manager, Finance lead or Director).
# The sidebar then shows only that person's pages. Each page is a plain function below.
#
# Design rules used across every page (so the app feels consistent):
#   - Money is always shown as ₹1,20,000 (Indian grouping), dates as 14 Nov 2026
#   - Status colours: red = blocked/rejected, orange = needs attention,
#     blue/violet = in progress, green = done
#   - Each page leads with what needs your attention, then the details
#   - One main (filled) button per area; reject always asks for a reason in a pop-up

import base64
import hashlib
import json
import os
import uuid
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from src import checks, db, demo, routing, tax
from src.extract import FIELDS, extract_invoice

ASSETS = Path(__file__).resolve().parent / "assets"
st.set_page_config(page_title="InvoiceFlow", page_icon=str(ASSETS / "icon.svg"), layout="wide")

# A little extra styling on top of the theme in .streamlit/config.toml
st.html("""
<style>
  /* 3.2rem on top leaves room for Streamlit Cloud's top bar (Share, GitHub icons) */
  .block-container {max-width: 1400px; padding: 3.2rem 2.5rem 1.5rem 2.5rem;}
  [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {gap: .6rem;}
  [data-testid="stSidebarHeader"] {padding-bottom: .25rem; margin-bottom: 0;}
  [data-testid="stSidebarUserContent"] {padding-top: .5rem;}
  h3 {font-size: 1.15rem !important; padding: 1rem 0 .3rem 0 !important;}
  [data-testid="stVerticalBlockBorderWrapper"] {background: #FFFFFF; box-shadow: 0 1px 2px rgba(16,24,40,.05);}
  [data-testid="stMetric"] {background: #FFFFFF;}
  [data-testid="stSidebarNav"] a span {font-weight: 500;}
  .if-header h1 {font-size: 1.75rem; font-weight: 700; margin: 0; padding: 0;}
  .if-header p {color: #5B6075; margin: .15rem 0 .4rem 0; font-size: .92rem;}
  .if-title {font-size: 1.25rem; font-weight: 700; line-height: 1.3;}
  .if-amount {font-size: 1.5rem; font-weight: 700; text-align: right; line-height: 1.2;}
  .if-sub {color: #5B6075; font-size: .88rem;}
  .if-right {text-align: right;}
  .if-hero {text-align: center; padding: 8vh 0 .6rem 0;}
  .if-hero h1 {font-size: 2rem; font-weight: 700; margin: .4rem 0 .2rem 0;}
  .if-hero p {color: #5B6075; font-size: 1.05rem; margin: 0;}
  .if-pay {background: #EEF0FF; border-radius: 10px; padding: .7rem .9rem;}
  .if-pay b {font-size: 1.2rem;}
  /* Hide the small + and - buttons on number boxes: amounts are typed, not stepped */
  [data-testid="stNumberInputStepDown"], [data-testid="stNumberInputStepUp"] {display: none;}
</style>
""")

# Who is using the app, and which private workspace holds their data. Three set-ups:
#   1. Your laptop (your .env key):        one normal database, no Google sign-in
#   2. Public app with Google sign-in:      each Google account has its own private
#      (online database + login secrets)    workspace in the online database; it is
#                                           still there tomorrow
#   3. Public app without those secrets:    each browser tab gets a temporary private
#                                           workspace that ends with the tab
#   (On your laptop without a key: still one normal database; paste a key in the app to read.)
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"


def google_sign_in_ready():
    try:
        return db.using_postgres() and "auth" in st.secrets
    except Exception:          # no secrets file at all (e.g. on your laptop)
        return False


GOOGLE_ACCOUNTS = google_sign_in_ready()
# Streamlit Community Cloud runs apps from /mount/src. Temporary per-tab workspaces are
# only for the public server (as a safety net if the sign-in secrets are missing) and
# the demo tests. Your laptop always keeps one normal database, with or without a key.
ON_STREAMLIT_CLOUD = Path(__file__).resolve().as_posix().startswith("/mount/src")
NEEDS_GOOGLE_SIGN_IN = GOOGLE_ACCOUNTS and not st.user.is_logged_in

if GOOGLE_ACCOUNTS and st.user.is_logged_in:
    # The workspace name comes from the Google email, scrambled (hashed) so the
    # email itself is never used as a name. Same email -> same workspace every day.
    email = (st.user.email or "").strip().lower()
    st.session_state.workspace = "u_" + hashlib.sha256(email.encode()).hexdigest()[:24]
elif not GOOGLE_ACCOUNTS and (ON_STREAMLIT_CLOUD or os.environ.get("INVOICEFLOW_DEMO") == "1"):
    if "workspace" not in st.session_state:
        st.session_state.workspace = "t_" + uuid.uuid4().hex     # long random name nobody can guess
        demo.clean_old_workspaces(db.DB_PATH.parent / "workspaces", UPLOAD_DIR)

if st.session_state.get("workspace"):
    UPLOAD_DIR = UPLOAD_DIR / st.session_state.workspace
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Every database call asks "whose session is this?" and opens that user's workspace
# (button actions included). No workspace (your laptop) means the normal database.
db.set_workspace_resolver(lambda: st.session_state.get("workspace"))

# Make sure the database and tables exist (loads vendors and POs on first run).
# Skipped until the person has signed in with Google, when that is required.
if not NEEDS_GOOGLE_SIGN_IN:
    db.init_db()

# Streamlit reruns this whole file on every click, so normal variables are forgotten.
# st.session_state is a small memory that survives those reruns.
#   uploader_key:   changing it gives the upload box a new identity, which empties it
#   last_upload:    the result of the most recent upload, so it stays on screen
#   flash:          a short message to pop up once after an action, e.g. "Sent for approval"
#   role:           who is signed in (None means show the sign-in screen)
#   review_target:  invoice to open on Review after clicking "Go to review"
#   queue_version:  bumped after an action, so the Review queue selects the next invoice
st.session_state.setdefault("uploader_key", 0)
st.session_state.setdefault("last_upload", None)
st.session_state.setdefault("flash", None)
st.session_state.setdefault("role", None)
st.session_state.setdefault("review_target", None)
st.session_state.setdefault("queue_version", 0)


# ---------- Formatting: one style for money, dates and statuses ----------

# Money: ₹1,20,000
def money(value):
    return checks.rupees(value or 0)


# Dates: "2026-11-14" -> "14 Nov 2026"
def fmt_date(value):
    if not value:
        return "not set"
    if isinstance(value, str):
        try:
            value = datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return value
    return value.strftime("%d %b %Y").lstrip("0")


# Timestamps: "2026-12-03 17:24:05" -> "3 Dec 2026, 17:24"
def fmt_when(text):
    when = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    return when.strftime("%d %b %Y, %H:%M").lstrip("0")


# How long something has waited, in words: "5h", "1 day 6h", "3 days"
def fmt_wait(hours):
    if hours < 24:
        return f"{hours:.0f}h"
    days, rest = int(hours // 24), int(hours % 24)
    text = f"{days} day{'s' if days > 1 else ''}"
    return text + (f" {rest}h" if rest and days < 3 else "")


# Status colours (Streamlit badge colour names). Same meaning everywhere.
STATUS_COLOURS = {
    "Uploaded": "blue", "Needs review": "orange", "Blocked": "red",
    "Pending approval": "violet", "Ready to pay": "green", "Rejected": "red",
}
# The same colours as hex codes, for tables
STATUS_HEX = {"blue": "#1D4ED8", "orange": "#B45309", "red": "#B91C1C", "violet": "#6D28D9", "green": "#15803D"}

# Plain-language name for "Uploaded" (all checks passed, AP has not sent it yet)
STATUS_LABEL = {"Uploaded": "Ready to send"}


def status_badge(status):
    return f":{STATUS_COLOURS.get(status, 'gray')}-badge[{STATUS_LABEL.get(status, status)}]"


# Colour the "Status" column of a table (pandas Styler, which st.dataframe understands)
def styled_table(rows, status_column="Status"):
    frame = pd.DataFrame(rows)
    if frame.empty or status_column not in frame:
        return frame

    def colour(value):
        for status, label in list(STATUS_LABEL.items()) + [(s, s) for s in STATUS_COLOURS]:
            if value == label:
                return f"color: {STATUS_HEX[STATUS_COLOURS[status]]}; font-weight: 600"
        return ""
    return frame.style.map(colour, subset=[status_column])


# ---------- Shared helpers ----------

# Page heading: a title and one line saying what the page is for
def page_header(title, subtitle):
    st.html(f'<div class="if-header"><h1>{title}</h1><p>{subtitle}</p></div>')


# Pop up the message left by the last action (then forget it)
def show_flash():
    if st.session_state.flash:
        text, icon = st.session_state.flash
        st.toast(text, icon=icon)
        st.session_state.flash = None


def flash(text, icon=":material/check_circle:"):
    st.session_state.flash = (text, icon)


# Run all rule checks on a set of invoice fields.
# exclude_id: when re-checking a saved invoice, leave it out of the duplicate
# check, otherwise it would count as a duplicate of itself.
def run_checks(data, exclude_id=None):
    existing = db.fetch_all(
        """SELECT invoice_id, vendor_id, invoice_number FROM invoices
           WHERE status NOT IN ('Blocked', 'Rejected') AND invoice_id != ?""",
        (exclude_id if exclude_id is not None else -1,),
    )
    return checks.run_all_checks(
        data,
        vendors=db.fetch_all("SELECT * FROM vendors"),
        # POs with "committed" money (other invoices waiting for approval), so two
        # invoices can't over-use one PO together
        purchase_orders=routing.purchase_orders_with_commitments(exclude_id),
        existing_invoices=existing,
    )


# Turn the checks' overall result into the status we save.
# "Passed" is saved as "Uploaded": ready for the AP executive to send.
def status_from(check_result):
    return "Uploaded" if check_result["status"] == "Passed" else check_result["status"]


# Work out TDS for an invoice and save it with the net payable.
#   override: a TDS amount set by Finance, or None to use the suggestion
# Returns the suggestion (rate, amount, reason) so the page can show it.
def apply_tds(invoice_id, data, check_result, override=None, actor="System"):
    suggestion = tax.suggest_for(data, check_result, exclude_id=invoice_id)
    if override is not None:
        tds_amount = float(override)
        note = f"Finance set TDS to {money(tds_amount)} (suggested {money(suggestion['amount'])})"
    else:
        tds_amount = suggestion["amount"] or 0.0
        note = suggestion["reason"]
    net = tax.net_payable(data.get("total_amount"), tds_amount)
    db.save_tds(invoice_id, tds_amount, net, override is not None, actor, note)
    return suggestion


# Is this vendor an MSME? (1 or 0 in the vendor master)
def is_msme(vendor_id):
    rows = db.fetch_all("SELECT is_msme FROM vendors WHERE vendor_id = ?", (vendor_id,))
    return bool(rows and rows[0]["is_msme"])


# One line of text for the MSME payment deadline, or None if it does not apply
def msme_text(vendor_id, accepted_date):
    if not is_msme(vendor_id):
        return None
    due = tax.msme_due_date(accepted_date, True)
    if due is None:
        return ":blue-badge[MSME] 45 day payment clock starts when the Manager approves."
    left = tax.days_left(due)
    colour = "red" if left < MSME_WARNING_DAYS else "green"
    return f":blue-badge[MSME] Pay by **{fmt_date(due)}** :{colour}-badge[{left} days left]"


# Show every check: failed ones first in red, passed ones in green
def show_checks(check_list):
    for c in sorted(check_list, key=lambda c: c["passed"]):
        icon = ":green[✔]" if c["passed"] else ":red[✘]"
        st.markdown(f"{icon} **{c['name']}**: {c['message']}")


# Show the invoice PDF, or a warning if the file is gone
# Show the invoice PDF: from the database if it is stored there, otherwise from the file
def show_pdf(invoice, height=820):
    pdf_path = Path(invoice.get("pdf_path") or "")
    if invoice.get("pdf_data"):
        st.pdf(bytes(invoice["pdf_data"]), height=height)
    elif pdf_path.is_file():
        st.pdf(pdf_path, height=height)
    else:
        st.warning("PDF file not found. It may have been deleted from the uploads folder.")


# Show the history of one invoice as a simple timeline, oldest first
def show_history(invoice_id):
    rows = db.fetch_all(
        "SELECT timestamp, actor, action, details FROM audit_log WHERE invoice_id = ? ORDER BY log_id",
        (invoice_id,),
    )
    for row in rows:
        details = f"  \n:gray[{row['details']}]" if row["details"] else ""
        st.markdown(f"**{fmt_when(row['timestamp'])}** · {row['actor']} · {row['action']}{details}")


# A friendly "nothing here" card with an optional next step
def empty_state(icon, title, text, link_page=None, link_label=None):
    with st.container(border=True, horizontal_alignment="center"):
        st.markdown(f"### {icon} {title}")
        st.markdown(f":gray[{text}]")
        if link_page:
            st.page_link(NAV_PAGES[link_page], label=link_label, icon=":material/arrow_forward:")


# Reject pop-up: always asks for a reason, which goes into the history.
#   on_reject: function to call with the reason when confirmed
@st.dialog("Reject invoice")
def reject_dialog(title, on_reject):
    st.markdown(f"**{title}**")
    reason = st.text_area("Reason (the vendor and the history will show this)",
                          placeholder="e.g. Wrong PO, please re-issue against PO-2026-104")
    left, right = st.columns(2)
    if left.button("Cancel", width="stretch"):
        st.rerun()
    if right.button("Reject invoice", type="primary", width="stretch", icon=":material/block:"):
        if not reason.strip():
            st.error("Please type a reason.")
        else:
            on_reject(reason.strip())
            st.rerun()


# ---------- Upload page ----------
# The AP executive uploads a PDF, Claude reads it, the checks run, and the
# invoice is saved. One clear result card tells them what to do next.
def upload_page():
    live = demo.live_ai_available()

    # Demo version (public app, no API key of its own): visitors bring their own key
    if not live:
        page_header("Upload invoice", "Add a vendor invoice PDF. Claude reads it and the system checks it for problems.")
        show_flash()
        own_key_section()
        if st.session_state.last_upload is not None:
            show_upload_result(st.session_state.last_upload)
        show_recent_uploads()
        return

    page_header("Upload invoice", "Add a vendor invoice PDF. Claude reads it and the system checks it for problems.")
    show_flash()
    uploaded = st.file_uploader(
        "Invoice PDF", type=["pdf"], key=f"uploader_{st.session_state.uploader_key}",
        label_visibility="collapsed",
    )

    # Only call Claude when the button is clicked (each live call costs a little money)
    if uploaded is not None and st.button("Read and check invoice", type="primary", icon=":material/auto_awesome:"):
        with st.spinner("Claude is reading the invoice..."):
            st.session_state.last_upload = process_upload(uploaded.name, uploaded.getvalue())
        # Empty the upload box by giving it a new key, then redraw the page
        st.session_state.uploader_key += 1
        st.rerun()

    # Show the result of the most recent upload (it stays until the next one)
    if st.session_state.last_upload is not None:
        show_upload_result(st.session_state.last_upload)
    show_recent_uploads()


# "Bring your own key": a visitor can paste their own Anthropic API key to have Claude
# read any invoice live. Their key is used only in their browser session: it is never
# saved to the database, the history, the logs or a file, and "Forget my key" removes it.
def forget_key():
    st.session_state.own_key = ""


def own_key_section():
    temporary_tab = str(st.session_state.get("workspace", "")).startswith("t_")
    if GOOGLE_ACCOUNTS:
        privacy = ("Your key is never stored. Your invoices are saved privately to your account, "
                   "so they are still here next time you sign in.")
    elif temporary_tab:
        privacy = "Your key and your invoices are private to you, never stored, and gone when you close this tab."
    else:
        privacy = "Your key is never stored."
    st.info("**Use your own Anthropic API key.** Paste it below and Claude reads any invoice PDF. "
            "Charges go to your Anthropic account. " + privacy, icon=":material/key:")
    with st.container():
        key = st.text_input("Your Anthropic API key", type="password", key="own_key",
                            placeholder="sk-ant-...").strip()
        if not key:
            return
        if not key.startswith("sk-ant-"):
            st.warning("That doesn't look like an Anthropic API key (they start with sk-ant-).")
            return
        st.button("Forget my key", icon=":material/delete:", on_click=forget_key)
        uploaded = st.file_uploader("Invoice PDF (up to 10 MB)", type=["pdf"],
                                    key=f"own_uploader_{st.session_state.uploader_key}")
        if uploaded is not None and st.button("Read with Claude", type="primary", icon=":material/auto_awesome:"):
            with st.spinner("Claude is reading the invoice..."):
                st.session_state.last_upload = process_upload(uploaded.name, uploaded.getvalue(), api_key=key)
            st.session_state.uploader_key += 1
            st.rerun()


# The latest invoices and where they are now
def show_recent_uploads():
    recent = db.fetch_all(
        """SELECT i.invoice_id, i.invoice_number, i.total, i.status, i.uploaded_at, v.name AS vendor
           FROM invoices i LEFT JOIN vendors v ON v.vendor_id = i.vendor_id
           ORDER BY i.invoice_id DESC LIMIT 8"""
    )
    st.markdown("### Recent invoices")
    if not recent:
        st.caption("No invoices yet. Your first one will appear here.")
    else:
        with st.container(border=True, gap=None):
            for inv in recent:
                c1, c2, c3, c4, c5 = st.columns([2.6, 1.3, 1.2, 1, 1.2], vertical_alignment="center")
                c1.markdown(f"**{inv['vendor'] or 'Unknown vendor'}**")
                c2.markdown(f":gray[{inv['invoice_number'] or '(no number)'}]")
                c3.markdown(f":gray[{fmt_when(inv['uploaded_at'])}]")
                c4.markdown(money(inv["total"]))
                c5.markdown(status_badge(inv["status"]))


# Open the Review page on a given invoice
def go_to_review(invoice_id):
    st.session_state.review_target = invoice_id
    st.session_state.queue_version += 1
    st.switch_page(NAV_PAGES["Review"])


# Save the PDF, read the fields, run the checks and save the invoice.
#   file_name, pdf_bytes: the uploaded (or sample) PDF
# Returns a dict describing what happened, for show_upload_result() to display.
#   api_key: a visitor's own Anthropic key (public demo only), or None
def process_upload(file_name, pdf_bytes, api_key=None):
    # Demo mode without a visitor key: never call Claude. Use the saved answer if
    # this is a sample PDF, otherwise refuse politely (and save nothing).
    if not demo.live_ai_available() and not api_key:
        saved = demo.saved_answer_for(pdf_bytes)
        if saved is None:
            return {"file": file_name, "demo_refused": True}
        result = {"ok": True, "data": saved, "raw": None, "error": None}
    else:
        result = None

    # Save the file with a timestamp in front, so two files with the same
    # name never overwrite each other
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pdf_path = UPLOAD_DIR / f"{stamp}_{file_name}"
    pdf_path.write_bytes(pdf_bytes)

    # Live mode: Claude reads the PDF (with the visitor's key if they gave one)
    if result is None:
        result = extract_invoice(pdf_path, api_key=api_key)
        # With a visitor's key, an API problem (e.g. wrong key, no credit) saves nothing,
        # so the shared demo does not fill up with empty invoices
        if api_key and not result["ok"] and not result["raw"]:
            pdf_path.unlink(missing_ok=True)
            return {"file": file_name, "byok_error": result["error"]}

    # If extraction failed, save the invoice with empty fields. The checks will
    # then fail and mark it "Needs review", so a person can type the fields in.
    data = result["data"] if result["ok"] else {field: None for field in FIELDS}

    check_result = run_checks(data)
    status = status_from(check_result)
    invoice_id = db.save_invoice(data, check_result, status, pdf_path, pdf_data=pdf_bytes)
    apply_tds(invoice_id, data, check_result)   # suggested TDS and net payable

    return {
        "file": file_name, "ok": result["ok"], "error": result["error"], "raw": result["raw"],
        "invoice_id": invoice_id, "status": status, "data": data, "check_result": check_result,
    }


# Draw the outcome of one upload as a single card: what happened and what to do next
# One plain message whenever Claude can't read a file, whatever the cause (no credit,
# bad key, too busy, Anthropic down...). The real reason is tucked under "Technical details".
READ_FAILED_MESSAGE = "Claude couldn't read your file. Please try again later."


def show_read_failed(file_name, reason, raw_reply=None):
    st.warning(READ_FAILED_MESSAGE, icon=":material/warning:")
    with st.expander("Technical details"):
        st.markdown(f"**File:** {file_name}  \n**Reason:** {reason or 'unknown'}")
        if raw_reply:
            st.code(raw_reply)


def show_upload_result(upload):
    # A visitor's own key could not be used to read the file: nothing was saved
    if upload.get("byok_error"):
        with st.container(border=True):
            show_read_failed(upload["file"], upload["byok_error"])
        return
    # Demo mode refused a PDF that is not one of the samples
    if upload.get("demo_refused"):
        st.warning(f"**{upload['file']}** is not one of the sample invoices. This public demo does not call "
                   "Claude, so it can only read the samples. Pick one from **Try a sample invoice** above.",
                   icon=":material/lock:")
        return
    with st.container(border=True):
        if not upload["ok"]:
            # Saved with empty fields, so the fields can be typed in on the Review page
            show_read_failed(upload["file"], upload["error"], upload["raw"])
        else:
            check_result = upload["check_result"]
            vendor = check_result["vendor"]
            failed = [c for c in check_result["checks"] if not c["passed"]]
            left, right = st.columns([3, 1], vertical_alignment="center")
            left.html(f'<div class="if-title">{vendor["name"] if vendor else "Unknown vendor"}</div>'
                      f'<div class="if-sub">{upload["file"]} · invoice '
                      f'{upload["data"].get("invoice_number") or "(no number)"}</div>')
            right.html(f'<div class="if-amount">{money(upload["data"].get("total_amount"))}</div>')

            # Headline: ready, needs attention, or blocked
            if upload["status"] == "Blocked":
                st.error("**Blocked.** " + " ".join(c["message"] for c in failed))
            elif failed:
                st.warning(f"**Needs attention:** {len(failed)} problem(s). "
                           + " ".join(f"{c['name']}: {c['message']}." for c in failed))
            else:
                st.success("**All checks passed.** Ready to send for approval.")

            with st.expander("Details: all checks and the fields Claude read"):
                show_checks(check_result["checks"])
                st.json(upload["data"])

        if st.button("Go to review", type="primary", icon=":material/arrow_forward:", icon_position="right"):
            go_to_review(upload["invoice_id"])


# ---------- Review page ----------
# A work queue on top, then the selected invoice: what is wrong (with one-click fixes),
# the PDF next to the fields, and the actions at the bottom.

# Statuses that still need an AP decision
REVIEWABLE_STATUSES = ("Uploaded", "Needs review", "Blocked")

# Field labels, and which fields each check is about (to show problems next to the field)
FIELD_LABELS = {
    "vendor_name": "Vendor name", "pan": "PAN", "gstin": "GSTIN", "invoice_number": "Invoice number",
    "invoice_date": "Invoice date", "po_number": "PO number", "fee_amount": "Fee (before GST)",
    "cgst": "CGST", "sgst": "SGST", "igst": "IGST", "total_amount": "Total",
}
CHECK_FIELDS = {
    "Vendor match": ["vendor_name"], "PAN format": ["pan"], "GSTIN": ["gstin"],
    "GST type": ["cgst", "sgst", "igst"], "Maths": ["total_amount"],
    "Duplicate": ["invoice_number"], "PO match": ["po_number"],
}
# "Required fields" says which ones are missing in words; map those words back to fields
REQUIRED_WORDS = {"vendor name": "vendor_name", "invoice number": "invoice_number",
                  "invoice date": "invoice_date", "total": "total_amount"}


# For each field, the failed check message about it (if any)
def problems_by_field(failed):
    out = {}
    for c in failed:
        if c["name"] == "Required fields":
            for words, field in REQUIRED_WORDS.items():
                if words in c["message"].lower():
                    out[field] = "Missing on invoice"
        for field in CHECK_FIELDS.get(c["name"], []):
            out[field] = c["message"]
    return out


def review_page():
    page_header("Review invoices", "Work through the queue: check what Claude read, fix problems, send for approval.")
    show_flash()

    queue = db.fetch_all(
        """SELECT i.invoice_id, i.invoice_number, i.status, i.total, i.check_flags, v.name AS vendor
           FROM invoices i LEFT JOIN vendors v ON v.vendor_id = i.vendor_id
           WHERE i.status IN (?, ?, ?)
           ORDER BY CASE i.status WHEN 'Needs review' THEN 0 WHEN 'Uploaded' THEN 1 ELSE 2 END, i.invoice_id""",
        REVIEWABLE_STATUSES,
    )
    if not queue:
        empty_state(":material/inbox:", "Nothing to review", "No invoices are waiting in your queue.",
                    "Upload", "Upload an invoice")
        return

    # ----- The queue: one row per invoice, click a row to open it -----
    rows = []
    for inv in queue:
        failed = [c for c in json.loads(inv["check_flags"] or "[]") if not c["passed"]]
        rows.append({
            "Vendor": inv["vendor"] or "Unknown vendor",
            "Invoice no.": inv["invoice_number"] or "(no number)",
            "Total": money(inv["total"]),
            "Status": STATUS_LABEL.get(inv["status"], inv["status"]),
            "Problems": ", ".join(c["name"] for c in failed) or "None",
        })
    ids = [inv["invoice_id"] for inv in queue]
    target = st.session_state.review_target
    default_row = ids.index(target) if target in ids else 0
    st.markdown(f"**{len(queue)} in your queue** :gray[· problems first · click a row to open it]")
    event = st.dataframe(
        styled_table(rows), hide_index=True, width="stretch",
        height=min(38 + 35 * len(rows), 220),
        on_select="rerun", selection_mode="single-row",
        selection_default={"selection": {"rows": [default_row]}},
        key=f"review_queue_{st.session_state.queue_version}",
    )
    picked = event.selection.rows if event and event.selection.rows else [default_row]
    invoice_id = ids[min(picked[0], len(ids) - 1)]

    review_detail(db.get_invoice(invoice_id))


# Everything about the selected invoice
def review_detail(invoice):
    invoice_id = invoice["invoice_id"]
    status = invoice["status"]
    saved = json.loads(invoice["extracted_data"] or "{}")
    data = {field: saved.get(field) for field in FIELDS}
    original = json.loads(invoice["original_data"] or invoice["extracted_data"] or "{}")
    check_result = run_checks(data, exclude_id=invoice_id)
    failed = [c for c in check_result["checks"] if not c["passed"]]
    vendor = check_result["vendor"]
    # Widget keys include the upload time, so a demo reset never reuses old typed values
    k = f"_{invoice_id}_{invoice['uploaded_at']}"

    # ----- Header: who, how much, status, and what is wrong -----
    with st.container(border=True):
        left, right = st.columns([3, 1.2], vertical_alignment="center")
        left.html(
            f'<div class="if-title">{vendor["name"] if vendor else (data["vendor_name"] or "Unknown vendor")}</div>'
            f'<div class="if-sub">Invoice {data["invoice_number"] or "(no number)"} · dated '
            f'{fmt_date(data["invoice_date"])} · uploaded {fmt_when(invoice["uploaded_at"])}</div>')
        with right.container(horizontal_alignment="right", gap=None):
            st.html(f'<div class="if-amount">{money(data["total_amount"])}</div>')
            st.markdown(status_badge(status), width="content")

        if status == "Blocked":
            st.error("**Blocked: this is a duplicate.** " + " ".join(c["message"] for c in failed)
                     + " It cannot be paid. Reject it to close it.")
        elif failed:
            for c in failed:
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.warning(f"**{c['name']}:** {c['message']}", icon=":material/warning:", width="stretch")
                    # One-click fix: use the suggested PO
                    if c["name"] == "PO match" and check_result["po_suggestions"]:
                        best = check_result["po_suggestions"][0]
                        st.button(f"Use {best['po_number']}", type="primary", icon=":material/auto_fix_high:",
                                  key=f"use_po{k}", on_click=use_suggested_po,
                                  args=(invoice_id, data, best["po_number"], k),
                                  help=f"{best['description']}, {money(checks.po_balance(best))} left on this PO")
        else:
            st.success(f"**All {len(check_result['checks'])} checks passed.** Ready to send for approval.",
                       icon=":material/verified:")
        with st.expander(f"See all {len(check_result['checks'])} checks"):
            show_checks(check_result["checks"])

    # ----- PDF on the left (wider, so the whole page fits), fields on the right -----
    # The PDF page is about 600px wide at normal zoom, so the PDF column gets the bigger share
    left, right = st.columns([1.45, 1], gap="medium")
    with left:
        show_pdf(invoice, height=900)
    with right:
        edited, save_clicked, send_clicked = review_form(invoice, data, original, failed, check_result, k)
        # Reject sits apart from the main actions, and always asks why
        if st.button("Reject back to vendor…", icon=":material/block:", width="stretch", key=f"reject{k}"):
            reject_dialog(f"{vendor['name'] if vendor else 'Invoice'} · {data['invoice_number'] or ''}",
                          lambda reason: reject_invoice(invoice_id, reason))
        with st.expander("History of this invoice"):
            show_history(invoice_id)

    # ----- Handle the form buttons -----
    if save_clicked or send_clicked:
        result = run_checks(edited, exclude_id=invoice_id)
        if edited != data:
            db.update_invoice(invoice_id, edited, result, status_from(result))
        apply_tds(invoice_id, edited, result, None, "AP executive")
        if send_clicked and result["status"] == "Passed":
            routing.send_for_approval(invoice_id)
            roles = " → ".join(routing.approvers_for(edited["total_amount"] or 0))
            flash(f"Sent for approval: {roles}", ":material/send:")
            st.session_state.review_target = None
            st.session_state.queue_version += 1     # open the next invoice in the queue
        elif send_clicked:
            names = ", ".join(c["name"] for c in result["checks"] if not c["passed"])
            flash(f"Not sent. Still failing: {names}", ":material/error:")
            st.session_state.review_target = invoice_id
        else:
            flash(f"Saved. Status: {STATUS_LABEL.get(status_from(result), status_from(result))}")
            st.session_state.review_target = invoice_id
            st.session_state.queue_version += 1
        st.rerun()


# The editable fields, laid out in the same order as on an invoice.
# Returns (edited fields, save clicked, send clicked).
def review_form(invoice, data, original, failed, check_result, k):
    problems = problems_by_field(failed)

    # Put the saved values into the input boxes once (on first view of this invoice)
    for field in FIELDS:
        key = field + k
        if key not in st.session_state:
            value = data[field]
            if field == "invoice_date":
                value = _to_date(value)
            elif field in ("fee_amount", "cgst", "sgst", "igst", "total_amount"):
                value = float(value) if value is not None else None
            else:
                value = value or ""
            st.session_state[key] = value

    # A small note under a field: its problem (orange) or that a person changed it (blue)
    def note(field):
        if field in problems:
            st.markdown(f":orange[:material/warning: {problems[field]}]")
        elif str(data[field] or "") != str(original.get(field) or ""):
            st.markdown(f":blue-badge[edited] :gray[Claude read: {original.get(field) or 'nothing'}]")

    def text(field, label=None):
        value = st.text_input(label or FIELD_LABELS[field], key=field + k).strip()
        note(field)
        return value or None

    def number(field):
        value = st.number_input(FIELD_LABELS[field], min_value=0.0, step=1.0, format="%.2f",
                                value=None, key=field + k)
        note(field)
        return value

    with st.form(key=f"review{k}", border=True):
        st.markdown("**Invoice details** :gray[· read by Claude · changed fields are tagged]")
        edited = {"vendor_name": text("vendor_name")}
        c1, c2 = st.columns(2)
        with c1:
            edited["pan"] = text("pan")
        with c2:
            edited["gstin"] = text("gstin", "GSTIN (empty if unregistered)")
        c1, c2 = st.columns(2)
        with c1:
            edited["invoice_number"] = text("invoice_number")
        with c2:
            picked = st.date_input("Invoice date", value=None, format="DD/MM/YYYY", key="invoice_date" + k)
            note("invoice_date")
            edited["invoice_date"] = picked.isoformat() if picked else None
        edited["po_number"] = text("po_number")

        st.markdown("**Amounts**")
        # Two per row so amounts are never cut off: fee and total first, then the GST lines
        c1, c2 = st.columns(2)
        with c1:
            edited["fee_amount"] = number("fee_amount")
        with c2:
            edited["total_amount"] = number("total_amount")
        c1, c2, c3 = st.columns(3)
        with c1:
            edited["cgst"] = number("cgst")
        with c2:
            edited["sgst"] = number("sgst")
        with c3:
            edited["igst"] = number("igst")

        # What we will actually pay, after holding back TDS (on the fee only)
        suggestion = tax.suggest_for(data, check_result, exclude_id=invoice["invoice_id"])
        if suggestion["amount"] is not None:
            net = tax.net_payable(data["total_amount"], suggestion["amount"])
            st.html(f'<div class="if-pay">We pay the vendor <b>{money(net)}</b><br>'
                    f'<span class="if-sub">TDS held back {money(suggestion["amount"])} · {suggestion["reason"]}. '
                    f'Demo rates, confirm with a CA.</span></div>')
        else:
            st.warning(suggestion["reason"])

        b1, b2 = st.columns([1, 1.4])
        with b1:
            save_clicked = st.form_submit_button("Save changes", width="stretch", icon=":material/save:")
        with b2:
            send_clicked = st.form_submit_button(
                "Send for approval", type="primary", width="stretch", icon=":material/send:",
                disabled=(invoice["status"] == "Blocked"),
            )
    return edited, save_clicked, send_clicked


def _to_date(value):
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


# One-click fix: put the suggested PO on the invoice, save and re-check straight away
def use_suggested_po(invoice_id, data, po_number, k):
    fixed = {**data, "po_number": po_number}
    result = run_checks(fixed, exclude_id=invoice_id)
    db.update_invoice(invoice_id, fixed, result, status_from(result))
    apply_tds(invoice_id, fixed, result, None, "AP executive")
    st.session_state["po_number" + k] = po_number     # show it in the PO box too
    st.session_state.review_target = invoice_id
    st.session_state.queue_version += 1
    flash(f"{po_number} added. Status: {STATUS_LABEL.get(status_from(result), status_from(result))}")


def reject_invoice(invoice_id, reason):
    db.set_status(invoice_id, "Rejected", "Rejected back to vendor", "AP executive", reason)
    st.session_state.review_target = None
    st.session_state.queue_version += 1
    flash("Invoice rejected back to the vendor", ":material/block:")


# ---------- Approvals page ----------
# One compact card per invoice waiting for the signed-in approver, oldest first.
# Everything needed to decide is on the card; "Details" opens the PDF and history.

# A small coloured badge for how long an invoice has waited
def waiting_badge(item):
    wait = fmt_wait(item["hours_waiting"])
    if item["flag"] == "Escalated":
        return f":red-badge[:material/priority_high: Escalated · waiting {wait}]"
    if item["flag"] == "Reminder":
        return f":orange-badge[:material/schedule: Reminder · waiting {wait}]"
    return f":gray-badge[Waiting {wait}]"


def approvals_page():
    role = st.session_state.role
    waiting = routing.waiting_for(role)
    overdue = sum(1 for w in waiting if w["flag"])
    if waiting:
        subtitle = (f"{len(waiting)} waiting for you as {role}" + (f", {overdue} overdue" if overdue else "")
                    + ". Everything you need is on each card.")
    else:
        subtitle = f"Invoices waiting for you as {role} appear here."
    page_header("My approvals", subtitle)
    show_flash()

    if not waiting:
        empty_state(":material/inbox:", "Nothing to approve", "No invoices are waiting for you right now.")
        return
    for item in waiting:
        approval_card(role, item)


def approval_card(role, item):
    invoice_id = item["invoice_id"]
    steps = routing.steps_for(invoice_id)
    po_rows = db.fetch_all("SELECT * FROM purchase_orders WHERE po_number = ?", (item["po_number"],))
    net = item["net_payable"] if item["net_payable"] is not None else (item["total"] or 0)

    with st.container(border=True):
        left, right = st.columns([3, 1.3], vertical_alignment="top")
        with left:
            st.html(f'<div class="if-title">{item["vendor_name"] or "Unknown vendor"}</div>'
                    f'<div class="if-sub">Invoice {item["invoice_number"]} · dated {fmt_date(item["invoice_date"])}</div>')
            tags = [waiting_badge(item), f":blue-badge[Step {item['step_order']} of {len(steps)}]"]
            tags.append(f":green-badge[:material/check: {item['po_number']}]" if po_rows else ":orange-badge[No PO]")
            if is_msme(item["vendor_id"]):
                tags.append(":blue-badge[MSME]")
            if item["tds_overridden"]:
                tags.append(":gray-badge[TDS set by Finance]")
            st.markdown(" ".join(tags))
        with right:
            st.html(f'<div class="if-amount">{money(net)}</div>'
                    f'<div class="if-sub if-right">we pay · total {money(item["total"])} · TDS {money(item["tds_amount"])}</div>')

        # Actions: approve in one click; reject asks why; details on demand
        b1, b2, b3 = st.columns([1, 1, 1.4], vertical_alignment="center")
        if b1.button("Approve", type="primary", icon=":material/check:", width="stretch",
                     key=f"approve_{item['approval_id']}"):
            message = routing.decide(item["approval_id"], "Approved")
            # "Can't approve" / "already decided" get a warning icon instead of a tick
            refused = message.startswith("Can't") or "already decided" in message
            flash(message, ":material/warning:" if refused else ":material/check_circle:")
            st.rerun()
        if b2.button("Reject…", icon=":material/block:", width="stretch", key=f"reject_{item['approval_id']}"):
            reject_dialog(f"{item['vendor_name']} · {item['invoice_number']}",
                          lambda reason: flash(routing.decide(item["approval_id"], "Rejected", reason),
                                               ":material/block:"))
        details = b3.toggle("Details, PDF and history", key=f"details_{item['approval_id']}")

        if details:
            approval_details(role, item, steps, po_rows)


# The extra detail under an approval card
def approval_details(role, item, steps, po_rows):
    invoice_id = item["invoice_id"]
    st.divider()
    left, right = st.columns(2)
    with left:
        st.markdown(
            f"**Fee** {money(item['fee'])}  \n"
            f"**GST** {money((item['cgst'] or 0) + (item['sgst'] or 0) + (item['igst'] or 0))}  \n"
            f"**Total** {money(item['total'])}"
        )
    with right:
        if po_rows:
            po = po_rows[0]
            st.markdown(f"**PO** {po['po_number']}, {po['description']}  \n"
                        f":gray[{money(checks.po_balance(po))} left of {money(po['po_amount'])}]")
        msme = msme_text(item["vendor_id"], item["accepted_date"])
        if msme:
            st.markdown(msme)

    # The approval chain on one line: who has approved, who is next
    chain = []
    for step in steps:
        if step["decision"] == "Approved":
            chain.append(f":green[✔ {step['approver_role']}]")
        elif step["decision"] == "Rejected":
            chain.append(f":red[✘ {step['approver_role']}]")
        elif step["assigned_at"]:
            chain.append(f":violet[**{step['approver_role']} (you)**]" if step["approver_role"] == role
                         else f":violet[{step['approver_role']}]")
        else:
            chain.append(f":gray[{step['approver_role']}]")
    st.markdown("**Approval chain** " + "  →  ".join(chain))

    # Finance can change the suggested TDS before approving
    if role == "Finance lead":
        with st.form(key=f"tds_{item['approval_id']}", border=False):
            c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
            new_tds = c1.number_input("Adjust TDS (Finance)", min_value=0.0, step=100.0, format="%.2f",
                                      value=float(item["tds_amount"] or 0))
            if c2.form_submit_button("Save TDS", width="stretch"):
                db.save_tds(invoice_id, new_tds, tax.net_payable(item["total"], new_tds), True, "Finance lead",
                            f"Finance set TDS to {money(new_tds)}")
                flash(f"TDS set to {money(new_tds)}")
                st.rerun()

    show_pdf(item, height=700)
    with st.expander("History of this invoice"):
        show_history(invoice_id)


# ---------- Master data page ----------
# The vendor master and purchase orders, in plain words. Read-only here.
def master_data_page():
    page_header("Master data", "Vendors and purchase orders the checks compare against. Read-only in this demo.")

    vendors = db.fetch_all("SELECT * FROM vendors ORDER BY vendor_id")
    names = {v["vendor_id"]: v["name"] for v in vendors}
    st.markdown("### Vendors")
    st.dataframe(
        [
            {
                "Vendor": v["name"], "ID": v["vendor_id"], "Location": v["address"],
                "PAN": v["pan"] or "Not given", "GSTIN": v["gstin"] or "Not registered",
                "MSME": "Yes" if v["is_msme"] else "No",
                "Service": (v["service_type"] or "").capitalize(), "Entity": (v["entity_type"] or "").capitalize(),
            }
            for v in vendors
        ],
        hide_index=True, width="stretch",
    )

    st.markdown("### Purchase orders")
    st.caption("Left = PO amount minus billed minus fees on invoices still waiting for approval.")
    st.dataframe(
        [
            {
                "PO": po["po_number"], "Vendor": names.get(po["vendor_id"], po["vendor_id"]),
                "Description": po["description"], "PO amount": money(po["po_amount"]),
                "Billed": money(po["amount_billed"]), "Waiting for approval": money(po["committed"]),
                "Left": money(checks.po_balance(po)),
                "Used": round(100 * po["amount_billed"] / po["po_amount"]) if po["po_amount"] else 0,
                "Status": po["status"].capitalize(),
            }
            for po in sorted(routing.purchase_orders_with_commitments(), key=lambda p: p["po_number"])
        ],
        hide_index=True, width="stretch",
        column_config={"Used": st.column_config.ProgressColumn("Used", min_value=0, max_value=100, format="%d%%")},
    )


# ---------- Dashboard page ----------
# The Finance lead's overview: what needs action, what is stuck, what must be paid soon.

# Every status, in the order an invoice moves through them, with a plain explanation
STATUS_HELP = {
    "Needs review": "A check failed, AP must fix or reject it",
    "Uploaded": "All checks passed, waiting for AP to send it for approval",
    "Pending approval": "With the Manager, Finance lead or Director",
    "Ready to pay": "Fully approved",
    "Blocked": "Duplicate invoice, cannot be paid",
    "Rejected": "Sent back to the vendor",
}
ALL_STATUSES = list(STATUS_HELP)

# MSME rows with fewer days left than this are shown in red
MSME_WARNING_DAYS = 7


# KPI card buttons set the table filter (the pills below use the key "dash_filter")
def set_filter(status):
    st.session_state.dash_filter = status


def kpi_card(column, label, value, sub, filter_status=None):
    # height="stretch" makes all four cards the same height
    with column.container(border=True, height="stretch"):
        st.markdown(f":gray[{label}]")
        st.html(f'<div style="font-size:1.7rem;font-weight:700;line-height:1.2">{value}</div>'
                f'<div class="if-sub">{sub}</div>')
        if filter_status:
            st.button("Show these", type="tertiary", icon=":material/filter_list:",
                      key=f"kpi_{filter_status}", on_click=set_filter, args=(filter_status,))


def dashboard_page():
    page_header("Dashboard", "What needs action, what is stuck, and what must be paid soon.")
    show_flash()

    invoices = db.fetch_all(
        """SELECT i.*, v.name AS vendor_name, v.is_msme
           FROM invoices i LEFT JOIN vendors v ON v.vendor_id = i.vendor_id
           ORDER BY i.invoice_id"""
    )
    if not invoices:
        empty_state(":material/inbox:", "No invoices yet", "The AP executive adds invoices on the Upload page.")
        return

    for inv in invoices:
        due = tax.msme_due_date(inv["accepted_date"], inv["is_msme"])
        inv["msme_due"] = due
        inv["days_left"] = tax.days_left(due) if due else None

    # ----- Headline numbers (each one filters the table below) -----
    ready = [inv for inv in invoices if inv["status"] == "Ready to pay"]
    waiting = [inv for inv in invoices if inv["status"] == "Pending approval"]
    to_fix = [inv for inv in invoices if inv["status"] in ("Uploaded", "Needs review")]
    urgent = [inv for inv in invoices if inv["days_left"] is not None and inv["days_left"] < MSME_WARNING_DAYS
              and inv["status"] != "Rejected"]
    c1, c2, c3, c4 = st.columns(4)
    kpi_card(c1, "Ready to pay", money(sum(inv["net_payable"] or 0 for inv in ready)),
             f"{len(ready)} invoice(s), after TDS", "Ready to pay")
    kpi_card(c2, "Waiting for approval", len(waiting),
             f"{money(sum(inv['net_payable'] or 0 for inv in waiting))} in total", "Pending approval")
    kpi_card(c3, "With AP to fix or send", len(to_fix),
             f"{sum(1 for i in to_fix if i['status'] == 'Needs review')} with problems", "Needs review")
    kpi_card(c4, "MSME due within 7 days", len(urgent),
             "pay these first" if urgent else "nothing urgent")

    left, right = st.columns(2, gap="medium")

    # ----- Stuck in approval: who is sitting on what -----
    with left:
        st.markdown("### Stuck in approval")
        st.caption("Each invoice waiting for approval, who has it, and for how long. Oldest first.")
        stuck = []
        for inv in waiting:
            active = [s for s in routing.steps_for(inv["invoice_id"]) if s["assigned_at"] and not s["decision"]]
            if active:
                hours = routing.hours_since(active[0]["assigned_at"])
                stuck.append((hours, inv, active[0]["approver_role"]))
        stuck.sort(key=lambda x: -x[0])
        if not stuck:
            st.markdown(":gray[Nothing waiting for approval.]")
        # Only draw the box when there is something to put in it
        with (st.container(border=True, gap=None) if stuck else st.empty()):
            for hours, inv, who in stuck[:6]:
                flag = routing.flag_for(hours)
                colour = {"Escalated": "red", "Reminder": "orange"}.get(flag, "gray")
                a, b, c = st.columns([2.2, 1.2, 1.2], vertical_alignment="center")
                a.markdown(f"**{inv['vendor_name']}**  \n:gray[{money(inv['net_payable'])}]")
                b.markdown(f"with **{who}**")
                c.markdown(f":{colour}-badge[{fmt_wait(hours)}]")

    # ----- MSME payment deadlines -----
    with right:
        st.markdown("### MSME vendors to pay soon")
        st.caption("Small businesses (MSMEs) must be paid within 45 days of the Manager accepting the work.")
        msme = sorted([inv for inv in invoices if inv["msme_due"] and inv["status"] != "Rejected"],
                      key=lambda inv: inv["days_left"])
        if not msme:
            st.markdown(":gray[No MSME deadlines yet. The clock starts when the Manager approves.]")
        with (st.container(border=True, gap=None) if msme else st.empty()):
            for inv in msme[:6]:
                colour = "red" if inv["days_left"] < MSME_WARNING_DAYS else "green"
                a, b, c = st.columns([2.2, 1.2, 1.2], vertical_alignment="center")
                a.markdown(f"**{inv['vendor_name']}**  \n:gray[{money(inv['net_payable'])}]")
                b.markdown(f"pay by **{fmt_date(inv['msme_due'])}**")
                c.markdown(f":{colour}-badge[{inv['days_left']} days left]")

    # ----- All invoices, filtered with one click -----
    st.markdown("### All invoices")
    counts = {status: sum(1 for inv in invoices if inv["status"] == status) for status in ALL_STATUSES}
    st.session_state.setdefault("dash_filter", "All")
    chosen = st.pills(
        "Show", ["All"] + ALL_STATUSES, key="dash_filter",
        format_func=lambda s: f"All ({len(invoices)})" if s == "All"
        else f"{STATUS_LABEL.get(s, s)} ({counts[s]})",
        label_visibility="collapsed",
    )
    if chosen and chosen != "All":
        st.caption(STATUS_HELP[chosen])
    shown = [inv for inv in invoices if not chosen or chosen == "All" or inv["status"] == chosen]
    st.dataframe(
        styled_table([
            {
                "Vendor": inv["vendor_name"] or "Unknown",
                "Invoice no.": inv["invoice_number"],
                "Dated": fmt_date(inv["invoice_date"]),
                "Total": money(inv["total"]),
                "We pay": money(inv["net_payable"]),
                "Status": STATUS_LABEL.get(inv["status"], inv["status"]),
                "MSME pay by": fmt_date(inv["msme_due"]) if inv["msme_due"] else "",
            }
            for inv in shown
        ]),
        hide_index=True, width="stretch",
    )

    # ----- History of one invoice -----
    st.markdown("### Invoice history")
    by_id = {inv["invoice_id"]: inv for inv in invoices}
    invoice_id = st.selectbox(
        "Invoice", options=list(by_id),
        format_func=lambda i: f"{by_id[i]['vendor_name'] or 'Unknown vendor'} · "
                              f"{by_id[i]['invoice_number'] or '(no number)'} · {money(by_id[i]['total'])}",
    )
    with st.container(border=True):
        show_history(invoice_id)


# ---------- Sign-in screen ----------
# No real logins in this MVP (that is V2): you just pick who you are.
ROLE_INFO = {
    "AP executive": (":material/upload_file:", "Uploads vendor invoices, checks what Claude read and sends them for approval."),
    "Manager": (":material/how_to_reg:", "Approves every invoice first. Approval means the work was accepted."),
    "Finance lead": (":material/account_balance:", "Approves invoices of ₹50,000 and above and tracks payments."),
    "Director": (":material/workspace_premium:", "Approves invoices above ₹2,00,000."),
}


def sign_in_page():
    # No sidebar before signing in (hides the empty panel left over after "Sign out")
    st.html("""<style>[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
               [data-testid="stExpandSidebarButton"] {display: none;}</style>""")
    st.html(f"""
      <div class="if-hero">
        <img src="data:image/svg+xml;base64,{base64.b64encode((ASSETS / "icon.svg").read_bytes()).decode()}" width="60">
        <h1>Welcome to InvoiceFlow</h1>
        <p>Vendor invoices read by AI, checked against your POs and approved by the right people.</p>
      </div>""")

    st.markdown("**Who are you signing in as?**")
    columns = st.columns(len(ROLE_INFO))
    for column, (role, (icon, info)) in zip(columns, ROLE_INFO.items()):
        # "distribute" pushes the button to the bottom, so all four buttons line up
        with column, st.container(border=True, height="stretch", vertical_alignment="distribute"):
            st.markdown(f"**{icon} {role}**  \n:gray[{info}]")
            st.button("Continue", key=f"signin_{role}", on_click=sign_in, args=(role,),
                      type="primary", icon=":material/arrow_forward:", icon_position="right",
                      width="stretch")
    st.caption("Demo sign-in: no password needed. Each role sees only its own screens.")


def sign_in(role):
    st.session_state.role = role


def sign_out():
    st.session_state.role = None
    st.session_state.just_signed_out = True   # so the address bar goes back to /sign-in


# ---------- Menu: which pages each role sees ----------
NAV_PAGES = {
    "Upload": st.Page(upload_page, title="Upload", icon=":material/upload_file:", url_path="upload"),
    "Review": st.Page(review_page, title="Review", icon=":material/rule:", url_path="review"),
    "My approvals": st.Page(approvals_page, title="My approvals", icon=":material/task_alt:", url_path="approvals"),
    "Dashboard": st.Page(dashboard_page, title="Dashboard", icon=":material/space_dashboard:", url_path="dashboard"),
    "Master data": st.Page(master_data_page, title="Master data", icon=":material/database:", url_path="master-data"),
}
ROLE_PAGES = {
    "AP executive": ["Upload", "Review", "Master data"],
    "Manager": ["My approvals"],
    "Finance lead": ["Dashboard", "My approvals", "Master data"],
    "Director": ["My approvals"],
}


# A one-line "your work" summary in the sidebar, so each person sees their to-do count
def sidebar_summary(role):
    if role == "AP executive":
        rows = db.fetch_all("SELECT status FROM invoices WHERE status IN ('Uploaded', 'Needs review', 'Blocked')")
        problems = sum(1 for r in rows if r["status"] != "Uploaded")
        return f"{len(rows)} in your review queue" + (f" · {problems} with problems" if problems else "")
    waiting = routing.waiting_for(role)
    overdue = sum(1 for w in waiting if w["flag"])
    return f"{len(waiting)} waiting for you" + (f" · {overdue} overdue" if overdue else "")


# Demo tools: kept small and explained, at the bottom of the sidebar
def demo_tools():
    with st.expander("Demo tools", icon=":material/science:"):
        st.caption("Start over: deletes all uploaded invoices and approvals.")
        if st.button("Reset demo data", width="stretch"):
            db.reset_db()
            st.session_state.last_upload = None
            st.session_state.queue_version += 1
            st.success("Back to a fresh start.")
        st.caption("Pretend time has passed. Invoices waiting over 24h get a Reminder badge, over 48h "
                   "an Escalated badge, and MSME payment days left go down.")
        one_day, one_week = st.columns(2)
        skip = 24 if one_day.button("+1 day", width="stretch") else 0
        skip = 24 * 7 if one_week.button("+1 week", width="stretch") else skip
        if skip:
            waiting, msme = routing.advance_time(skip)
            if waiting == 0 and msme == 0:
                st.info("Nothing to age yet. Send an invoice for approval first.")
            else:
                label = "1 day" if skip == 24 else "1 week"
                parts = [f"{waiting} waiting for approval"] if waiting else []
                parts += [f"{msme} MSME deadline(s)"] if msme else []
                st.success(f"Skipped ahead {label}: " + " and ".join(parts) + " moved.")


# Not signed in yet: show only the sign-in screen
# (a one-page hidden menu, so no leftover menu from the last person shows up)
# Public app with Google accounts: sign in with Google first
def google_sign_in_page():
    st.html("""<style>[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
               [data-testid="stExpandSidebarButton"] {display: none;}</style>""")
    st.html(f"""
      <div class="if-hero">
        <img src="data:image/svg+xml;base64,{base64.b64encode((ASSETS / "icon.svg").read_bytes()).decode()}" width="60">
        <h1>Welcome to InvoiceFlow</h1>
        <p>Vendor invoices read by AI, checked against your POs and approved by the right people.</p>
      </div>""")
    _, centre, _ = st.columns([1, 1.2, 1])
    with centre, st.container(border=True, horizontal_alignment="center"):
        st.markdown("**Sign in to get your own private workspace.**  \n"
                    ":gray[Your invoices are saved to your account and only you can see them.]")
        st.button("Sign in with Google", type="primary", icon=":material/login:", width="stretch",
                  on_click=st.login, args=("google",))


if NEEDS_GOOGLE_SIGN_IN:
    pages = [st.Page(google_sign_in_page, title="Sign in", url_path="sign-in", default=True)] + [
        st.Page(lambda: google_sign_in_page(), title="Sign in", url_path=page.url_path) for page in NAV_PAGES.values()
    ]
    st.navigation(pages, position="hidden").run()
    st.stop()

if st.session_state.role is None:
    # Every page address (e.g. /review) also shows the sign-in screen, so refreshing the
    # browser never shows "Page not found"; after signing in you land back on that page.
    sign_in_pages = [st.Page(sign_in_page, title="Sign in", url_path="sign-in", default=True)] + [
        st.Page(lambda: sign_in_page(), title="Sign in", url_path=page.url_path) for page in NAV_PAGES.values()
    ]
    signed_out_nav = st.navigation(sign_in_pages, position="hidden")
    # Straight after "Sign out", move the address from e.g. /approvals back to /sign-in
    if st.session_state.pop("just_signed_out", False) and signed_out_nav.url_path != "sign-in":
        st.switch_page(sign_in_pages[0])
    signed_out_nav.run()
    st.stop()

role = st.session_state.role
st.logo(str(ASSETS / "logo.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))

# The menu shows only this role's pages; Streamlit draws it at the top of the sidebar
# A hidden /sign-in page sends you to your first page, so signing in from /sign-in
# never shows "Page not found".
first_page = NAV_PAGES[ROLE_PAGES[role][0]]
current = st.navigation(
    [NAV_PAGES[name] for name in ROLE_PAGES[role]]
    + [st.Page(lambda: st.switch_page(first_page), title="Sign in", url_path="sign-in", visibility="hidden")]
)

with st.sidebar:
    with st.container(border=True):
        st.markdown(f"{ROLE_INFO[role][0]} **{role}**  \n:gray[{sidebar_summary(role)}]")
        if GOOGLE_ACCOUNTS:
            st.button("Switch role", on_click=sign_out, icon=":material/swap_horiz:", width="stretch")
            st.caption(f":material/account_circle: {st.user.email}")
            st.button("Log out", on_click=st.logout, icon=":material/logout:", width="stretch")
        else:
            st.button("Sign out", on_click=sign_out, icon=":material/logout:", width="stretch")
    if str(st.session_state.get("workspace", "")).startswith("t_"):
        st.caption(":material/info: Demo version")
    demo_tools()

current.run()
