# tests/eval_extraction.py: the extraction EVAL. How well does Claude read invoices?
#
# It sends invoice PDFs to Claude, compares every field with the answer key, and reports:
#   - accuracy per invoice, and which fields were misread
#   - accuracy per field (e.g. "invoice_date 90%"), so you know what to improve
#   - consistency: does Claude give the same answer when asked twice?
#
# Two sets of invoices:
#   samples: the 12 clean originals      (answer key: sample_data/expected_results.csv)
#   hard:    10 harder, messier invoices (answer key: sample_data/eval/eval_expected.csv)
#
# How to run (from the project folder, with the venv switched on):
#   python -m tests.eval_extraction                 free: re-scores the answers saved from the last live run
#   python -m tests.eval_extraction --live          asks Claude (2 runs per invoice = 44 calls, costs money)
#   python -m tests.eval_extraction --live --runs 1 one run per invoice (22 calls, cheaper, no consistency check)
#
# Each live run is added to tests/eval_history.csv, so you can see the score change over time.

import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from src import checks

PROJECT = Path(__file__).resolve().parent.parent
SAMPLES = PROJECT / "sample_data"
SAVED = Path(__file__).resolve().parent / "fixtures" / "eval_extractions.json"
HISTORY = Path(__file__).resolve().parent / "eval_history.csv"
TARGET = 95.0   # percent of fields that must be right

TEXT_FIELDS = {"vendor", "pan", "gstin", "invoice_number", "invoice_date", "po_number"}


# ---------- The answer keys ----------

# Load both answer keys as one list of test cases: {file, set, pdf, challenge, expected: {field: value}}
def load_cases():
    cases = []
    for row in csv.DictReader(open(SAMPLES / "expected_results.csv", newline="")):
        cases.append({
            "file": row["file"], "set": "samples", "pdf": SAMPLES / "invoices" / row["file"],
            "challenge": row["expected_issue"],
            "expected": {
                "vendor": row["vendor_id"], "invoice_number": row["invoice_number"], "po_number": row["po_number"],
                "fee": row["fee"], "cgst": row["cgst"], "sgst": row["sgst"], "igst": row["igst"],
                "total": row["total_on_invoice"],
            },
        })
    for row in csv.DictReader(open(SAMPLES / "eval" / "eval_expected.csv", newline="")):
        cases.append({
            "file": row["file"], "set": "hard", "pdf": SAMPLES / "eval" / "invoices" / row["file"],
            "challenge": row["challenge"],
            "expected": {
                "vendor": row["vendor_id"], "pan": row["pan"], "gstin": row["gstin"],
                "invoice_number": row["invoice_number"], "invoice_date": row["invoice_date"],
                "po_number": row["po_number"], "fee": row["fee"], "cgst": row["cgst"], "sgst": row["sgst"],
                "igst": row["igst"], "total": row["total_on_invoice"],
            },
        })
    return cases


def load_vendors():
    return list(csv.DictReader(open(SAMPLES / "vendors.csv", newline="")))


# ---------- Grading ----------

# Turn Claude's answer into the same field names as the answer key
def actual_fields(data, vendors):
    vendor = checks.match_vendor(data, vendors)
    return {
        "vendor": vendor["vendor_id"] if vendor else None,
        "pan": data.get("pan"), "gstin": data.get("gstin"),
        "invoice_number": data.get("invoice_number"), "invoice_date": data.get("invoice_date"),
        "po_number": data.get("po_number"),
        "fee": data.get("fee_amount"), "cgst": data.get("cgst"), "sgst": data.get("sgst"),
        "igst": data.get("igst"), "total": data.get("total_amount"),
    }


# Is one field right? Text: same after trimming spaces and case. Amounts: within 50 paise.
# An empty answer-key value means "not on the invoice", so Claude should say null (or 0 for GST).
def field_correct(name, got, want):
    if name in TEXT_FIELDS:
        return (str(got or "").strip().upper()) == want.strip().upper()
    try:
        return abs(float(got or 0) - float(want or 0)) < 0.5
    except (TypeError, ValueError):
        return False


# Grade one answer against one case: returns a list of misread field names
def wrong_fields(case, data, vendors):
    got = actual_fields(data, vendors)
    return [name for name, want in case["expected"].items() if not field_correct(name, got[name], want)]


# ---------- Asking Claude ----------

