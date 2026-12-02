# app.py: the entry point for InvoiceFlow.
# Run it with:  streamlit run app.py
# The sidebar lets you switch between pages. Each page is a plain function below.

import json
from datetime import datetime
from pathlib import Path

import streamlit as st

from src import checks, db, routing
from src.extract import FIELDS, extract_invoice

# Set the browser tab title and use the full page width
st.set_page_config(page_title="InvoiceFlow", layout="wide")

# Make sure the database and tables exist (loads sample data on first run)
db.init_db()

# Folder where uploaded PDFs are saved, so the Review page can show them
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

# Streamlit reruns this whole file on every click, so normal variables are forgotten.
# st.session_state is a small memory that survives those reruns.
#   uploader_key:  changing it gives the upload box a new identity, which empties it
#   last_upload:   the result of the most recent upload, so it stays on screen
#   review_flash:  a message to show once on the Review page after an action
st.session_state.setdefault("uploader_key", 0)
st.session_state.setdefault("last_upload", None)
st.session_state.setdefault("review_flash", None)
st.session_state.setdefault("approvals_flash", None)


# ---------- Shared helpers ----------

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
        purchase_orders=db.fetch_all("SELECT * FROM purchase_orders"),
        existing_invoices=existing,
    )


# Turn the checks' overall result into the status we save.
# "Passed" is saved as "Uploaded": ready for the AP executive to confirm.
def status_from(check_result):
    return "Uploaded" if check_result["status"] == "Passed" else check_result["status"]


# Show a list of check results: green tick if passed, red cross if failed
def show_checks(check_list):
    for c in check_list:
        if c["passed"]:
            st.markdown(f":green[✔ **{c['name']}**]: {c['message']}")
        else:
            st.markdown(f":red[✘ **{c['name']}**]: {c['message']}")


# Show the invoice PDF, or a warning if the file is gone
def show_pdf(pdf_path_text):
    pdf_path = Path(pdf_path_text or "")
    if pdf_path.is_file():
        st.pdf(pdf_path, height=800)
    else:
        st.warning("PDF file not found. It may have been deleted from the uploads folder.")


# Show the full audit log for one invoice, oldest first
def show_audit_log(invoice_id):
    rows = db.fetch_all(
        "SELECT timestamp, actor, action, details FROM audit_log WHERE invoice_id = ? ORDER BY log_id",
        (invoice_id,),
    )
    st.dataframe(rows, hide_index=True, width="stretch")


# Show a status in a coloured box that matches it
def show_status(text, status):
    if status in ("Blocked", "Rejected"):
        st.error(text)
    elif status == "Needs review":
        st.warning(text)
    else:
        st.success(text)


# ---------- Upload page ----------
# The AP executive uploads a PDF, we save it, send it to Claude, run the checks
# and save the invoice. Then the upload box clears for the next file.
def upload_page():
    st.title("Upload invoice")
    st.write("Upload a vendor invoice PDF. Claude will read it and pull out the key fields.")

    uploaded = st.file_uploader(
        "Invoice PDF", type=["pdf"], key=f"uploader_{st.session_state.uploader_key}"
    )

    # Only call Claude when the button is clicked (each call costs a little money)
    if uploaded is not None and st.button("Extract fields", type="primary"):
        with st.spinner("Claude is reading the invoice..."):
            st.session_state.last_upload = process_upload(uploaded)
        # Empty the upload box by giving it a new key, then redraw the page
        st.session_state.uploader_key += 1
        st.rerun()

    # Show the result of the most recent upload (it stays until the next one)
    if st.session_state.last_upload is not None:
        st.divider()
        show_upload_result(st.session_state.last_upload)


