# CLAUDE.md: InvoiceFlow

Instructions for Claude Code working in this repository.

## About me and how to work with me
- I am Aditi, a Technical Program Manager and a **coding beginner** learning Python. I want to understand what we build, not just have it work.
- Build **one step at a time** (see Build plan). After each step: tell me what you built in plain words, how to run it, and what I should see. Wait for my OK before the next step.
- **Comment the code generously**: a short comment above each block explaining what it does and why.
- Keep code simple and readable over clever. Prefer plain functions over classes unless a class clearly helps.
- Before installing packages, running destructive commands or committing, tell me what and why, and wait for approval.
- When something fails, explain the error in one or two plain sentences before fixing it.
- Keep replies short. Use bullet points. Avoid em dashes in text you write for me.

## Project summary
InvoiceFlow is an AI assisted invoice approval MVP for the Accounts Payable (AP) team of an Indian SME (50 to 500 employees) paying service vendors. It is a PM/TPM portfolio project.

**Problem:** invoices are processed manually, causing missing PO links, slow approvals and data entry errors, which lead to late vendor payments and compliance risk.

**Top 3 problems solved:** missing POs, slow approvals, manual data entry and errors.

**Full plan (requirements and design):** https://claude.ai/artifact/LAQgHK7q2NetFA3ZQEizQZ (summary below is the source of truth for coding).

## Tech stack
- Python 3, Streamlit (UI), SQLite (database, via the standard `sqlite3` module)
- Anthropic Python SDK (`anthropic`) for invoice extraction. Model: `claude-sonnet-5-5`. Send the PDF directly as a base64 `document` content block (no separate OCR step).
- `python-dotenv` to load the API key locally
- Deploy later to Streamlit Community Cloud; code on GitHub

## Secrets
- API key lives in `.env` as `ANTHROPIC_API_KEY=...` locally, and in Streamlit secrets when deployed.
- `.env`, `*.db` and `.streamlit/secrets.toml` must be in `.gitignore`. Never print or commit the key.

## Folder structure (target)
```
invoiceflow/
  app.py                  # Streamlit entry point, sidebar navigation
  pages/                  # or page functions in app.py if simpler
  src/
    db.py                 # create tables, load sample CSVs, queries
    extract.py            # Claude API call, returns dict from JSON
    checks.py             # rule checks and PO matching
    routing.py            # approval routing, reminder/escalation flags
    tax.py                # TDS suggestion, MSME due date
  sample_data/            # provided: invoices/, vendors.csv, purchase_orders.csv, expected_results.csv
  tests/
    test_against_expected.py
  requirements.txt
  .env                    # not committed
  .gitignore
  README.md
```

## Sample data (already provided in `sample_data/`)
All data is fictional. Buyer: Kavya Creative Agency Pvt Ltd, Pune, Maharashtra (GSTIN state code 27).
- `invoices/`: 12 PDFs. 01 to 06 are clean. 07 to 12 each have one problem: missing PO, over PO balance, maths error, duplicate, GSTIN not matching PAN, mixed CGST/SGST and IGST.
- `vendors.csv`: vendor_id, name, address, pan, gstin, is_msme, service_type (professional or contract), entity_type (company, firm, individual)
- `purchase_orders.csv`: po_number, vendor_id, description, po_amount, amount_billed, status
- `expected_results.csv`: answer key (expected status, issue, approvers, TDS, net payable) used for testing

## Data model (SQLite)
| Table | Key fields |
|---|---|
| vendors | vendor_id, name, pan, gstin, is_msme, service_type, entity_type |
| purchase_orders | po_number, vendor_id, description, po_amount, amount_billed, status |
| invoices | invoice_id, vendor_id, invoice_number, invoice_date, po_number, fee, cgst, sgst, igst, total, tds_amount, net_payable, status, check_flags (JSON text), accepted_date, pdf_path, uploaded_at |
| approvals | approval_id, invoice_id, approver_role, step_order, decision, comment, assigned_at, decided_at |
| audit_log | log_id, invoice_id, action, actor, timestamp, details |

**Invoice statuses:** Uploaded, Needs review, Pending approval, Approved, Rejected, Ready to pay. Duplicates are marked Blocked.

## Screens
1. **Upload** (AP executive): upload PDF, run extraction and checks, save invoice.
2. **Review** (AP executive): PDF on the left, editable extracted fields on the right, failed checks in red with reasons, matched PO, TDS suggestion and net payable. Actions: Confirm and send for approval, Reject back to vendor.
3. **Approvals** (approver role picked from a dropdown: Manager, Finance lead, Director): invoices waiting for that role, with summary, PO match and net payable; overdue flags at 24h and 48h. Actions: Approve or Reject with comment.
4. **Dashboard** (Finance lead): all invoices by status, MSME days left, audit log per invoice.

## Extraction
Prompt Claude to return **only JSON** with these keys (null if missing, numbers without commas or currency):
`vendor_name, pan, gstin, invoice_number, invoice_date (YYYY-MM-DD), po_number, fee_amount, cgst, sgst, igst, total_amount`
Parse safely; if parsing fails, show the raw text and mark the invoice Needs review.

## Rule checks (src/checks.py)
| Check | Rule | On failure |
|---|---|---|
| Required fields | vendor, invoice number, date, total present | Needs review |
| PAN format | regex `^[A-Z]{5}[0-9]{4}[A-Z]$` | Needs review |
| GSTIN format | 15 chars; chars 3 to 12 equal the PAN | Needs review |
| GST type | CGST + SGST, or IGST, never both | Needs review |
| Maths | fee + cgst + sgst + igst equals total within ₹1 | Needs review |
| Duplicate | same vendor + invoice number already saved | Blocked |
| PO match | PO exists, belongs to the vendor, fee <= po_amount minus amount_billed | Needs review |
| Missing PO | no PO number: suggest open POs for the same vendor whose balance covers the fee | Needs review, show suggestion |
| No GST | no GSTIN and no GST charged is valid (unregistered vendor) | Pass, label "unregistered" |

