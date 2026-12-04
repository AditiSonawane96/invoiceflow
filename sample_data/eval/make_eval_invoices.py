# sample_data/eval/make_eval_invoices.py: creates 10 HARDER invoice PDFs for the eval,
# plus their answer key (eval_expected.csv).
#
# The 12 original samples are clean and computer-made. Real invoices are messier,
# so each of these has one "challenge": a tilted scan, a date written in words,
# two pages, a discount line, and so on.
#
# All data is fictional. Vendors and POs come from the existing sample master data.
# The PDFs are drawn as images with Pillow (already installed with Streamlit),
# which also makes them look like scans, as many real invoices are.
#
# Run from the project folder:  python sample_data/eval/make_eval_invoices.py

import csv
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "invoices"
FONTS = Path("/System/Library/Fonts/Supplemental")

# A4 page at 150 dots per inch
PAGE_W, PAGE_H = 1240, 1754

BUYER = ["Bill To", "Kavya Creative Agency Pvt Ltd", "Baner Road, Pune, Maharashtra 411045",
         "GSTIN: 27AAKCK4321D1Z8"]

# Vendor details as printed on their invoices (from vendors.csv)
VENDORS = {
    "V001": ("PixelCraft Studio Pvt Ltd", "Kothrud, Pune, Maharashtra", "AABCP1234K", "27AABCP1234K1Z5"),
    "V002": ("Priya Sharma (Freelance Designer)", "Andheri, Mumbai, Maharashtra", "BXKPS4321L", None),
    "V003": ("CloudNest IT Services LLP", "Whitefield, Bengaluru, Karnataka", "AAJFC5678M", "29AAJFC5678M1Z2"),
    "V004": ("BrightPrint Solutions", "Hadapsar, Pune, Maharashtra", "AAGFB2468N", "27AAGFB2468N1ZX"),
    "V005": ("Rahul Mehta Consulting", "Viman Nagar, Pune, Maharashtra", "CQRPM1357P", "27CQRPM1357P1Z9"),
    "V006": ("EventWorks India Pvt Ltd", "Saket, New Delhi, Delhi", "AACCE9753Q", "07AACCE9753Q1Z4"),
}


# Indian number format with 2 decimals, e.g. 120000 -> "1,20,000.00"
def inr(value):
    whole, dec = f"{value:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    return f"{whole}.{dec}"


def font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


# ---------- The 10 invoices ----------
# Each one: what to print, how it should look, and the correct answers (expected).
INVOICES = [
    dict(file="E01_pixelcraft_tilted_scan.pdf", vendor="V001", challenge="tilted, noisy scan",
         number="PC/2026/061", date_printed="20-11-2026", date="2026-11-20", po="PO-2026-101",
         items=[("Social media creatives (Nov)", "998391", 30000)], fee=30000, cgst=2700, sgst=2700, igst=0,
         total=35400, style=dict(rotate=1.8, noise=True, blur=True, grey=True)),
    dict(file="E02_rahulmehta_date_in_words.pdf", vendor="V005", challenge="date written in words",
         number="RMC-2026-11", date_printed="5th November 2026", date="2026-11-05", po="PO-2026-105",
         items=[("Strategy workshop (1 day)", "998311", 18000)], fee=18000, cgst=1620, sgst=1620, igst=0,
         total=21240),
    dict(file="E03_cloudnest_two_pages.pdf", vendor="V003", challenge="two pages, totals on page 2",
         number="CN-INV-791", date_printed="18-11-2026", date="2026-11-18", po="PO-2026-103",
         items=[("Cloud hosting (Nov)", "998315", 25000), ("Backup and monitoring", "998315", 20000),
                ("Support hours (10 h)", "998316", 15000)],
         fee=60000, cgst=0, sgst=0, igst=10800, total=70800, style=dict(two_pages=True)),
    dict(file="E04_eventworks_ids_in_footer.pdf", vendor="V006", challenge="PAN and GSTIN only in small footer",
         number="EW/26/318", date_printed="21 Nov 2026", date="2026-11-21", po="PO-2026-106",
         items=[("Client meet venue setup", "998596", 45000)], fee=45000, cgst=0, sgst=0, igst=8100,
         total=53100, style=dict(ids_in_footer=True)),
    dict(file="E05_brightprint_po_in_description.pdf", vendor="V004", challenge="PO number only inside item text",
         number="BP/131", date_printed="24-11-2026", date="2026-11-24", po="PO-2026-104",
         items=[("Flyer reprint as per PO-2026-104", "998912", 4000)], fee=4000, cgst=360, sgst=360, igst=0,
         total=4720, style=dict(po_in_items=True)),
    dict(file="E06_priya_ddmmyyyy_words.pdf", vendor="V002", challenge="DD/MM/YYYY date, total in words, no GST",
         number="PS-014", date_printed="25/11/2026", date="2026-11-25", po="PO-2026-102",
         items=[("Illustration set (4 pieces)", "998391", 12500)], fee=12500, cgst=0, sgst=0, igst=0,
         total=12500, style=dict(words="Rupees Twelve Thousand Five Hundred Only")),
    dict(file="E07_pixelcraft_no_pan_line.pdf", vendor="V001", challenge="PAN not printed (only GSTIN)",
         number="PC/2026/064", date_printed="26-11-2026", date="2026-11-26", po="PO-2026-107",
         items=[("Brand guideline update", "998391", 20000)], fee=20000, cgst=1800, sgst=1800, igst=0,
         total=23600, style=dict(no_pan=True)),
    dict(file="E08_eventworks_faint_print.pdf", vendor="V006", challenge="faint, small typewriter print",
         number="EW/26/322", date_printed="27-11-2026", date="2026-11-27", po="PO-2026-106",
         items=[("Stage lighting add-on", "998596", 9500)], fee=9500, cgst=0, sgst=0, igst=1710,
         total=11210, style=dict(faint=True)),
    dict(file="E09_brightprint_discount.pdf", vendor="V004", challenge="discount line: fee is after discount",
         number="BP/133", date_printed="28-11-2026", date="2026-11-28", po="PO-2026-104",
         items=[("Catalogue printing (500 copies)", "998912", 40000), ("Lamination", "998912", 20000)],
         fee=55000, cgst=4950, sgst=4950, igst=0, total=64900, style=dict(discount=5000)),
    dict(file="E10_rahulmehta_round_off.pdf", vendor="V005", challenge="paise and a round-off line",
         number="RMC-2026-12", date_printed="30-11-2026", date="2026-11-30", po="PO-2026-105",
         items=[("Advisory retainer (Nov)", "998311", 33333)], fee=33333, cgst=2999.97, sgst=2999.97, igst=0,
         total=39333, style=dict(round_off=0.06)),
]


