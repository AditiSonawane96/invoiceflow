# InvoiceFlow

An invoice approval tool for the accounts payable team at a small Indian company. Upload a vendor invoice, Claude reads it, the app checks it against purchase orders and tax rules, and it goes to the right people for approval.

I'm a Technical Program Manager learning to code, and this is a portfolio project. I planned it the way I would at work (problem, requirements, design, then a phased build) and I'm building it step by step with Claude Code.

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

## Progress

| Phase | Status |
|---|---|
| Planning, requirements, design | Done |
| Build (8 steps) | Steps 1 to 6 done |
| Testing | Not started |
| Deploy and case study | Not started |

Build steps:

1. Setup (done)
2. Database (done)
3. Upload and Claude extraction (done)
4. Rule checks and PO matching (done)
5. Review page (done)
6. Approvals page (done)
7. TDS and MSME (next)
8. Dashboard

## Built with

Python, Streamlit, SQLite and the Claude API.

## Run it

You need Python 3 and an Anthropic API key.

```bash
git clone https://github.com/AditiSonawane96/invoiceflow.git
cd invoiceflow
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
echo "ANTHROPIC_API_KEY=your-key-here" > .env
streamlit run app.py
```

Try the invoices in `sample_data/invoices/`. All the data is made up. Invoices 01 to 06 are clean and 07 to 12 each have one problem.

Tax rates here are for the demo only and haven't been checked by a CA.
