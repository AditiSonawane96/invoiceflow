# src/db.py: everything to do with the SQLite database.
#
# What this file does:
#   1. Opens a connection to the database file (invoiceflow.db)
#   2. Creates the 5 tables if they do not exist yet
#   3. Loads vendors and purchase orders from the sample CSV files
#   4. Offers a "reset" that wipes everything and reloads the samples (for demos)
#
# You can also reset from the terminal with:  python -m src.db

import csv
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

# Work out file locations relative to this file, so the code works
# no matter which folder you run it from.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# INVOICEFLOW_DB lets tests use a separate throwaway database instead of the real one
DB_PATH = Path(os.environ.get("INVOICEFLOW_DB", PROJECT_ROOT / "invoiceflow.db"))
SAMPLE_DIR = PROJECT_ROOT / "sample_data"


# Private workspaces (public demo): each visitor gets their own database file.
# The app gives us a small function that returns the current visitor's file
# (it reads their session). If there is none, everyone uses DB_PATH as normal.
_path_resolver = None


def set_path_resolver(function):
    global _path_resolver
    _path_resolver = function


def current_db_path():
    path = _path_resolver() if _path_resolver else None
    return Path(path) if path else DB_PATH


# Open a connection to the database.
# row_factory = sqlite3.Row lets us read columns by name, like row["name"],
# instead of by position, like row[1].
def get_connection():
    conn = sqlite3.connect(current_db_path())
    conn.row_factory = sqlite3.Row
    # SQLite does not enforce foreign keys unless we switch them on
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# The SQL that defines our 5 tables.
# "IF NOT EXISTS" means running this twice is safe: it skips tables already there.
# Money is stored as REAL (decimal numbers). Dates are stored as text, e.g. "2026-12-02".
CREATE_TABLES_SQL = """
-- Vendor master: who we pay, their tax IDs and how TDS applies to them
CREATE TABLE IF NOT EXISTS vendors (
    vendor_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    address       TEXT,
    pan           TEXT,
    gstin         TEXT,
    is_msme       INTEGER NOT NULL DEFAULT 0,   -- 1 = yes, 0 = no
    service_type  TEXT,                         -- professional or contract
    entity_type   TEXT                          -- company, firm or individual
);

-- Purchase orders: how much we agreed to spend with a vendor, and how much is billed so far
CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number      TEXT PRIMARY KEY,
    vendor_id      TEXT NOT NULL REFERENCES vendors(vendor_id),
    description    TEXT,
    po_amount      REAL NOT NULL,
    amount_billed  REAL NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'open'
);

-- Invoices: one row per uploaded invoice, with extracted fields and check results
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id       TEXT REFERENCES vendors(vendor_id),
    invoice_number  TEXT,
    invoice_date    TEXT,
    po_number       TEXT,
    fee             REAL,
    cgst            REAL DEFAULT 0,
    sgst            REAL DEFAULT 0,
    igst            REAL DEFAULT 0,
    total           REAL,
    tds_amount      REAL,
    net_payable     REAL,
    tds_overridden  INTEGER DEFAULT 0,  -- 1 if Finance typed their own TDS instead of the suggestion
    status          TEXT NOT NULL DEFAULT 'Uploaded',
    check_flags     TEXT,          -- JSON text listing which checks passed or failed
    extracted_data  TEXT,          -- JSON text of all fields as extracted (or as edited on Review)
    original_data   TEXT,          -- JSON text of the fields exactly as Claude read them (never edited)
    accepted_date   TEXT,          -- set when the Manager approves (starts MSME clock)
    pdf_path        TEXT,
    uploaded_at     TEXT NOT NULL
);

-- Approvals: one row per approval step (Manager, Finance lead, Director) per invoice
CREATE TABLE IF NOT EXISTS approvals (
    approval_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id     INTEGER NOT NULL REFERENCES invoices(invoice_id),
    approver_role  TEXT NOT NULL,
    step_order     INTEGER NOT NULL,   -- 1 goes first, then 2, then 3
    decision       TEXT,               -- NULL while waiting, then Approved or Rejected
    comment        TEXT,
    assigned_at    TEXT,               -- when this step became active
    decided_at     TEXT
);

-- Audit log: every action anyone takes, so we can show a full history
CREATE TABLE IF NOT EXISTS audit_log (
    log_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id  INTEGER REFERENCES invoices(invoice_id),
    action      TEXT NOT NULL,
    actor       TEXT NOT NULL,
    timestamp   TEXT NOT NULL,
    details     TEXT
);
"""