# ---------- Drawing ----------

# Draw one invoice and return a list of page images
def draw_invoice(inv):
    style = inv.get("style", {})
    name, address, pan, gstin = VENDORS[inv["vendor"]]
    ink = (150, 150, 150) if style.get("faint") else (20, 20, 20)
    body = font("Courier New.ttf", 22) if style.get("faint") else font("Arial.ttf", 24)
    bold = font("Courier New Bold.ttf", 24) if style.get("faint") else font("Arial Bold.ttf", 26)
    big = font("Arial Bold.ttf", 40)
    small = font("Arial.ttf", 18)

    pages = [Image.new("RGB", (PAGE_W, PAGE_H), "white")]
    d = ImageDraw.Draw(pages[0])
    x, y = 90, 90

    # Vendor header (IDs printed here unless they belong in the footer)
    d.text((x, y), name, font=big, fill=ink)
    y += 60
    d.text((x, y), address, font=body, fill=ink)
    y += 34
    if not style.get("ids_in_footer"):
        if pan and not style.get("no_pan"):
            d.text((x, y), f"PAN: {pan}", font=body, fill=ink)
            y += 34
        if gstin:
            d.text((x, y), f"GSTIN: {gstin}", font=body, fill=ink)
            y += 34
    d.text((PAGE_W - 420, 90), "TAX INVOICE" if gstin else "INVOICE", font=big, fill=ink)

    # Invoice details on the right
    meta = [("Invoice No", inv["number"]), ("Date", inv["date_printed"])]
    if not style.get("po_in_items"):
        meta.append(("PO Ref" if inv["vendor"] == "V002" else "PO Number", inv["po"]))
    my = 160
    for label, value in meta:
        d.text((PAGE_W - 420, my), f"{label}: {value}", font=body, fill=ink)
        my += 34

    # Buyer
    y = max(y, my) + 40
    for i, line in enumerate(BUYER):
        d.text((x, y), line, font=bold if i == 0 else body, fill=ink)
        y += 32

    # Line items table
    y += 30
    d.line((x, y, PAGE_W - 90, y), fill=ink, width=2)
    d.text((x, y + 10), "Description", font=bold, fill=ink)
    d.text((760, y + 10), "SAC", font=bold, fill=ink)
    d.text((PAGE_W - 300, y + 10), "Amount (Rs)", font=bold, fill=ink)
    y += 50
    d.line((x, y, PAGE_W - 90, y), fill=ink, width=1)
    for desc, sac, amount in inv["items"]:
        y += 14
        d.text((x, y), desc, font=body, fill=ink)
        d.text((760, y), sac, font=body, fill=ink)
        d.text((PAGE_W - 300, y), inr(amount), font=body, fill=ink)
        y += 34
    d.line((x, y + 10, PAGE_W - 90, y + 10), fill=ink, width=1)

    # Two-page invoices: totals go on a new page
    if style.get("two_pages"):
        d.text((x, PAGE_H - 120), "Continued on page 2", font=small, fill=ink)
        d.text((PAGE_W - 250, PAGE_H - 120), "Page 1 of 2", font=small, fill=ink)
        pages.append(Image.new("RGB", (PAGE_W, PAGE_H), "white"))
        d = ImageDraw.Draw(pages[1])
        d.text((x, 90), f"{name}  |  Invoice {inv['number']} (continued)", font=bold, fill=ink)
        y = 170

    # Totals block
    y += 40
    rows = []
    if style.get("discount"):
        rows.append(("Gross amount", inv["fee"] + style["discount"]))
        rows.append(("Less: discount", -style["discount"]))
        rows.append(("Taxable value", inv["fee"]))
    else:
        rows.append(("Subtotal (fee)", inv["fee"]))
    if inv["cgst"]:
        rows += [("CGST @ 9%", inv["cgst"]), ("SGST @ 9%", inv["sgst"])]
    if inv["igst"]:
        rows.append(("IGST @ 18%", inv["igst"]))
    if style.get("round_off"):
        rows.append(("Round off", style["round_off"]))
    for label, value in rows:
        d.text((660, y), label, font=body, fill=ink)
        text = ("-" + inr(-value)) if value < 0 else inr(value)
        d.text((PAGE_W - 300, y), text, font=body, fill=ink)
        y += 36
    d.line((660, y + 4, PAGE_W - 90, y + 4), fill=ink, width=2)
    d.text((660, y + 16), "Total", font=bold, fill=ink)
    d.text((PAGE_W - 300, y + 16), inr(inv["total"]), font=bold, fill=ink)
    y += 80
    if style.get("words"):
        d.text((x, y), f"Amount in words: {style['words']}", font=body, fill=ink)
        y += 40

    # Footer: payment note, and vendor IDs for the "ids in footer" layout
    footer_y = PAGE_H - 200
    d.text((x, footer_y), "Payment terms: 30 days from acceptance. Bank details on file with the buyer.",
           font=small, fill=ink)
    if style.get("ids_in_footer"):
        d.text((x, footer_y + 30), f"{name}  |  PAN {pan}  |  GSTIN {gstin}  |  {address}", font=small, fill=ink)
    if style.get("two_pages"):
        d.text((PAGE_W - 250, PAGE_H - 120), "Page 2 of 2", font=small, fill=ink)

    # "Scan" effects
    out = []
    for page in pages:
        if style.get("noise"):
            random.seed(7)
            px = page.load()
            for _ in range(60000):
                px[random.randrange(PAGE_W), random.randrange(PAGE_H)] = (170, 170, 170)
        if style.get("blur"):
            page = page.filter(ImageFilter.GaussianBlur(0.8))
        if style.get("grey"):
            page = Image.blend(page, Image.new("RGB", page.size, (232, 228, 218)), 0.25)
        if style.get("rotate"):
            page = page.rotate(style["rotate"], expand=False, fillcolor=(235, 232, 225))
        out.append(page)
    return out


def main():
    OUT_DIR.mkdir(exist_ok=True)
    for inv in INVOICES:
        pages = draw_invoice(inv)
        pages[0].save(OUT_DIR / inv["file"], save_all=True, append_images=pages[1:], resolution=150)

    # The answer key: what Claude should read from each PDF.
    # PAN is empty for E07 because it is not printed (the prompt says null if missing).
    with open(HERE / "eval_expected.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "challenge", "vendor_id", "pan", "gstin", "invoice_number", "invoice_date",
                         "po_number", "fee", "cgst", "sgst", "igst", "total_on_invoice"])
        for inv in INVOICES:
            _, _, pan, gstin = VENDORS[inv["vendor"]]
            if inv.get("style", {}).get("no_pan"):
                pan = ""
            writer.writerow([inv["file"], inv["challenge"], inv["vendor"], pan, gstin or "", inv["number"],
                             inv["date"], inv["po"], inv["fee"], inv["cgst"], inv["sgst"], inv["igst"],
                             inv["total"]])
    print(f"Wrote {len(INVOICES)} PDFs to {OUT_DIR} and eval_expected.csv")


if __name__ == "__main__":
    main()