Vendor is matched from the vendor master by PAN first, then GSTIN, then name.

## Approval routing (src/routing.py)
| Invoice total | Approvers in order |
|---|---|
| Under ₹50,000 | Manager |
| ₹50,000 to ₹2,00,000 | Manager, Finance lead |
| Above ₹2,00,000 | Manager, Finance lead, Director |
- Each step activates only after the previous one approves. Any rejection sets status Rejected.
- Pending over 24 hours: reminder flag. Over 48 hours: escalation flag. Simulated only, no emails. Add a demo control to "advance time" so flags can be shown.
- Manager approval sets `accepted_date` (work accepted), which starts the MSME clock.
- When all steps approve, status becomes Ready to pay and the PO's `amount_billed` increases by the fee.
- Every action writes to `audit_log`.

## TDS and MSME (src/tax.py)
TDS is calculated on the **fee only, never on GST** (Section 393, Income-tax Act 2025). Rates below are for the demo and must be confirmed with a CA before real use.
| Vendor | Rate | Notes |
|---|---|---|
| professional | 10% | only if yearly payments to the vendor exceed ₹50,000 (sum approved fees this year plus this fee) |
| contract, individual | 1% | |
| contract, company or firm | 2% | |
| no PAN | 20% | overrides the above |
- net_payable = total minus TDS. Finance can override the suggestion on the Review page.
- MSME: if vendor `is_msme` is yes, due date = accepted_date + 45 days. Dashboard shows days left, red under 7 days.

## Build plan (Phase 4, one step at a time)
1. Setup: venv, `requirements.txt`, `.gitignore`, `.env` template, git init. Confirm `streamlit run app.py` shows a hello page.
2. Database: `src/db.py` creates the 5 tables and loads vendors and POs from CSV. A reset option for demos.
3. Upload and extraction: Upload page, Claude call, show the JSON. Test on invoice 01.
4. Rule checks and PO matching. Test on all 12 invoices.
5. Review page.
6. Approvals page with routing, flags and audit log.
7. TDS and MSME logic, shown on Review and Dashboard.
8. Dashboard.

## Testing (Phase 5)
- `tests/test_against_expected.py`: run checks, routing and TDS for each invoice and compare with `expected_results.csv` (status, issue type, approvers, TDS, net payable). Print a pass/fail table and the extraction accuracy (fields correct / total fields).
- Test the rule functions with plain inputs too, so most tests do not need the API.

## Out of scope (V2)
Real payments, ERP integration, real emails, live GST portal (GSTR 2B) check, logins, retroactive PO creation, n8n email automation, multiple currencies.

## Definition of done for the MVP
- All 12 sample invoices processed with results matching `expected_results.csv`
- Field extraction accuracy above 95%
- Every action visible in the audit log
- README with setup steps, screenshots and a short demo script
- Deployed on Streamlit Community Cloud

## Requirement changes during the build
The plan above is the original. These changes were agreed during the build; where they differ, they win.

| Date | Change | Original plan | Why |
|---|---|---|---|
| 3 Dec | Role sign-in screen (AP executive, Manager, Finance lead, Director); each role sees only its own pages | Approver picked from a dropdown, no sign-in | The dropdown was confusing: people couldn't tell who they were or what was theirs to do |
| 3 Dec | TDS override moved from the Review page to the Finance lead's approval details | Finance overrides TDS on the Review page | Review belongs to the AP executive; overriding TDS is a Finance decision |
| 3 Dec | UX redesign: Review work queue (problems first), one-click "Use suggested PO", approval cards with one-click Approve, plain status names ("Uploaded" shown as "Ready to send") | Basic forms and tables | Senior design review: organise screens around each person's work |
| 4 Dec | Extraction eval with 10 harder invoices (scans, dates in words, two pages, discounts) | Test only the 12 samples | The 12 clean samples made 100% too easy to prove anything |
| 4 Dec | Public app never uses the owner's Claude account: no API key on the server | Key in Streamlit secrets | The owner's Claude account must not pay for visitors |
| 4 Dec | Demo script dropped from the definition of done (README screenshots stay) | README with a short demo script | Not needed |
| 5 Dec | Visitors bring their own Anthropic API key (session only, never stored); built-in sample invoices removed from the public app | Owner's key reads every upload | Real AI reading without cost to the owner |
| 5 Dec | Sign in with Google; each account gets a private workspace in an online Postgres database (Neon); PDFs stored in the database | Logins out of scope (V2); SQLite file | Visitors must not see each other's invoices, and data must still be there the next day |
| 5 Dec | One plain message when Claude can't read a file ("Claude couldn't read your file. Please try again later."), real reason under Technical details | Show the raw error | Building the right product; raw API errors confuse users |
| 5 Dec | A step can only be approved once; fees on invoices waiting for approval count against the PO; final approval refused rather than over-billing a PO | PO balance counted approved invoices only | Two money bugs found in edge-case testing: double billing and PO over-use |
| 5 Dec | Demo tools "+1 day" / "+1 week" also move MSME clocks | Advance approval time only | To show the MSME "under 7 days" warning in a demo |

Still out of scope (V2): real payments, ERP integration, real emails, live GST portal check, retroactive PO creation, multiple currencies. New V2 idea: treat "AI unavailable" as a normal state (queue invoices to read later, alert the budget owner).