def extract_live(cases, runs):
    from src.extract import MODEL, extract_invoice   # needs the API key, so only imported when live

    jobs = [(case, run) for case in cases for run in range(runs)]
    print(f"Asking Claude ({MODEL}): {len(cases)} invoices x {runs} run(s) = {len(jobs)} calls ...")

    def one(job):
        case, _ = job
        result = extract_invoice(case["pdf"])
        return result["data"] if result["ok"] else {}

    # 4 calls at a time, so the eval finishes in a few minutes instead of ten
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(one, jobs))

    saved = {case["file"]: [] for case in cases}
    for (case, _), data in zip(jobs, answers):
        saved[case["file"]].append(data)
    SAVED.write_text(json.dumps(saved, indent=2))
    return saved, MODEL


# ---------- Report ----------

def main():
    live = "--live" in sys.argv
    runs = int(sys.argv[sys.argv.index("--runs") + 1]) if "--runs" in sys.argv else 2
    cases = load_cases()
    vendors = load_vendors()

    if live:
        answers, model = extract_live(cases, runs)
    else:
        if not SAVED.exists():
            print("No saved answers yet. Run once with --live first.")
            sys.exit(1)
        answers, model = json.loads(SAVED.read_text()), "saved answers"
        runs = len(next(iter(answers.values())))

    print(f"\nInvoiceFlow extraction eval  ({model}, {runs} run(s) per invoice)\n")
    print(f"{'Invoice':40} {'Set':8} {'Right':>9}  {'Same twice':10}  Misread / challenge")
    print("-" * 110)

    field_stats = {}            # field -> [right, total]
    set_stats = {"samples": [0, 0], "hard": [0, 0]}
    consistent_count = 0

    for case in cases:
        tries = answers.get(case["file"], [])
        right = total = 0
        misread = set()
        for data in tries:
            wrong = wrong_fields(case, data, vendors)
            misread.update(wrong)
            for name in case["expected"]:
                ok = name not in wrong
                stats = field_stats.setdefault(name, [0, 0])
                stats[0] += ok
                stats[1] += 1
                right += ok
                total += 1
        set_stats[case["set"]][0] += right
        set_stats[case["set"]][1] += total

        # Consistency: every run gave exactly the same fields
        same = len(tries) < 2 or all(t == tries[0] for t in tries)
        consistent_count += same
        same_text = "-" if len(tries) < 2 else ("yes" if same else "NO")
        note = ("misread: " + ", ".join(sorted(misread))) if misread else ""
        if case["set"] == "hard":
            note = f"[{case['challenge']}] {note}"
        print(f"{case['file'][:40]:40} {case['set']:8} {right:>4}/{total:<4}  {same_text:10}  {note}")

    # Accuracy per field, worst first
    print("\nAccuracy per field (worst first)")
    for name, (ok, n) in sorted(field_stats.items(), key=lambda kv: kv[1][0] / kv[1][1]):
        print(f"  {name:16} {100 * ok / n:6.1f}%   ({ok}/{n})")

    all_right = sum(s[0] for s in set_stats.values())
    all_total = sum(s[1] for s in set_stats.values())
    overall = 100 * all_right / all_total
    print("\nSummary")
    for name, (ok, n) in set_stats.items():
        print(f"  {name:8} {100 * ok / n:6.1f}%   ({ok}/{n} fields)")
    print(f"  overall  {overall:6.1f}%   target above {TARGET:.0f}%")
    if runs > 1:
        print(f"  consistent across runs: {consistent_count} of {len(cases)} invoices")

    # Keep a history of live runs, so improvements (or drops) are visible over time
    if live:
        new_file = not HISTORY.exists()
        with open(HISTORY, "a", newline="") as f:
            writer = csv.writer(f)
            if new_file:
                writer.writerow(["date", "model", "runs", "samples_pct", "hard_pct", "overall_pct", "consistent"])
            writer.writerow([
                datetime.now().strftime("%Y-%m-%d %H:%M"), model, runs,
                f"{100 * set_stats['samples'][0] / set_stats['samples'][1]:.1f}",
                f"{100 * set_stats['hard'][0] / set_stats['hard'][1]:.1f}",
                f"{overall:.1f}", f"{consistent_count}/{len(cases)}",
            ])

    print("\nRESULT:", "PASS" if overall > TARGET else "FAIL")
    sys.exit(0 if overall > TARGET else 1)


if __name__ == "__main__":
    main()