# Save the PDF, extract the fields, run the checks and save the invoice.
# Returns a dict describing what happened, for show_upload_result() to display.
def process_upload(uploaded):
    # Save the file with a timestamp in front, so two files with the same
    # name never overwrite each other
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pdf_path = UPLOAD_DIR / f"{stamp}_{uploaded.name}"
    pdf_path.write_bytes(uploaded.getvalue())

    result = extract_invoice(pdf_path)

    # If extraction failed, save the invoice with empty fields. The checks will
    # then fail and mark it "Needs review", so a person can type the fields in
    # on the Review page.
    data = result["data"] if result["ok"] else {field: None for field in FIELDS}

    check_result = run_checks(data)
    status = status_from(check_result)
    invoice_id = db.save_invoice(data, check_result, status, pdf_path)

    return {
        "file": uploaded.name,
        "ok": result["ok"],
        "error": result["error"],
        "raw": result["raw"],
        "invoice_id": invoice_id,
        "status": status,
        "data": data,
        "check_result": check_result,
    }


# Draw the outcome of one upload: status, vendor, each check, and the raw fields
def show_upload_result(upload):
    st.subheader(f"Result: {upload['file']}")

    # Extraction failure: explain, and show what Claude replied
    if not upload["ok"]:
        st.error(f"Extraction failed: {upload['error']}")
        st.write(f"Saved as invoice ID {upload['invoice_id']} with status **Needs review**. "
                 "Open it on the Review page to enter the fields by hand. Raw reply from Claude:")
        st.code(upload["raw"] or "(no reply)")
        return

    check_result = upload["check_result"]
    show_status(f"Invoice saved (ID {upload['invoice_id']}). Status: **{upload['status']}**", upload["status"])

    # Show who the vendor is, and label unregistered vendors
    vendor = check_result["vendor"]
    if vendor:
        label = " (unregistered, no GST)" if check_result["unregistered"] else ""
        st.write(f"**Vendor:** {vendor['name']}{label}")

    st.markdown("**Checks**")
    show_checks(check_result["checks"])

    # The raw extracted fields, collapsed so they do not clutter the page
    with st.expander("Extracted fields (from Claude)"):
        st.json(upload["data"])

    st.info("Next: open this invoice on the **Review** page to check and confirm it.")


# ---------- Review page ----------
# The AP executive compares the PDF with the extracted fields, fixes mistakes,
# then confirms (sends for approval) or rejects the invoice back to the vendor.

# Statuses that still need an AP decision
REVIEWABLE_STATUSES = ("Uploaded", "Needs review", "Blocked")


def review_page():
    st.title("Review invoice")

    # Show the message left by the last action (e.g. "sent for approval"), once
    if st.session_state.review_flash:
        kind, text = st.session_state.review_flash
        getattr(st, kind)(text)   # calls st.success(text) or st.error(text) etc.
        st.session_state.review_flash = None

    # List the invoices waiting for review, with the vendor name for easy picking
    waiting = db.fetch_all(
        """SELECT i.invoice_id, i.invoice_number, i.status, v.name AS vendor
           FROM invoices i LEFT JOIN vendors v ON v.vendor_id = i.vendor_id
           WHERE i.status IN (?, ?, ?)
           ORDER BY i.invoice_id""",
        REVIEWABLE_STATUSES,
    )
    if not waiting:
        st.info("No invoices waiting for review. Upload one on the Upload page.")
        return

    labels = {
        inv["invoice_id"]: f"#{inv['invoice_id']}  ·  {inv['vendor'] or 'Unknown vendor'}  ·  "
                           f"{inv['invoice_number'] or '(no number)'}  ·  {inv['status']}"
        for inv in waiting
    }
    invoice_id = st.selectbox("Pick an invoice", options=list(labels), format_func=labels.get)
    invoice = db.get_invoice(invoice_id)

    # The fields as last saved; fill in any missing keys so the form always has all of them
    saved = json.loads(invoice["extracted_data"] or "{}")
    data = {field: saved.get(field) for field in FIELDS}

    # Two columns: the PDF on the left, the editable fields on the right
    left, right = st.columns(2, gap="large")
    with left:
        show_pdf(invoice["pdf_path"])
    with right:
        review_form(invoice, data)


