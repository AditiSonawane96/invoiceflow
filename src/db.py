# src/db.py: everything to do with the database.
#
# What this file does:
#   1. Opens a connection to the database
#   2. Creates the 5 tables if they do not exist yet
#   3. Loads vendors and purchase orders from the sample CSV files
#   4. Offers a "reset" that wipes everything and reloads the samples (for demos)
#
# Two kinds of database, same code:
#   - SQLite (a file, invoiceflow.db): on your laptop and in the tests
#   - Postgres (Neon, online): the public app, when DATABASE_URL is set.
#     Each signed-in user gets their own "schema" (a private set of the 5 tables),
#     so users can never see each other's data, and data survives app restarts.
# The rest of the app writes SQL the SQLite way ("?" placeholders); for Postgres
# this file translates it automatically.
#
# You can also reset from the terminal with:  python -m src.db

import csv
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# Work out file locations relative to this file, so the code works
# no matter which folder you run it from.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# INVOICEFLOW_DB lets tests use a separate throwaway database instead of the real one
DB_PATH = Path(os.environ.get("INVOICEFLOW_DB", PROJECT_ROOT / "invoiceflow.db"))
SAMPLE_DIR = PROJECT_ROOT / "sample_data"


# The online database address, if any (set as a secret on Streamlit Cloud)
def using_postgres():
    return bool(os.environ.get("DATABASE_URL"))


# ---------- Private workspaces ----------
# The app gives us a small function that returns the current user's workspace name
# (from their session). No name means the one normal database.
#   SQLite:   workspace "abc" -> file workspaces/abc.db
#   Postgres: workspace "abc" -> schema "abc"
_workspace_resolver = None


def set_workspace_resolver(function):
    global _workspace_resolver
    _workspace_resolver = function


def current_workspace():
    name = _workspace_resolver() if _workspace_resolver else None
    # Only letters, digits and underscores, so the name is always safe to use
    return re.sub(r"[^a-z0-9_]", "", name.lower()) if name else None


def current_db_path():
    workspace = current_workspace()
    return DB_PATH.parent / "workspaces" / f"{workspace}.db" if workspace else DB_PATH


# ---------- Postgres helpers ----------
# Rows that can be read by name (row["name"]) or position (row[0]), like sqlite3.Row
class Row(dict):
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = values

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else super().__getitem__(key)


def _row_factory(cursor):
    names = [column.name for column in cursor.description] if cursor.description else []
    return lambda values: Row(names, values)


# Translate our SQLite-style SQL to Postgres: "?" becomes "%s" (and a literal % becomes %%)
def _pg_sql(sql):
    return sql.replace("%", "%%").replace("?", "%s")


# Table definitions: SQLite types -> Postgres types
def _pg_ddl(sql):
    return (sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
               .replace(" REAL", " DOUBLE PRECISION")
               .replace(" BLOB", " BYTEA"))


# Makes a Postgres connection look like the sqlite3 one the rest of the code uses
class _PgConnection:
    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        return self._raw.execute(_pg_sql(sql), params)

    def executescript(self, sql):
        for statement in _pg_ddl(sql).split(";"):
            if statement.strip():
                self._raw.execute(statement)


# One shared pool of open connections to Neon, so each page does not wait to reconnect
_pool = None
# Workspaces (schemas) already created, so we only ask the database once per workspace
_ready_schemas = set()


def close_pool():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
    _ready_schemas.clear()


def _get_pool():
    global _pool
    if _pool is None:
        from psycopg_pool import ConnectionPool   # only needed online
        # check_connection: test each connection before use, since Neon closes idle ones
        _pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=5, open=True,
                               kwargs={"row_factory": _row_factory}, check=ConnectionPool.check_connection)
    return _pool


# Open a connection to the right database and workspace.
# Use it as:  with get_connection() as conn: ...
# Changes are saved (committed) at the end, or undone if something fails.
@contextmanager
def get_connection():
    if using_postgres():
        schema = current_workspace() or "main"
        with _get_pool().connection() as raw:
            if schema not in _ready_schemas:
                raw.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                _ready_schemas.add(schema)
            raw.execute(f'SET search_path TO "{schema}"')
            yield _PgConnection(raw)
        return

    path = current_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    # row_factory = sqlite3.Row lets us read columns by name, like row["name"]
    conn.row_factory = sqlite3.Row
    # SQLite does not enforce foreign keys unless we switch them on
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
    pdf_data        BLOB,          -- the PDF itself, so it survives server restarts online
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
        if using_postgres():
            return   # online tables are always created with every column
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
        # pdf_data was added with Google sign-in (PDFs stored in the database)
        if "pdf_data" not in columns:
            conn.execute("ALTER TABLE invoices ADD COLUMN pdf_data BLOB")


# Read vendors.csv and purchase_orders.csv and insert their rows.
# Only called on an empty database (first run, or after a reset).
def load_sample_data():
    with get_connection() as conn:
        # Vendors: convert the "yes"/"no" MSME text into 1/0,
        # and turn an empty GSTIN into NULL (no value) instead of "".
        with open(SAMPLE_DIR / "vendors.csv", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """INSERT INTO vendors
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
                    """INSERT INTO purchase_orders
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


# Demo reset: delete the database (or this user's online schema) and build it
# again from the CSVs. This wipes all uploaded invoices, approvals and history.
def reset_db():
    if using_postgres():
        schema = current_workspace() or "main"
        with get_connection() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        _ready_schemas.discard(schema)
    else:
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
#   pdf_data: the PDF file's bytes (kept in the database so it survives restarts)
def save_invoice(data, result, status, pdf_path, pdf_data=None):
    with get_connection() as conn:
        # RETURNING hands back the new invoice_id (works in both SQLite and Postgres)
        invoice_id = conn.execute(
            """INSERT INTO invoices (status, pdf_path, uploaded_at, original_data, pdf_data)
               VALUES (?, ?, ?, ?, ?) RETURNING invoice_id""",
            (status, str(pdf_path), now_text(), json.dumps(data), pdf_data),
        ).fetchone()[0]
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
