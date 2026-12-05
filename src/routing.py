# src/routing.py: who approves an invoice, in what order, and what happens after each decision.
#
# Rules (from CLAUDE.md):
#   Total under Rs 50,000              -> Manager
#   Rs 50,000 to Rs 2,00,000           -> Manager, Finance lead
#   Above Rs 2,00,000                  -> Manager, Finance lead, Director
#   - Each step becomes active only after the previous one approves
#   - Any rejection sets the invoice to Rejected
#   - Manager approval sets accepted_date (starts the MSME 45 day clock)
#   - When all steps approve: status Ready to pay, and the PO's amount_billed goes up by the fee
#   - Waiting over 24 hours: reminder flag. Over 48 hours: escalation flag (simulated, no emails)
#   - Every action is written to the audit log

from datetime import datetime, timedelta

from src import db

ROLES = ["Manager", "Finance lead", "Director"]

# Approval limits in rupees
MANAGER_ONLY_BELOW = 50_000
FINANCE_LEAD_UP_TO = 200_000

# How long a step may wait before we flag it
REMINDER_HOURS = 24
ESCALATION_HOURS = 48


# ---------- Pure rules (no database, easy to test) ----------

# Which roles must approve an invoice of this total, in order
def approvers_for(total):
    if total < MANAGER_ONLY_BELOW:
        return ["Manager"]
    if total <= FINANCE_LEAD_UP_TO:
        return ["Manager", "Finance lead"]
    return ["Manager", "Finance lead", "Director"]


# Turn "hours waiting" into a flag: None, "Reminder" or "Escalated"
def flag_for(hours_waiting):
    if hours_waiting >= ESCALATION_HOURS:
        return "Escalated"
    if hours_waiting >= REMINDER_HOURS:
        return "Reminder"
    return None


# Hours between a saved timestamp text (e.g. "2026-12-02 14:30:05") and now
def hours_since(timestamp_text):
    then = datetime.strptime(timestamp_text, "%Y-%m-%d %H:%M:%S")
    return (datetime.now() - then).total_seconds() / 3600


# ---------- Database actions ----------

# Called when the AP executive confirms an invoice on the Review page.
# Creates one approval row per required role. Only step 1 is "assigned" (active) now;
# later steps get their assigned_at time when the step before them approves.
def send_for_approval(invoice_id):
    invoice = db.get_invoice(invoice_id)
    roles = approvers_for(invoice["total"] or 0)
    now = db.now_text()
    with db.get_connection() as conn:
        # Clear any old steps first, in case this invoice was sent before
        conn.execute("DELETE FROM approvals WHERE invoice_id = ?", (invoice_id,))
        for order, role in enumerate(roles, start=1):
            conn.execute(
                """INSERT INTO approvals (invoice_id, approver_role, step_order, assigned_at)
                   VALUES (?, ?, ?, ?)""",
                (invoice_id, role, order, now if order == 1 else None),
            )
        conn.execute("UPDATE invoices SET status = 'Pending approval' WHERE invoice_id = ?", (invoice_id,))
        db.log_action(conn, invoice_id, "Confirmed and sent for approval", "AP executive",
                      "Approvers: " + ", ".join(roles))


# All approval steps for one invoice, in order (for showing the approval chain)
def steps_for(invoice_id):
    return db.fetch_all(
        "SELECT * FROM approvals WHERE invoice_id = ? ORDER BY step_order", (invoice_id,)
    )


# Invoices currently waiting for this role: the step is active (assigned) and undecided
def waiting_for(role):
    rows = db.fetch_all(
        """SELECT a.approval_id, a.assigned_at, a.step_order, i.*, v.name AS vendor_name
           FROM approvals a
           JOIN invoices i ON i.invoice_id = a.invoice_id
           LEFT JOIN vendors v ON v.vendor_id = i.vendor_id
           WHERE a.approver_role = ? AND a.decision IS NULL AND a.assigned_at IS NOT NULL
             AND i.status = 'Pending approval'
           ORDER BY a.assigned_at""",
        (role,),
    )
    # Add how long each one has waited, and its flag
    for row in rows:
        row["hours_waiting"] = hours_since(row["assigned_at"])
        row["flag"] = flag_for(row["hours_waiting"])
    return rows