# Text box helper: shows "" for a missing value, and turns "" back into None
def _text(label, value, key):
    entered = st.text_input(label, value=value or "", key=key).strip()
    return entered or None


# Number box helper: an empty box means "not on the invoice" (None).
# Streamlit needs every number here to be a decimal (float), but Claude returns
# whole amounts like 120000 as integers, so we convert before showing them.
def _number(label, value, key):
    value = float(value) if value is not None else None
    return st.number_input(label, value=value, min_value=0.0, step=1.0, format="%.2f", key=key)


# The right-hand side of the Review page: status, editable fields, checks, PO, actions
def review_form(invoice, data):
    invoice_id = invoice["invoice_id"]
    status = invoice["status"]
    show_status(f"Status: **{status}**", status)

    # Run the checks on the saved fields so we can show the matched PO and any suggestions
    check_result = run_checks(data, exclude_id=invoice_id)

    # A form groups the inputs, so typing does not rerun the page until a button is clicked.
    # Keys include the invoice ID so each invoice gets its own fresh set of boxes.
    with st.form(key=f"review_{invoice_id}"):
        k = f"_{invoice_id}"
        edited = {
            "vendor_name": _text("Vendor name", data["vendor_name"], "vendor_name" + k),
            "pan": _text("PAN", data["pan"], "pan" + k),
            "gstin": _text("GSTIN (leave empty if unregistered)", data["gstin"], "gstin" + k),
            "invoice_number": _text("Invoice number", data["invoice_number"], "invoice_number" + k),
            "invoice_date": _text("Invoice date (YYYY-MM-DD)", data["invoice_date"], "invoice_date" + k),
            "po_number": _text("PO number", data["po_number"], "po_number" + k),
            "fee_amount": _number("Fee (before GST)", data["fee_amount"], "fee_amount" + k),
        }
        # GST on one row with three columns
        c1, c2, c3 = st.columns(3)
        with c1:
            edited["cgst"] = _number("CGST", data["cgst"], "cgst" + k)
        with c2:
            edited["sgst"] = _number("SGST", data["sgst"], "sgst" + k)
        with c3:
            edited["igst"] = _number("IGST", data["igst"], "igst" + k)
        edited["total_amount"] = _number("Total", data["total_amount"], "total_amount" + k)

        # Check results for the saved values. Edits are checked when you click a button.
        st.markdown("**Checks**")
        show_checks(check_result["checks"])

        # Matched PO details, or suggested POs when the PO number is missing
        po = check_result["matched_po"]
        if po:
            st.markdown(
                f"**Matched PO:** {po['po_number']}, {po['description']}. "
                f"PO {checks.rupees(po['po_amount'])}, billed {checks.rupees(po['amount_billed'])}, "
                f"balance {checks.rupees(checks.po_balance(po))}"
            )
        elif check_result["po_suggestions"]:
            best = check_result["po_suggestions"][0]
            st.markdown(
                f"**Suggested PO:** {best['po_number']}, {best['description']} "
                f"(balance {checks.rupees(checks.po_balance(best))}). Type it in the PO number box to use it."
            )

        st.caption("TDS suggestion and net payable will appear here in Step 7.")

        st.divider()
        reject_comment = st.text_input("Reason (needed to reject)", key="reject_comment" + k)

        b1, b2, b3 = st.columns(3)
        with b1:
            save_clicked = st.form_submit_button("Save and re-check")
        with b2:
            # A blocked duplicate cannot be sent for approval
            confirm_clicked = st.form_submit_button(
                "Confirm and send for approval", type="primary", disabled=(status == "Blocked")
            )
        with b3:
            reject_clicked = st.form_submit_button("Reject back to vendor")

    # ----- Handle the button that was clicked -----

    # Save and re-check: store the edits and run all checks again
    if save_clicked:
        result = run_checks(edited, exclude_id=invoice_id)
        new_status = status_from(result)
        db.update_invoice(invoice_id, edited, result, new_status)
        st.session_state.review_flash = ("info", f"Saved. Status is now **{new_status}**.")
        st.rerun()

    # Confirm: save any edits, re-check, and send for approval only if every check passes
    if confirm_clicked:
        result = run_checks(edited, exclude_id=invoice_id)
        if edited != data:
            db.update_invoice(invoice_id, edited, result, status_from(result))
        if result["status"] == "Passed":
            # Creates the approval steps (Manager, then Finance lead, ...) based on the total
            routing.send_for_approval(invoice_id)
            roles = ", ".join(routing.approvers_for(edited["total_amount"] or 0))
            st.session_state.review_flash = ("success", f"Invoice #{invoice_id} sent for approval to: {roles}.")
        else:
            failed = ", ".join(c["name"] for c in result["checks"] if not c["passed"])
            st.session_state.review_flash = ("error", f"Not sent. These checks still fail: {failed}.")
        st.rerun()

    # Reject: needs a reason, which goes into the audit log
    if reject_clicked:
        if not reject_comment.strip():
            st.error("Please type a reason before rejecting.")
        else:
            db.set_status(invoice_id, "Rejected", "Rejected back to vendor", "AP executive", reject_comment.strip())
            st.session_state.review_flash = ("warning", f"Invoice #{invoice_id} rejected back to vendor.")
            st.rerun()


