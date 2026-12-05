# src/demo.py: demo mode, so the public app never uses anyone's Claude account.
#
# How it decides:
#   - An API key is available (your .env locally)       -> live mode: Claude reads every upload
#   - No API key (the public Streamlit Cloud app)        -> demo mode: no Claude calls at all
#   - INVOICEFLOW_DEMO=1 is set                          -> demo mode even with a key (for testing)
#
# In demo mode the app uses Claude's SAVED answers for the 22 sample invoices
# (sample_data/claude_answers.json, recorded during the eval). A sample is
# recognised by its exact file contents (a "fingerprint"), not its file name,
# so renaming a file does not matter. Any other PDF is politely refused.

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE_FOLDERS = [PROJECT / "sample_data" / "invoices", PROJECT / "sample_data" / "eval" / "invoices"]
SAVED_ANSWERS = PROJECT / "sample_data" / "claude_answers.json"


# True when Claude may be called: there is an API key and demo mode is not forced
def live_ai_available():
    if os.environ.get("INVOICEFLOW_DEMO") == "1":
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


# A short fingerprint of a file's contents: identical files give identical fingerprints
def fingerprint(pdf_bytes):
    return hashlib.sha256(pdf_bytes).hexdigest()


# All sample invoice files, sorted by name (01..12, then E01..E10)
def sample_files():
    files = []
    for folder in SAMPLE_FOLDERS:
        files += sorted(folder.glob("*.pdf"))
    return files


# Fingerprint -> saved Claude answer, built once and then reused
_lookup = None


def _answers_by_fingerprint():
    global _lookup
    if _lookup is None:
        answers = json.loads(SAVED_ANSWERS.read_text())
        _lookup = {
            fingerprint(path.read_bytes()): answers[path.name]
            for path in sample_files()
            if path.name in answers
        }
    return _lookup


# Claude's saved answer for these PDF bytes, or None if it is not one of the samples
def saved_answer_for(pdf_bytes):
    answer = _answers_by_fingerprint().get(fingerprint(pdf_bytes))
    return dict(answer) if answer else None


# Delete private workspaces (databases and upload folders) not touched for a day,
# so the public server does not fill up with old visitors' files.
def clean_old_workspaces(workspace_dir, upload_dir, max_age_hours=24):
    cutoff = time.time() - max_age_hours * 3600
    for folder, pattern in ((workspace_dir, "*.db"), (upload_dir, "*")):
        if not folder.exists():
            continue
        for item in folder.glob(pattern):
            if item.stat().st_mtime < cutoff:
                shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