# Create all 5 tables (does nothing for tables that already exist).
def create_tables():
    with get_connection() as conn:
        conn.executescript(CREATE_TABLES_SQL)
        # Databases made before Step 5 have no extracted_data column.
        # "CREATE TABLE IF NOT EXISTS" does not add new columns, so add it here if missing.
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(invoices)")]
        if "extracted_data" not in columns:
            conn.execute("ALTER TABLE invoices ADD COLUMN extracted_data TEXT")
        # original_data was added with the Review redesign
        if "original_data" not in columns:
            conn.execute("ALTER TABLE invoices ADD COLUMN original_data TEXT")
        # Same for tds_overridden, added in Step 7
        if "tds_overridden" not in columns:
            conn.execute("ALTER TABLE invoices ADD COLUMN tds_overridden INTEGER DEFAULT 0")


# Read vendors.csv and purchase_orders.csv and insert their rows.
# "INSERT OR REPLACE" means loading twice will not create duplicates.
def load_sample_data():
    with get_connection() as conn:
        # Vendors: convert the "yes"/"no" MSME text into 1/0,
        # and turn an empty GSTIN into NULL (no value) instead of "".
        with open(SAMPLE_DIR / "vendors.csv", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """INSERT OR REPLACE INTO vendors
                       (vendor_id, name, address, pan, gstin, is_msme, service_type, entity_type)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        row["vendor_id"],
                        row["name"],
                        row["address"],
                        row["pan"] or None,
                        row["gstin"] or None,
                        1 if row["is_msme"].strip().lower() == "yes" else 0,
                        row["service_type"],
                        row["entity_type"],
                    ),
                )

        # Purchase orders: convert amounts from text to numbers
        with open(SAMPLE_DIR / "purchase_orders.csv", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """INSERT OR REPLACE INTO purchase_orders
                       (po_number, vendor_id, description, po_amount, amount_billed, status)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        row["po_number"],
                        row["vendor_id"],
                        row["description"],
                        float(row["po_amount"]),
                        float(row["amount_billed"]),
                        row["status"],
                    ),
                )


# Make sure the database is ready: create tables, and load the samples
# only if the vendors table is still empty (first run).
def init_db():
    create_tables()
    with get_connection() as conn:
        vendor_count = conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    if vendor_count == 0:
        load_sample_data()


# Demo reset: delete the database file and build it again from the CSVs.
# This wipes all uploaded invoices, approvals and audit history.
def reset_db():
    path = current_db_path()
    if path.exists():
        path.unlink()
    create_tables()
    load_sample_data()


# Small helper: run a SELECT and return the rows as a list of plain dicts.
# Dicts are easy to show in Streamlit tables.
def fetch_all(sql, params=()):
    with get_connection() as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


# Current time as text, e.g. "2026-12-02 14:30:05". Used for all timestamps.
def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# Write one line to the audit log. Every action in the app should call this.
def log_action(conn, invoice_id, action, actor, details=""):
    conn.execute(
        "INSERT INTO audit_log (invoice_id, action, actor, timestamp, details) VALUES (?, ?, ?, ?, ?)",
        (invoice_id, action, actor, now_text(), details),
    )