# ---------- Approvals page ----------
# An approver picks their role and sees the invoices waiting for them.
# They look at the PDF and summary, then approve or reject with a comment.

# A short coloured label for the reminder / escalation flag
def flag_label(flag):
    if flag == "Escalated":
        return ":red[**Escalated (over 48h)**]"
    if flag == "Reminder":
        return ":orange[**Reminder (over 24h)**]"
    return ""


def approvals_page():
    st.title("Approvals")

    # Show the message left by the last decision, once
    if st.session_state.approvals_flash:
        st.success(st.session_state.approvals_flash)
        st.session_state.approvals_flash = None

    # There are no logins in this MVP, so the approver picks their role here
    role = st.selectbox("I am the", routing.ROLES)
    waiting = routing.waiting_for(role)

    if not waiting:
        st.info(f"Nothing waiting for the {role}.")
        return

    # Overview table: every invoice waiting for this role, oldest first
    st.write(f"**{len(waiting)} invoice(s) waiting for the {role}**")
    st.dataframe(
        [
            {
                "Invoice": f"#{w['invoice_id']}",
                "Vendor": w["vendor_name"],
                "Invoice no.": w["invoice_number"],
                "Total": checks.rupees(w["total"] or 0),
                "Waiting": f"{w['hours_waiting']:.0f}h",
                "Flag": w["flag"] or "",
            }
            for w in waiting
        ],
        hide_index=True,
        width="stretch",
    )

    # Pick one invoice to look at in detail
    by_id = {w["invoice_id"]: w for w in waiting}
    invoice_id = st.selectbox(
        "Open invoice",
        options=list(by_id),
        format_func=lambda i: f"#{i}  ·  {by_id[i]['vendor_name']}  ·  {checks.rupees(by_id[i]['total'] or 0)}",
    )
    item = by_id[invoice_id]

    left, right = st.columns(2, gap="large")
    with left:
        show_pdf(item["pdf_path"])
    with right:
        approval_panel(role, item)


