# Build notes

A short record of each build step: what was built, how it was tested, and anything odd.
Steps 1 to 6 were built and tested before these notes started (see the git history).

## Step 7: TDS and MSME (3 Dec 2026)

**What was built**
- `src/tax.py`: suggests TDS on the fee only (never on GST), works out net payable, and the MSME due date (accepted date + 45 days).
  - Professional: 10%, only if this financial year's fees to the vendor go over Rs 50,000
  - Contract: 1% for an individual, 2% for a company or firm
  - No PAN: 20%, overrides everything else
  - Blocked duplicates get no TDS
- Review page: shows the suggested TDS, the reason, and the net payable. Finance can tick "Override TDS" and type their own amount. Overrides are logged.
- Approvals page: shows the TDS, net payable, and for MSME vendors the pay-by date and days left (red under 7 days).
- Master data page: saved invoices now show TDS, net payable and MSME due date (until the Dashboard in Step 8).
- Database: new `tds_overridden` column, added automatically to older databases.

**How it was tested**
- All 12 sample invoices, using saved Claude output, run in file order on a throwaway database: **12 of 12 TDS amounts match `expected_results.csv`**, and net payable matches for all 6 clean invoices.
- Edge cases: exactly Rs 50,000 gives 0% (the rule says "over"), Rs 50,001 gives 10%, a vendor crossing the threshold with earlier invoices gets 10%, no PAN gives 20%, the financial year starts on 1 April, MSME due date is 45 days later.
- App screens tested with Streamlit's AppTest: Review shows the suggestion, an override of Rs 3,000 saves (net payable Rs 56,000, override flag on), Approvals shows TDS and the MSME countdown after Manager approval, Master data loads without errors.

**Choices and oddities**
- "This year's fees" counts invoices that are Pending approval, Approved or Ready to pay, not only approved ones. Otherwise invoice 11 (Rahul Mehta, Rs 40,000) would get 0% while invoice 05 waits for approval, which does not match the answer key and risks missing TDS.
- "This year" means the Indian financial year (1 April to 31 March), based on the invoice date.
- Invoices saved before Step 7 have no TDS stored. Click **Reset demo data** and upload again.

**How to try it**
1. `streamlit run app.py`, click **Reset demo data**.
2. Upload invoice 01. On Review you see "Suggested TDS: Rs 12,000" and "Net payable: Rs 1,29,600".
3. Confirm it, then approve as Manager. On Approvals as Finance lead you see the MSME pay-by date and 45 days left.
4. Upload invoice 02 (Priya). TDS is Rs 0: her fees this year are under Rs 50,000.

## Step 8: Dashboard (3 Dec 2026)

**What was built**
- New **Dashboard** page for the Finance lead:
  - A count of invoices in each status
  - "Ready to pay" total: net payable and the TDS held back
  - MSME payment deadlines, most urgent first, with days left shown in red when under 7
  - All invoices in one table (with TDS, net payable and MSME date), filterable by status
  - The audit log for any invoice
- Approvals page: the summary is now full width, and the PDF sits behind a closed "View invoice PDF" toggle. The PDF stays side by side only on Review, where you compare it with the fields.
- A one-line description under each page title.
- Master data: removed the temporary invoices table (now on the Dashboard).

**How it was tested**
- All 12 sample invoices loaded on a throwaway database. Invoice 1 fully approved, invoice 4 accepted with its date moved back 40 days.
- Dashboard: status counts correct (5 Needs review, 1 Blocked, 5 Pending approval, 1 Ready to pay), Ready to pay total Rs 1,29,600 with Rs 12,000 TDS, invoice 4 shows 5 days left in red, invoice 1 shows 45 days in green, the status filter works, and the audit log loads.
- Every page (Upload, Review, Approvals, Dashboard, Master data) opens without errors.

**Oddities**
- There is no "Paid" status (real payments are out of scope), so Ready to pay invoices stay on the MSME list.
- (Fixed 4 Dec) Demo tools now have "+1 day" and "+1 week", which move both the approval waiting times and the MSME clocks, so a red MSME row can be shown in a demo.

