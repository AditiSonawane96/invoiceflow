# src/extract.py: send an invoice PDF to Claude and get the fields back as a dict.
#
# How it works:
#   1. Read the PDF file and convert it to base64 text (the API needs it in this form)
#   2. Send it to Claude with instructions to reply with JSON only
#   3. Turn Claude's JSON reply into a Python dict
#   4. If anything goes wrong, return the raw text and an error so the app
#      can mark the invoice "Needs review" instead of crashing
#
# Try it from the terminal:  python -m src.extract sample_data/invoices/01_pixelcraft_good.pdf

import base64
import json
import sys

import anthropic
from dotenv import load_dotenv

# Load ANTHROPIC_API_KEY from the .env file into the environment.
# The Anthropic client below reads it from there automatically.
load_dotenv()

# The model named in CLAUDE.md
MODEL = "claude-sonnet-5-5"

# The exact fields we want back. Keeping them in one list means the prompt
# and the "fill in missing keys" step below always stay in sync.
FIELDS = [
    "vendor_name",
    "pan",
    "gstin",
    "invoice_number",
    "invoice_date",
    "po_number",
    "fee_amount",
    "cgst",
    "sgst",
    "igst",
    "total_amount",
]

# Instructions for Claude. Clear rules here mean fewer surprises in the reply.
PROMPT = f"""You are reading an Indian vendor invoice for an Accounts Payable team.
Extract these fields and reply with ONLY a JSON object, no other text:
{", ".join(FIELDS)}

Rules:
- Use null for any field that is not on the invoice.
- invoice_date must be in YYYY-MM-DD format.
- Amounts must be plain numbers: no commas, no currency symbols (e.g. 141600, not "Rs 1,41,600").
- fee_amount is the taxable service fee before GST.
- cgst, sgst and igst are the GST amounts charged. Use 0 if a GST line is shown as zero, null if it is not on the invoice at all.
- Copy pan, gstin, invoice_number and po_number exactly as printed.
- vendor_name is the company issuing the invoice (the seller), not the buyer."""


# Create one Claude client for the whole app. It picks up the API key from the environment.
# The Claude client is created the first time it is needed (not at start-up),
# so the app still runs on a server with no API key (demo mode, see src/demo.py).
_client = None


def get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


# Claude sometimes wraps JSON in ```json ... ``` code fences.
# This removes them so json.loads() can read the text.
def _strip_code_fences(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


# Main function: give it a path to a PDF, get back a result dict:
#   {"ok": True,  "data": {...fields...}, "raw": "<Claude's reply>", "error": None}
#   {"ok": False, "data": None,           "raw": "<reply or ''>",    "error": "<what went wrong>"}
#   api_key: a visitor's own key ("bring your own key" on the public demo).
#            None means use the key from .env. The key is only passed to Claude,
#            never stored or printed.
def extract_invoice(pdf_path, api_key=None):
    # A visitor's key gets its own client for this one call; otherwise reuse the .env client
    client = anthropic.Anthropic(api_key=api_key) if api_key else get_client()

    # Step 1: read the PDF and encode it as base64 text
    with open(pdf_path, "rb") as f:
        pdf_base64 = base64.standard_b64encode(f.read()).decode("utf-8")

    # Step 2: call Claude. The PDF goes in a "document" block, followed by our instructions.
    # The fallbacks setting means: if this model declines the request for safety
    # reasons, the API automatically retries on a suitable fallback model.
    try:
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            # "medium" effort: enough care for accurate numbers without being slow
            output_config={"effort": "medium"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "document",
                            "source": {
                                "type": "base64",
                                "media_type": "application/pdf",
                                "data": pdf_base64,
                            },
                        },
                        {"type": "text", "text": PROMPT},
                    ],
                }
            ],
        )
    # Handle the common API errors with a plain explanation for the user
    except anthropic.AuthenticationError:
        if api_key:
            return _failure("", "That API key was not accepted. Check it and try again.")
        return _failure("", "API key was rejected. Check ANTHROPIC_API_KEY in .env.")
    except anthropic.RateLimitError:
        return _failure("", "Too many requests right now. Wait a minute and try again.")
    except anthropic.APIConnectionError:
        return _failure("", "Could not reach the Claude API. Check your internet connection.")
    except anthropic.APIStatusError as e:
        return _failure("", f"Claude API error ({e.status_code}): {e.message}")

    # Collect the text parts of the reply (the response can also contain other block types)
    raw_text = "".join(block.text for block in response.content if block.type == "text")

    # Check why Claude stopped before trusting the reply
    if response.stop_reason == "refusal":
        return _failure(raw_text, "Claude declined to read this document.")
    if response.stop_reason == "max_tokens":
        return _failure(raw_text, "Reply was cut off before it finished.")

    # Step 3: turn the JSON text into a Python dict
    try:
        data = json.loads(_strip_code_fences(raw_text))
    except json.JSONDecodeError:
        return _failure(raw_text, "Claude's reply was not valid JSON.")
    if not isinstance(data, dict):
        return _failure(raw_text, "Claude's reply was JSON but not an object.")

    # Keep only the fields we asked for, and add any missing ones as None
    # so the rest of the app can rely on every key being present.
    data = {field: data.get(field) for field in FIELDS}
    return {"ok": True, "data": data, "raw": raw_text, "error": None}


# Small helper to build a "something went wrong" result in one consistent shape
def _failure(raw_text, message):
    return {"ok": False, "data": None, "raw": raw_text, "error": message}


# Lets you test extraction from the terminal on any PDF:
#   python -m src.extract sample_data/invoices/01_pixelcraft_good.pdf
if __name__ == "__main__":
    result = extract_invoice(sys.argv[1])
    if result["ok"]:
        print(json.dumps(result["data"], indent=2))
    else:
        print("FAILED:", result["error"])
        print("Raw reply:", result["raw"])
