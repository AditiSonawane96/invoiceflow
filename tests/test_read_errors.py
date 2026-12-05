# tests/test_read_errors.py: when Claude can't read a file, the person always sees one
# plain message ("Claude couldn't read your file..."), whatever the cause, and the real
# reason is only under "Technical details". No real API calls: every error is faked.
#
# How to run (from the project folder, with the venv switched on):
#   python -m unittest tests.test_read_errors -v

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("INVOICEFLOW_DB", str(Path(tempfile.mkdtemp(prefix="invoiceflow_errtest_")) / "test.db"))

import anthropic  # noqa: E402
import httpx  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import src.extract  # noqa: E402
from src import db, demo  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")
MESSAGE = "Claude couldn't read your file. Please try again later."
REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(error_class, code, text):
    return error_class(text, response=httpx.Response(code, request=REQUEST), body=None)


# The ways a reading can fail, as the Anthropic SDK reports them
FAILURES = {
    "no credit": status_error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the Anthropic API."),
    "key rejected": status_error(anthropic.AuthenticationError, 401, "invalid x-api-key"),
    "too many requests": status_error(anthropic.RateLimitError, 429, "rate limited"),
    "Anthropic down": status_error(anthropic.InternalServerError, 500, "internal error"),
    "no connection": anthropic.APIConnectionError(request=REQUEST),
}


class ExtractionFailures(unittest.TestCase):
    """Every failure comes back as ok=False with a reason and no reply, so the public
    app saves nothing and the screen can show the plain message."""

    def test_each_failure(self):
        real = src.extract.anthropic.Anthropic
        for name, error in FAILURES.items():
            class FakeClient:
                def __init__(self, **kwargs):
                    self.beta = self
                    self.messages = self

                def create(self, error=error, **kwargs):
                    raise error

            src.extract.anthropic.Anthropic = FakeClient
            try:
                result = src.extract.extract_invoice(demo.sample_files()[0], api_key="sk-ant-fake")
            finally:
                src.extract.anthropic.Anthropic = real
            with self.subTest(name):
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"])        # a reason for Technical details
                self.assertEqual(result["raw"], "")      # nothing came back, so nothing is saved


class MessageOnScreen(unittest.TestCase):

    def show_result(self, upload, demo_mode):
        # Laptop mode is "a key is set"; a fake one is enough because nothing is called
        saved_key = os.environ.get("ANTHROPIC_API_KEY")
        if demo_mode:
            os.environ["INVOICEFLOW_DEMO"] = "1"
        else:
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-fake-for-test"
        try:
            db.reset_db()
            at = AppTest.from_file(APP, default_timeout=30)
            at.session_state["role"] = "AP executive"
            at.session_state["last_upload"] = upload
            at.run()
        finally:
            os.environ.pop("INVOICEFLOW_DEMO", None)
            if saved_key is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = saved_key
        self.assertFalse(at.exception)
        return at

    def check_plain_message(self, at):
        self.assertEqual([w.value for w in at.warning], [MESSAGE])
        self.assertIn("Technical details", [e.label for e in at.expander])
        self.assertEqual(len(at.error), 0)   # no raw red error

    def test_public_app_shows_plain_message_and_saves_nothing(self):
        at = self.show_result({"file": "invoice_042.pdf", "byok_error": "Your credit balance is too low."}, True)
        self.check_plain_message(at)
        self.assertNotIn("Go to review", [b.label for b in at.button])

    def test_laptop_shows_plain_message_and_go_to_review(self):
        upload = {"file": "invoice_042.pdf", "ok": False, "error": "Your credit balance is too low.",
                  "raw": "", "invoice_id": 1, "status": "Needs review", "data": None, "check_result": None}
        at = self.show_result(upload, False)
        self.check_plain_message(at)
        self.assertIn("Go to review", [b.label for b in at.button])


if __name__ == "__main__":
    unittest.main()