**How to try it**
1. Reset demo data. Upload invoices 01 and 04 and send both for approval.
2. Approve both as Manager, then invoice 01 as Finance lead.
3. Open Dashboard: invoice 01 is Ready to pay, and both appear under MSME deadlines with 45 days left.

## UI redesign (3 Dec 2026)

**What changed**
- **Sign-in screen:** pick who you are (AP executive, Manager, Finance lead, Director). No password: it is a demo role picker, not real logins (those stay in V2).
- **Each role sees only its own pages:**
  - AP executive: Upload, Review, Master data
  - Manager and Director: My approvals
  - Finance lead: My approvals, Dashboard, Master data
- **Upload:** one result card that says "All checks passed", "Needs attention" or "Blocked", with only the problems shown. A "Go to review" button opens that invoice on Review.
- **My approvals:** no role dropdown. One card per waiting invoice with a waiting badge. Open a card to see the amounts, TDS, PO, the approval chain, the PDF (toggle) and the Approve / Reject buttons.
- **Dashboard:** 4 headline numbers, "MSME vendors to pay soon" with a one-line explanation, one-click status filters, and an "Invoice history" timeline instead of a raw audit log table.
- **Demo tools:** moved into a small sidebar section with explanations. "Advance time 24h" is now "Skip ahead 1 day".

**How it was tested**
- AppTest signed in as each role and opened every page without errors: menus match the list above, the Manager sees 6 cards, approving from a card works, "Skip ahead 1 day" turns badges to Reminder, Dashboard numbers and filters work, and sign out returns to the sign-in screen.
- TDS test still matches 12 of 12.

## Visual design (3 Dec 2026)