# Save a newly uploaded invoice with its extracted fields and check results.
#   data:    extracted fields from extract.py
#   result:  output of checks.run_all_checks()
#   status:  the status to save (Uploaded, Needs review or Blocked)
# Returns the new invoice_id.
def save_invoice(data, result, status, pdf_path):
    with get_connection() as conn:
        cursor = conn.execute(
            """INSERT INTO invoices (status, pdf_path, uploaded_at, original_data) VALUES (?, ?, ?, ?)""",
            (status, str(pdf_path), now_text(), json.dumps(data)),
        )
        invoice_id = cursor.lastrowid
        # Fill in the fields with the same code the Review page uses for edits
        _write_fields(conn, invoice_id, data, result, status)
        # Record the upload and the check outcome in the audit log
        failed = [c["name"] for c in result["checks"] if not c["passed"]]
        details = f"Status: {status}" + (f". Failed checks: {', '.join(failed)}" if failed else "")
        log_action(conn, invoice_id, "Uploaded and checked", "AP executive", details)
    return invoice_id


# Write the invoice fields, check results and status onto an existing invoice row.
# Shared by save_invoice() (new upload) and update_invoice() (edits on Review).
def _write_fields(conn, invoice_id, data, result, status):
    vendor = result["vendor"]
    conn.execute(
        """UPDATE invoices SET
               vendor_id = ?, invoice_number = ?, invoice_date = ?, po_number = ?,
               fee = ?, cgst = ?, sgst = ?, igst = ?, total = ?,
               status = ?, check_flags = ?, extracted_data = ?
           WHERE invoice_id = ?""",
        (
            vendor["vendor_id"] if vendor else None,
            data.get("invoice_number"),
            data.get("invoice_date"),
            data.get("po_number"),
            data.get("fee_amount"),
            data.get("cgst") or 0,   # missing GST lines are saved as 0
            data.get("sgst") or 0,
            data.get("igst") or 0,
            data.get("total_amount"),
            status,
            json.dumps(result["checks"]),   # store the check results as JSON text
            json.dumps(data),               # keep every field, incl. vendor name, PAN, GSTIN
            invoice_id,
        ),
    )


# Save edits made on the Review page: new field values, new check results, new status
def update_invoice(invoice_id, data, result, status, actor="AP executive"):
    with get_connection() as conn:
        _write_fields(conn, invoice_id, data, result, status)
        failed = [c["name"] for c in result["checks"] if not c["passed"]]
        details = f"Status: {status}" + (f". Failed checks: {', '.join(failed)}" if failed else "")
        log_action(conn, invoice_id, "Edited and re-checked", actor, details)


# Change only the status of an invoice (e.g. Pending approval, Rejected) and log why
def set_status(invoice_id, status, action, actor, details=""):
    with get_connection() as conn:
        conn.execute("UPDATE invoices SET status = ? WHERE invoice_id = ?", (status, invoice_id))
        log_action(conn, invoice_id, action, actor, details)


# Save the TDS amount and net payable for an invoice.
#   overridden: True if Finance typed their own TDS instead of using the suggestion
#   note:       short text for the audit log (e.g. the reason for the rate)
def save_tds(invoice_id, tds_amount, net_payable, overridden, actor, note=""):
    with get_connection() as conn:
        conn.execute(
            "UPDATE invoices SET tds_amount = ?, net_payable = ?, tds_overridden = ? WHERE invoice_id = ?",
            (tds_amount, net_payable, 1 if overridden else 0, invoice_id),
        )
        action = "TDS overridden" if overridden else "TDS suggested"
        log_action(conn, invoice_id, action, actor, note)


# Get one invoice as a dict (or None if it does not exist)
def get_invoice(invoice_id):
    rows = fetch_all("SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,))
    return rows[0] if rows else None


# Lets you run "python -m src.db" from the terminal to reset the database
# and print how many rows each table has.
if __name__ == "__main__":
    reset_db()
    for table in ["vendors", "purchase_orders", "invoices", "approvals", "audit_log"]:
        count = fetch_all(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
        print(f"{table}: {count} rows")
