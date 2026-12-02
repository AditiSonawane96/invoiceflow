# InvoiceFlow sample data

All companies, PANs, GSTINs and invoices are fictional, made for the InvoiceFlow portfolio demo.

- `invoices/`: 12 invoice PDFs. Files 01 to 06 are clean; 07 to 12 each contain one problem the app must catch.
- `vendors.csv`: vendor master (PAN, GSTIN, MSME status, service type for TDS)
- `purchase_orders.csv`: open POs with amount already billed
- `expected_results.csv`: answer key for testing (expected status, issue, approvers, TDS, net payable)

Buyer: Kavya Creative Agency Pvt Ltd, Pune (Maharashtra). Vendors in Maharashtra charge CGST + SGST; vendors in other states charge IGST.
