# InvoiceFlow

An invoice approval tool for the accounts payable team at a small Indian company. Upload a vendor invoice, Claude reads it, the app checks it against purchase orders and tax rules, and it goes to the right people for approval.

I'm a Technical Program Manager learning to code, and this is a portfolio project. I planned it the way I would at work (problem, requirements, design, then a phased build) and I'm building it step by step with Claude Code.

**Try it live:** https://invoiceflow-mvp.streamlit.app. Sign in with Google to get your own private workspace, paste your own Anthropic API key to have Claude read an invoice, then switch roles (AP executive, Manager, Finance lead, Director) to follow it through approval. Your invoices stay in your account; your key is never stored.

Project board: https://aditisonawane96.github.io/invoiceflow/tracker/

## Why

Most small AP teams handle invoices by hand. Invoices arrive without a PO, approvals sit in inboxes, and amounts and tax IDs get typed in wrong. Vendors get paid late, and MSME vendors legally have to be paid within 45 days.

## What it does

1. Upload an invoice PDF.
2. Claude pulls out the vendor, PAN, GSTIN, invoice number, date, PO, amounts and GST.
3. Rule checks flag problems: bad PAN or GSTIN, GST mix-ups, maths errors, duplicates, missing or over-budget POs.
4. The AP team reviews the invoice next to the PDF and sends it for approval.
5. It goes to a Manager, Finance lead and Director depending on the amount, with reminder flags at 24 and 48 hours.
6. TDS and net payable are worked out, and MSME due dates are tracked.

Every action is saved in an audit log.

Also built in:
- **Sign in with Google:** each account gets its own private workspace in an online database, so invoices are still there next time and nobody else can see them.
- **Your own API key:** the public app never uses the owner's Claude account. Visitors paste their own key, used only for their session and never stored.
- **Money safety:** a step can only be approved once, money already waiting for approval counts against the PO, and a final approval is refused rather than over-billing a PO.
- **Clear errors:** if Claude can't read a file, people see one plain message; the real reason is under "Technical details".

## Progress

| Phase | Status |
|---|---|
| Planning, requirements, design | Done |
| Build (8 steps) | All 8 steps done |
| Testing | Done: 12 of 12 invoices match, extraction 100% on 22 invoices |
| Deploy | Live with Google sign-in and private workspaces |
| Case study | Not started |

Build steps:

1. Setup (done)
2. Database (done)
3. Upload and Claude extraction (done)
4. Rule checks and PO matching (done)
5. Review page (done)
6. Approvals page (done)
7. TDS and MSME (done)
8. Dashboard (done)

## Built with

Python, Streamlit and the Claude API. SQLite on a laptop and in tests; Postgres (Neon) for the public app, with Google sign-in through Streamlit.

The requirements changed during the build (for example, logins moved from V2 into the MVP). The list of changes and why is in `CLAUDE.md` under "Requirement changes during the build", and on the project board.

## Run it

You need Python 3. An Anthropic API key is optional (see below).

```bash
git clone https://github.com/AditiSonawane96/invoiceflow.git
cd invoiceflow
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
echo "ANTHROPIC_API_KEY=your-key-here" > .env     # optional
streamlit run app.py
```

**With a key in `.env`**, Claude reads every upload automatically. **Without one**, the app asks you to paste a key on the Upload page when you want Claude to read a file. Either way your laptop keeps one local database.

**The public app** has no API key of its own, so it never uses the owner's Claude account. Visitors sign in with Google and paste their own key.

Try the invoices in `sample_data/invoices/`. All the data is made up. Invoices 01 to 06 are clean and 07 to 12 each have one problem.

Tax rates here are for the demo only and haven't been checked by a CA.

## Tests

```bash
python -m unittest tests.test_rules tests.test_app tests.test_demo tests.test_read_errors tests.test_postgres -v    # free; the online-database test runs only if TEST_DATABASE_URL is set
python -m tests.test_against_expected                    # 12 sample invoices vs the answer key, free
python -m tests.eval_extraction                          # AI extraction eval on saved answers, free
python -m tests.eval_extraction --live                   # same, asking Claude again (costs a few cents)
```

Latest results: 46 automated tests pass (rules, screens, demo mode, error messages, money safety, online database), 12 of 12 invoices match the answer key, and Claude read 100% of fields correctly on 22 invoices (the 12 samples plus 10 harder ones in `sample_data/eval/`), with the same answer on both runs. Details in `BUILD_NOTES.md`.