# Right-hand side of the Approvals page: summary, PO, approval chain, decision buttons
def approval_panel(role, item):
    invoice_id = item["invoice_id"]
    st.subheader(f"Invoice #{invoice_id}: {item['vendor_name']}")

    # How long this has waited for this role, with a flag if overdue
    st.markdown(f"Waiting for you: **{item['hours_waiting']:.0f} hours** {flag_label(item['flag'])}")

    # Summary of the amounts (read only here; edits happen on the Review page)
    st.markdown(
        f"- **Invoice no.:** {item['invoice_number']}  \n"
        f"- **Date:** {item['invoice_date']}  \n"
        f"- **Fee:** {checks.rupees(item['fee'] or 0)}  \n"
        f"- **GST:** CGST {checks.rupees(item['cgst'] or 0)}, SGST {checks.rupees(item['sgst'] or 0)}, "
        f"IGST {checks.rupees(item['igst'] or 0)}  \n"
        f"- **Total:** {checks.rupees(item['total'] or 0)}"
    )

    # PO match: the PO this invoice bills against, and its balance
    po_rows = db.fetch_all("SELECT * FROM purchase_orders WHERE po_number = ?", (item["po_number"],))
    if po_rows:
        po = po_rows[0]
        st.markdown(
            f"**PO match:** :green[✔] {po['po_number']}, {po['description']}. "
            f"Balance {checks.rupees(checks.po_balance(po))} covers fee {checks.rupees(item['fee'] or 0)}."
        )

    st.caption("TDS and net payable will appear here in Step 7.")

    # The approval chain: who has approved, who is next
    st.markdown("**Approval chain**")
    for step in routing.steps_for(invoice_id):
        if step["decision"] == "Approved":
            icon = ":green[✔ Approved]"
        elif step["decision"] == "Rejected":
            icon = ":red[✘ Rejected]"
        elif step["assigned_at"]:
            icon = ":orange[⏳ Waiting]"
        else:
            icon = "· Not started"
        st.markdown(f"{step['step_order']}. {step['approver_role']}: {icon}")

    # Decision form: comment is optional to approve, required to reject
    with st.form(key=f"decide_{item['approval_id']}"):
        comment = st.text_input("Comment (needed to reject)")
        b1, b2 = st.columns(2)
        with b1:
            approve_clicked = st.form_submit_button("Approve", type="primary")
        with b2:
            reject_clicked = st.form_submit_button("Reject")

    if approve_clicked:
        st.session_state.approvals_flash = routing.decide(item["approval_id"], "Approved", comment.strip())
        st.rerun()
    if reject_clicked:
        if not comment.strip():
            st.error("Please type a reason before rejecting.")
        else:
            st.session_state.approvals_flash = routing.decide(item["approval_id"], "Rejected", comment.strip())
            st.rerun()

    # Full history of this invoice
    with st.expander("Audit log"):
        show_audit_log(invoice_id)


# ---------- Master data page ----------
# Shows the vendor master and purchase orders stored in the database.
def master_data_page():
    st.title("Master data")

    st.subheader("Vendors")
    st.dataframe(db.fetch_all("SELECT * FROM vendors"), hide_index=True)

    # Purchase orders, with a calculated "balance" column (what is left to bill)
    st.subheader("Purchase orders")
    st.dataframe(
        db.fetch_all(
            "SELECT *, po_amount - amount_billed AS balance FROM purchase_orders"
        ),
        hide_index=True,
    )

    # Saved invoices (a temporary view until the Dashboard in Step 8)
    st.subheader("Saved invoices")
    st.dataframe(
        db.fetch_all(
            "SELECT invoice_id, vendor_id, invoice_number, po_number, total, status, uploaded_at FROM invoices"
        ),
        hide_index=True,
    )


# ---------- Sidebar: navigation and demo controls ----------
# Map each menu label to the function that draws that page
PAGES = {
    "Upload": upload_page,
    "Review": review_page,
    "Approvals": approvals_page,
    "Master data": master_data_page,
}

with st.sidebar:
    st.header("InvoiceFlow")
    choice = st.radio("Go to", list(PAGES.keys()))

    st.divider()
    st.subheader("Demo controls")
    # Reset wipes invoices and history and reloads vendors and POs from the CSVs
    if st.button("Reset demo data"):
        db.reset_db()
        st.session_state.last_upload = None  # clear the old result too
        st.success("Database reset to sample data.")

    # Pretend a day has passed, so reminder (24h) and escalation (48h) flags show up
    if st.button("Advance time 24h"):
        count = routing.advance_time(24)
        st.success(f"Moved {count} waiting invoice(s) 24 hours forward.")

# Draw the page the user picked
PAGES[choice]()
