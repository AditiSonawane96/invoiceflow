# InvoiceFlow privacy policy

_Last updated: 5 December 2026_

InvoiceFlow is a free portfolio demo of an invoice approval tool. It is not a commercial service. This page explains what happens to your information when you use the live demo at https://invoiceflow-mvp.streamlit.app.

## What we collect

- **Your Google name and email address**, when you sign in with Google. They are used only to give you your own private workspace, so you see your invoices and nobody else can. We do not use them for anything else.
- **The invoices you upload**, and what you do with them in the app (fields, approvals, history). They are stored in your private workspace.

We do **not** collect your Google password, contacts, files or any other Google data.

## Your Anthropic API key

If you paste your own Anthropic API key, it is used only to send the invoice you choose to Anthropic's Claude API so it can be read. Your key is kept only for your current browser session. It is **never saved** to the database, logs or any file, and **Forget my key** removes it immediately. Invoices sent to Claude are handled under [Anthropic's privacy policy](https://www.anthropic.com/legal/privacy).

## Where your data is stored

- The app runs on Streamlit Community Cloud.
- Your workspace is stored in a Postgres database hosted by Neon in the United States.
- Your workspace is identified by a scrambled (hashed) version of your email, not the email itself.

## Sharing

We do not sell, rent or share your information with anyone. There are no ads and no tracking. The only cookie is the one that keeps you signed in.

## Deleting your data

- **Reset demo data** (in Demo tools) deletes all invoices and history in your workspace.
- To have your workspace removed completely, open an issue at https://github.com/AditiSonawane96/invoiceflow/issues.

## Please don't upload confidential invoices

This is a demo. Use sample or made-up invoices only.

## Changes

If this policy changes, the date at the top will change. Questions: https://github.com/AditiSonawane96/invoiceflow/issues
