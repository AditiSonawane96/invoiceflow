# Friendly message when Claude can't read a file

_Short design, 5 Dec 2026. Size: small change._

## Intent
When Claude can't read an uploaded invoice (no API credit, bad key, too many requests, Anthropic unreachable, or anything else), the person sees one plain message instead of a raw API error. Goal: build the right product, not a recruiter demo.

## The change
- **One message for every failure:** "Claude couldn't read your file. Please try again later."
- **Technical details** (the raw reason, e.g. "credit balance too low") stay available under a collapsed "Technical details" toggle, for whoever is debugging. Not shown by default.
- **Behaviour otherwise unchanged:**
  - Public app (visitor's own key): nothing is saved when reading fails.
  - Laptop (`.env` key): the invoice is still saved with empty fields as "Needs review", so the fields can be typed in by hand.
- **Tests:** fake each failure type (no credit, rejected key, rate limit, connection error, other) and check the same plain message appears and nothing is saved on the public app. No real API calls.

## Approaches considered
- **A. One message per cause plus a catch-all:** tells the person what to do (e.g. "add credit"). Not chosen.
- **B. One generic message (chosen by Aditi):** simplest and consistent; the cause is still available under Technical details.

## Non-goals
- Treating "AI unavailable" as a full product state (queueing invoices to be read later, alerting the budget owner). Parked as a V2 idea.