**What changed**
- Light, professional theme in `.streamlit/config.toml`: indigo buttons, soft grey background, white cards, Inter font, developer menu hidden.
- InvoiceFlow logo (`assets/logo.svg`) in the sidebar and browser tab.
- Sidebar menu with icons (Streamlit's built-in page navigation) instead of radio buttons; each page has its own web address (e.g. `/dashboard`).
- Sign-in screen: centred welcome, 2 by 2 role cards with icons and a "Continue" button. No menu shows before signing in.
- Approval cards: vendor and invoice details on the left, the amount large on the right.
- Signed-in role shown in a small card in the sidebar with Sign out.
- `src/db.py`: the database file can be pointed elsewhere with the `INVOICEFLOW_DB` setting, so tests and screenshots never touch the real data.

**How it was tested**
- Ran the app on a test copy of the data and clicked through it in Chrome: sign-in, Dashboard, My approvals (card opened), Upload, Review, sign out. Fixed two issues found: the sign-in logo did not show, and the old menu stayed visible after signing out.

## Phase 5: Testing (3 Dec 2026)

**Test files**
- `tests/test_against_expected.py`: all 12 sample invoices, in order, through extraction, checks, approvers, TDS and net payable, compared with `expected_results.csv`. Prints a pass/fail table and extraction accuracy. Uses saved Claude answers by default (free); `--live` asks Claude again.
- `tests/test_rules.py`: 19 small tests of the rules with made-up inputs (limits like exactly Rs 50,000, no PAN, GSTIN mismatch, maths within Rs 1, Indian number format). No API key needed.
- `tests/test_app.py`: 5 screen tests that sign in as each role and check the first page loads with the right content.

**Results**
- Answer key, live Claude: **12 of 12 invoices match**, extraction **96 of 96 fields (100%)**, target above 95%.
- Answer key, saved answers: 12 of 12.
- Rules and screens: 24 of 24 pass.

**Limits**
- Streamlit's tester cannot switch between pages built in `app.py`, so Review and Master data were checked by clicking through in Chrome instead.
- One live run is a snapshot: Claude can vary slightly between runs, so the live test is worth re-running after prompt or model changes.

**How to run**
```
python -m tests.test_against_expected            # free, saved answers
python -m tests.test_against_expected --live     # real Claude calls, a few cents
python -m unittest tests.test_rules tests.test_app -v
```

## Extraction eval (3 Dec 2026)

**What was built**
- `sample_data/eval/`: 10 harder invoices (made by `make_eval_invoices.py`) and their answer key `eval_expected.csv`. Challenges: tilted noisy scan, date in words, two pages, PAN/GSTIN only in the footer, PO number only inside the item text, DD/MM/YYYY date with total in words, PAN not printed, faint typewriter print, a discount line, paise with a round-off line.
- `tests/eval_extraction.py`: sends all 22 invoices (12 originals + 10 hard) to Claude, grades every field, and reports accuracy per invoice, per field, and consistency across runs. Saves answers so re-scoring is free, and logs every live run in `tests/eval_history.csv`.

**Results (claude-sonnet-5-5, 2 runs per invoice, 44 calls)**
- Originals: 192 of 192 fields (100%). Hard set: 220 of 220 fields (100%). Same answer both times for 22 of 22 invoices.
- Notable: Claude left PAN empty when it was not printed (did not guess it from the GSTIN), took the fee after discount, and turned "5th November 2026" and "25/11/2026" into the right dates.
- Grader check: planted mistakes (fee before discount, PAN guessed from GSTIN, day and month swapped) were all caught.

**Limits**
- These invoices are still generated, not real vendor invoices. Real ones (handwriting, stamps, photos at an angle) would be the next step.
- Two runs is a small sample for consistency.

## Design overhaul: P0, P1, P2 (4 Dec 2026)

Based on a senior-design review: organise each screen around the person's work, lead with what needs attention, and use one consistent visual system.

**P0: Review page rebuilt**
- A work queue at the top (problems first); click a row to open it. After sending or rejecting, the next invoice opens.
- Header card: vendor, amount, status, and each problem in plain words, with one-click fixes ("Use PO-2026-107" adds the PO, saves and re-checks).
- PDF shown at full width next to the fields (it was cut off before).
- Problems appear under the field they affect; fields a person changed are tagged "edited" with what Claude originally read (new `original_data` column).
- "We pay the vendor" box with TDS and the reason.
- One main button (Send for approval); Reject opens a pop-up that asks for a reason.
- TDS override moved out of Review (AP) into the Finance lead's approval details, where Finance actually works. (CLAUDE.md said "on the Review page"; changed because Review now belongs to the AP executive.)

**P1: Approvals and consistency**
- Approval cards show everything needed to decide: we-pay amount, total, TDS, waiting time, step (e.g. 2 of 2), PO tick, MSME tag. Approve in one click; Reject asks why; Details opens amounts, PO, chain, PDF and history.
- One format everywhere: ₹1,20,000, dates as 14 Nov 2026, the same status colours on tags and in tables. "Uploaded" is shown as "Ready to send".
- Short pop-up confirmations instead of banners; friendly empty screens with a next step.
- Sidebar shows each person's to-do count (e.g. "6 in your review queue, 5 with problems").

**P2: Dashboard and Master data**
- Dashboard: 4 equal headline cards, each with "Show these" to filter the table; new "Stuck in approval" list (who has each invoice and for how long); MSME deadlines side by side.
- Master data: readable labels (MSME Yes/No, "Not registered"), ₹ amounts, and a "Used" bar per PO.

**Bugs found and fixed while clicking through**
- Refreshing the browser on an inner page showed "Page not found"; now it shows sign-in and returns you to that page.
- Approval cards crashed (the waiting list did not include the step number).

**Tests**
- 25 of 25 rule and screen tests pass (new test: approving from the card). Answer key 12 of 12, eval 100% (saved answers).

## Demo mode: no Claude calls on the public app (4 Dec 2026)

**Why:** the public app must never use the owner's Claude account.

**How it works (`src/demo.py`)**
- If there is no API key on the server (the public Streamlit Cloud app), the app is in demo mode and never calls Claude. **Do not add ANTHROPIC_API_KEY to the Streamlit Cloud secrets.**
- Demo mode uses Claude's saved readings of the 22 sample invoices (`sample_data/claude_answers.json`). A sample is recognised by its exact file contents, so renamed copies still work. Any other PDF is refused and nothing is saved.
- Upload page in demo mode: a clear "Demo mode" note, a "Try a sample invoice" picker with one-click "Add this sample", and "please don't upload real invoices". The sidebar also says demo mode is on.
- Locally, with the `.env` key, live Claude reading works as before. `INVOICEFLOW_DEMO=1` forces demo mode for testing.
- The Claude client is now created only when a live reading is needed, so the app starts fine without a key.

**Tests:** `tests/test_demo.py` (4 tests) replaces the Claude call with one that fails the test if it is ever used, then adds a sample through the app: it works and Claude is never called. All 22 samples have saved answers; other PDFs are refused. Full suite: 29 of 29 pass. Also checked in Chrome.

## Bring your own key (5 Dec 2026)

**What:** on the public demo, a visitor can paste their own Anthropic API key to have Claude read any invoice live, billed to their account. The owner's key is still never on the server.

**Safety**
- Key box is masked; the key lives only in that visitor's browser session (gone when the tab closes). It is never written to the database, history, logs or a file. "Forget my key" clears it.
- A key that does not start with `sk-ant-` is caught before any call.
- If Claude rejects the key (or there is no credit), nothing is saved, so the shared demo does not fill with empty invoices.
- Uploads capped at 10 MB (`.streamlit/config.toml`).
- Warning shown: calls are billed to the visitor; demo data is shared, so no confidential invoices.

**Tests:** 4 new tests in `tests/test_demo.py`: a bad-looking key is caught, a key shows the upload box and is not stored anywhere in the database, "Forget my key" clears it, and `extract_invoice` sends the visitor's key (not the server's) to Claude. 33 of 33 pass. Checked in Chrome with a fake key (no real key typed into the browser).

