# tests/test_postgres.py: the online (Postgres / Neon) database.
#
# Part 1 runs always (no database needed): checks the SQLite -> Postgres translation.
# Part 2 runs only when TEST_DATABASE_URL is set (a Neon test database), e.g.:
#   TEST_DATABASE_URL="postgresql://..." python -m unittest tests.test_postgres -v
# It creates two throwaway workspaces, runs a full invoice flow in one, checks the
# other cannot see it, then deletes both.

import json
import os
import unittest
import uuid
from pathlib import Path

from src import checks, db, routing, tax

SAMPLES = Path(__file__).resolve().parent.parent / "sample_data"


class Translation(unittest.TestCase):

    def test_placeholders(self):
        self.assertEqual(db._pg_sql("SELECT * FROM t WHERE a = ? AND b LIKE '10%'"),
                         "SELECT * FROM t WHERE a = %s AND b LIKE '10%%'")

    def test_table_types(self):
        ddl = db._pg_ddl("id INTEGER PRIMARY KEY AUTOINCREMENT, fee REAL, pdf_data BLOB")
        self.assertEqual(ddl, "id SERIAL PRIMARY KEY, fee DOUBLE PRECISION, pdf_data BYTEA")

    def test_row_by_name_and_position(self):
        row = db.Row(["a", "b"], (1, 2))
        self.assertEqual((row["a"], row[1], dict(row)), (1, 2, {"a": 1, "b": 2}))

    def test_workspace_names_are_made_safe(self):
        db.set_workspace_resolver(lambda: 'u_ABC"; DROP SCHEMA x; --')
        self.assertEqual(db.current_workspace(), "u_abcdropschemax")
        db.set_workspace_resolver(None)


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "set TEST_DATABASE_URL to test the online database")
class OnlineDatabase(unittest.TestCase):

    def setUp(self):
        os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
        self.ws_a = "test_" + uuid.uuid4().hex[:12]
        self.ws_b = "test_" + uuid.uuid4().hex[:12]

    def tearDown(self):
        for ws in (self.ws_a, self.ws_b):
            db.set_workspace_resolver(lambda ws=ws: ws)
            with db.get_connection() as conn:
                conn.execute(f'DROP SCHEMA IF EXISTS "{ws}" CASCADE')
        db.set_workspace_resolver(None)
        db.close_pool()
        os.environ.pop("DATABASE_URL", None)

    def use(self, ws):
        db.set_workspace_resolver(lambda: ws)

    def test_full_flow_and_privacy(self):
        answers = json.loads((SAMPLES / "claude_answers.json").read_text())
        self.use(self.ws_a)
        db.init_db()
        self.assertEqual(len(db.fetch_all("SELECT * FROM vendors")), 6)

        # Upload invoice 01 with its PDF, send for approval, Manager approves
        data = answers["01_pixelcraft_good.pdf"]
        pdf = (SAMPLES / "invoices" / "01_pixelcraft_good.pdf").read_bytes()
        result = checks.run_all_checks(data, db.fetch_all("SELECT * FROM vendors"),
                                       db.fetch_all("SELECT * FROM purchase_orders"), [])
        invoice_id = db.save_invoice(data, result, "Uploaded", "01.pdf", pdf_data=pdf)
        tds = tax.suggest_for(data, result, exclude_id=invoice_id)["amount"]
        self.assertEqual(tds, 12000)
        db.save_tds(invoice_id, tds, tax.net_payable(data["total_amount"], tds), False, "Test")
        routing.send_for_approval(invoice_id)
        routing.decide(routing.steps_for(invoice_id)[0]["approval_id"], "Approved")
        waiting, msme = routing.advance_time(24 * 7)
        self.assertEqual((waiting, msme), (1, 1))

        saved = db.get_invoice(invoice_id)
        self.assertEqual(bytes(saved["pdf_data"]), pdf)          # the PDF survives in the database
        self.assertAlmostEqual(saved["net_payable"], 129600)
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_log")), 6)

        # Workspace B cannot see A's invoice
        self.use(self.ws_b)
        db.init_db()
        self.assertEqual(db.fetch_all("SELECT COUNT(*) AS n FROM invoices")[0]["n"], 0)

        # Reset clears A only
        self.use(self.ws_a)
        db.reset_db()
        self.assertEqual(db.fetch_all("SELECT COUNT(*) AS n FROM invoices")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