# Record an approver's decision and move the invoice along.
#   decision: "Approved" or "Rejected"
# Returns a short text describing what happened, for the page to show.
def decide(approval_id, decision, comment=""):
    now = db.now_text()
    with db.get_connection() as conn:
        step = dict(conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone())
        invoice_id, role = step["invoice_id"], step["approver_role"]

        # Save the decision on this step
        conn.execute(
            "UPDATE approvals SET decision = ?, comment = ?, decided_at = ? WHERE approval_id = ?",
            (decision, comment, now, approval_id),
        )
        db.log_action(conn, invoice_id, f"{decision} by {role}", role, comment)

        # Any rejection ends the process
        if decision == "Rejected":
            conn.execute("UPDATE invoices SET status = 'Rejected' WHERE invoice_id = ?", (invoice_id,))
            return f"Invoice #{invoice_id} rejected."

        # Manager approval means the work is accepted: this starts the MSME payment clock
        if role == "Manager":
            conn.execute("UPDATE invoices SET accepted_date = ? WHERE invoice_id = ?", (now[:10], invoice_id))
            db.log_action(conn, invoice_id, "Work accepted", role, f"Accepted date set to {now[:10]}")

        # Is there a next step? If so, activate it now
        next_step = conn.execute(
            "SELECT * FROM approvals WHERE invoice_id = ? AND step_order = ?",
            (invoice_id, step["step_order"] + 1),
        ).fetchone()
        if next_step:
            conn.execute("UPDATE approvals SET assigned_at = ? WHERE approval_id = ?", (now, next_step["approval_id"]))
            return f"Invoice #{invoice_id} approved. Now waiting for {next_step['approver_role']}."

        # Last step approved: ready to pay, and bill the fee against the PO
        invoice = dict(conn.execute("SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)).fetchone())
        conn.execute("UPDATE invoices SET status = 'Ready to pay' WHERE invoice_id = ?", (invoice_id,))
        conn.execute(
            "UPDATE purchase_orders SET amount_billed = amount_billed + ? WHERE po_number = ?",
            (invoice["fee"] or 0, invoice["po_number"]),
        )
        db.log_action(conn, invoice_id, "All approvals complete", "System",
                      f"Status: Ready to pay. PO {invoice['po_number']} billed +{invoice['fee']:.0f}")
        return f"Invoice #{invoice_id} fully approved and Ready to pay."


# Demo control: pretend time has passed. Two clocks move back by the same amount:
#   1. Approval steps still waiting -> their assigned_at, so Reminder / Escalated flags appear
#   2. Accepted MSME work           -> its accepted_date, so "MSME days left" goes down
# Returns (number of invoices waiting for approval, number of MSME clocks moved).
def advance_time(hours=24):
    hours = int(hours)
    days = hours // 24
    with db.get_connection() as conn:
        # 1. Approval steps still waiting: move assigned_at back (date maths done in Python,
        #    so it works the same in SQLite and Postgres)
        waiting = conn.execute(
            "SELECT approval_id, invoice_id, assigned_at FROM approvals "
            "WHERE decision IS NULL AND assigned_at IS NOT NULL"
        ).fetchall()
        for row in waiting:
            earlier = datetime.strptime(row["assigned_at"], "%Y-%m-%d %H:%M:%S") - timedelta(hours=hours)
            conn.execute("UPDATE approvals SET assigned_at = ? WHERE approval_id = ?",
                         (earlier.strftime("%Y-%m-%d %H:%M:%S"), row["approval_id"]))

        # 2. MSME clocks: accepted invoices from MSME vendors that are not rejected
        msme = conn.execute(
            """SELECT i.invoice_id, i.accepted_date FROM invoices i JOIN vendors v ON v.vendor_id = i.vendor_id
               WHERE v.is_msme = 1 AND i.accepted_date IS NOT NULL AND i.status != 'Rejected'"""
        ).fetchall() if days else []
        for row in msme:
            earlier = datetime.strptime(row["accepted_date"], "%Y-%m-%d") - timedelta(days=days)
            conn.execute("UPDATE invoices SET accepted_date = ? WHERE invoice_id = ?",
                         (earlier.strftime("%Y-%m-%d"), row["invoice_id"]))

        # One history line per invoice that was affected
        label = f"{days} day{'s' if days != 1 else ''}" if days else f"{hours}h"
        for invoice_id in {r["invoice_id"] for r in waiting} | {r["invoice_id"] for r in msme}:
            db.log_action(conn, invoice_id, f"Demo: skipped ahead {label}", "Demo control")
        waiting_invoices = {r["invoice_id"] for r in waiting}
    return len(waiting_invoices), len(msme)