**Update (5 Dec):** the sample picker was removed from the public Upload page. The highlighted box is now "Use your own Anthropic API key". So visitors without a key can still explore, the 12 sample invoices are loaded automatically in demo mode (6 clean ones sent to approvers, 6 with problems in the AP queue), and "Reset demo data" reloads them. No Claude calls are made for this.

**Update (5 Dec, later):** built-in invoices removed from the public app completely: nothing is preloaded, and Reset demo data leaves it empty. Visitors add invoices only with their own API key. (The sample PDFs stay in the repo for the tests and the eval.)

## Private workspaces on the public demo (5 Dec 2026)

**Problem:** every visitor shared one database, so anyone could see invoices other visitors uploaded.

**Fix**
- In demo mode, each browser tab gets its own private workspace: a separate database file (`workspaces/<random id>.db`) and upload folder (`uploads/<random id>/`). The id is a long random value nobody can guess.
- Every database call (including button actions) looks up the current visitor's workspace from their session (`db.set_path_resolver`), so data can never land in someone else's file.
- A workspace lasts for that tab's session; files untouched for 24 hours are deleted automatically. "Reset demo data" clears only your own workspace.
- On a laptop with a `.env` key (live mode), the normal single database is used, as before.
- The key box now reads: "Charges go to your Anthropic account. Your key and your invoices are private to you, never stored, and gone when you close this tab."

**Tests:** new two-visitor test: visitor A adds an invoice, visitor A sees it, visitor B does not, and both use separate databases, neither the shared one. The key test now checks the raw database files for the key. 34 of 34 pass.

## Money safety fixes (5 Dec 2026)

**1. Double approval:** an approver clicking Approve twice (or in two tabs) used to approve the step twice, and on the last step bill the PO twice. `routing.decide()` now only acts on a step that is active, undecided, and whose invoice is still Pending approval; otherwise it says "already decided" and changes nothing.

**2. Two invoices over-using one PO:** the PO balance used to count only fully approved invoices, so two invoices that each fit could together over-bill a PO.
- At Review, fees on invoices still waiting for approval now count against the PO ("committed"). The PO check message shows it, e.g. "PO ₹80,000, already billed ₹0, waiting for approval ₹75,000".
- At the final approval, a last check refuses the approval if the PO no longer has enough left, so a PO can never be over-billed. The approver sees "Can't approve ... Reject it, or ask for the PO to be increased."
- A blocked duplicate isn't new spending, so waiting money isn't counted against the PO for it (its only problem stays "Duplicate").
- Master data shows a "Waiting for approval" column per PO.

**Tests:** 4 new (double approval bills once; second invoice fails the PO check; final approval refused instead of over-billing; committed money in the PO check). 46 of 46 pass; answer key 12 of 12 (now using the same PO rule as the app); eval passes.
