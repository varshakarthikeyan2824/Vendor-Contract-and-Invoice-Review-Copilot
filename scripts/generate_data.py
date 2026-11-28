"""Generate synthetic contracts, invoices and the golden set (deterministic).

Run:  python scripts/generate_data.py
Outputs: data/contracts/*.pdf, data/invoices/*, data/contracts_meta.json, golden/golden_set.json
All vendors and figures are fictional. Currency: INR. GST 18%.
"""

import json
import random
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_DIR, INVOICE_DIR, GOLDEN_DIR = (
    ROOT / "data/contracts",
    ROOT / "data/invoices",
    ROOT / "golden",
)
CONTROLLER_THRESHOLD = 500000
GST = 0.18
TODAY = date(2026, 11, 27)
random.seed(42)
styles = getSampleStyleSheet()

# (ref, vendor, dept, effective, expiry, layout, items[(desc, unit, rate)], cap, terms)
# The volume cap always applies to items[0], per calendar month.
CONTRACTS = [
    (
        "MSA-Nimbus-2026",
        "Nimbus Cloud Services Pvt Ltd",
        "IT",
        "2026-01-01",
        "2026-12-31",
        "A",
        [
            ("Cloud hosting - standard instance", "instance-month", 12500),
            ("Managed backup", "TB-month", 3200),
            ("Premium support", "hour", 1800),
        ],
        40,
        30,
    ),
    (
        "MSA-Brightwave-2026",
        "Brightwave Software Pvt Ltd",
        "IT",
        "2026-04-01",
        "2027-03-31",
        "B",
        [
            ("Enterprise software licence", "seat-month", 2400),
            ("Onboarding assistance", "hour", 2200),
        ],
        250,
        45,
    ),
    (
        "MSA-Corelink-2025",
        "Corelink Networks Pvt Ltd",
        "IT",
        "2025-11-01",
        "2026-10-31",
        "A",
        [("WAN link 100 Mbps", "link-month", 18000), ("Network engineer", "hour", 2500)],
        12,
        30,
    ),
    (
        "SVC-GreenLeaf-2026",
        "GreenLeaf Cleaning Services",
        "Facilities",
        "2026-01-01",
        "2026-12-31",
        "B",
        [("Daily cleaning visit", "visit", 4500), ("Deep cleaning session", "session", 21000)],
        60,
        30,
    ),
    (
        "SVC-SafeGuard-2026",
        "SafeGuard Security Pvt Ltd",
        "Facilities",
        "2026-03-01",
        "2027-02-28",
        "A",
        [("Security guard shift", "shift", 1650), ("CCTV monitoring", "camera-month", 900)],
        300,
        45,
    ),
    (
        "SVC-ClearAir-2025",
        "ClearAir HVAC Solutions",
        "Facilities",
        "2025-07-01",
        "2026-06-30",
        "B",
        [("HVAC service visit", "unit-visit", 3800), ("Filter replacement", "filter", 650)],
        80,
        30,
    ),
    (
        "SVC-Apex-2026",
        "Apex Logistics Pvt Ltd",
        "Operations",
        "2026-02-01",
        "2027-01-31",
        "A",
        [("Full truckload Chennai-Bengaluru", "trip", 38000), ("Warehousing", "pallet-month", 420)],
        25,
        60,
    ),
    (
        "SUP-SteelBridge-2026",
        "SteelBridge Packaging Ltd",
        "Operations",
        "2026-01-01",
        "2026-09-30",
        "B",
        [("Corrugated cartons (batch of 1000)", "batch", 14500), ("Pallet wrap", "roll", 380)],
        90,
        30,
    ),
]
UNKNOWN = [
    ("Zenith Office Supplies", "Facilities", "Printer paper A4 (carton)", "carton", 2100),
    ("Orbit Staffing Services", "Operations", "Temporary staff", "day", 1400),
    ("Pinnacle Print House", "IT", "Printed manuals", "copy", 260),
]

LAYOUTS = {  # clause numbers per layout
    "A": {"term": 2, "rates": 3, "cap": 4, "pay": 5},
    "B": {"term": 3, "rates": 4, "cap": 5, "pay": 6},
}


def money(x: float) -> str:
    return f"{x:,.2f}"


def contract_meta(c):
    ref, vendor, dept, eff, exp, lay, items, cap, terms = c
    n = LAYOUTS[lay]
    return {
        "ref": ref,
        "vendor": vendor,
        "department": dept,
        "effective": eff,
        "expiry": exp,
        "cap": cap,
        "cap_item": items[0][0],
        "cap_unit": items[0][1],
        "payment_days": terms,
        "items": [{"description": d, "unit": u, "rate": r} for d, u, r in items],
        "clauses": {
            "validity": f"Clause {n['term']} Term and Validity",
            "rates": f"Clause {n['rates']} Rates and Taxes",
            "volume_cap": f"Clause {n['cap']} Volume Cap",
            "payment_terms": f"Clause {n['pay']} Payment Terms",
        },
    }


def write_contract(c):
    ref, vendor, dept, eff, exp, lay, items, cap, terms = c
    n, body = LAYOUTS[lay], []
    h, p = styles["Heading2"], styles["BodyText"]
    body += [
        Paragraph(f"MASTER SERVICES AGREEMENT {ref}", styles["Title"]),
        Paragraph(
            f'Between Fieldstone Manufacturing Ltd ("Client") and {vendor} '
            f'("Supplier"). Department: {dept}.',
            p,
        ),
        Spacer(1, 8),
    ]
    body += [
        Paragraph("Clause 1 Definitions and Scope", h),
        Paragraph(
            "1.1 This Agreement governs the goods and services listed in the rate table "
            f"supplied to the {dept} department of the Client.",
            p,
        ),
    ]
    if lay == "B":
        body += [
            Paragraph("Clause 2 Services", h),
            Paragraph(
                "2.1 The Supplier shall perform services with reasonable skill and care "
                "and in line with the service levels agreed in writing.",
                p,
            ),
        ]
    body += [
        Paragraph(f"Clause {n['term']} Term and Validity", h),
        Paragraph(
            f"{n['term']}.1 This Agreement takes effect on {eff} and remains valid until {exp}.", p
        ),
        Paragraph(
            f"{n['term']}.2 Invoices dated after {exp} are not payable under this "
            "Agreement unless it is renewed in writing.",
            p,
        ),
    ]
    rows = [["Item", "Unit", "Rate (INR)"]] + [[d, u, money(r)] for d, u, r in items]
    t = Table(rows, hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ]
        )
    )
    body += [
        Paragraph(f"Clause {n['rates']} Rates and Taxes", h),
        Paragraph(f"{n['rates']}.1 The Supplier shall charge only the following rates:", p),
        t,
        Spacer(1, 6),
        Paragraph(
            f"{n['rates']}.2 GST at 18% applies on the subtotal. No other surcharges "
            "are permitted.",
            p,
        ),
        Paragraph(f"Clause {n['cap']} Volume Cap", h),
        Paragraph(
            f"{n['cap']}.1 The Supplier shall not invoice more than {cap} "
            f"{items[0][1]} of '{items[0][0]}' in any calendar month without prior "
            "written approval from the Client.",
            p,
        ),
        Paragraph(f"Clause {n['pay']} Payment Terms", h),
        Paragraph(f"{n['pay']}.1 Invoices are payable within {terms} days of the invoice date.", p),
        Paragraph(f"Clause {n['pay'] + 1} Confidentiality and Termination", h),
        Paragraph(
            "Each party shall keep the terms of this Agreement confidential. Either "
            "party may terminate on 60 days' written notice.",
            p,
        ),
    ]
    SimpleDocTemplate(str(CONTRACT_DIR / f"{ref}.pdf"), pagesize=A4).build(body)


def write_invoice_pdf(path, inv, hide=()):
    p = styles["BodyText"]
    dept_line = f"Cost Centre: {inv['department']}"
    num = "" if "invoice_number" in hide else inv["invoice_number"]
    body = [
        Paragraph(inv["vendor"], styles["Title"]),
        Paragraph("TAX INVOICE", styles["Heading2"]),
        Paragraph(f"Invoice No: {num}", p),
        Paragraph(f"Date: {inv['invoice_date']}", p),
        Paragraph(f"Bill To: Fieldstone Manufacturing Ltd - {dept_line}", p),
        Spacer(1, 8),
    ]
    rows = [["Description", "Qty", "Unit", "Rate", "Amount"]]
    for ln in inv["lines"]:
        rows.append(
            [
                ln["description"],
                ln["quantity"],
                ln["unit"],
                money(ln["unit_rate"]),
                money(ln["amount"]),
            ]
        )
    total = "" if "total" in hide else money(inv["total"])
    rows += [
        ["", "", "", "Subtotal", money(inv["subtotal"])],
        ["", "", "", "GST 18%", money(inv["tax"])],
        ["", "", "", "TOTAL", total],
    ]
    t = Table(rows, hAlign="LEFT")
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, 3), 0.5, colors.grey)]))
    SimpleDocTemplate(str(path), pagesize=A4).build(body + [t])


def write_invoice_png(path, inv):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    img = Image.new("RGB", (900, 700), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
    except OSError:
        f = ImageFont.load_default()
    y = 30
    for line in (
        [
            inv["vendor"],
            "TAX INVOICE",
            f"Invoice No: {inv['invoice_number']}",
            f"Date: {inv['invoice_date']}",
            f"Cost Centre: {inv['department']}",
            "",
        ]
        + [
            f"{ln['description']}  {ln['quantity']} x {ln['unit_rate']} = {ln['amount']}"
            for ln in inv["lines"]
        ]
        + [f"TOTAL {inv['total']}"]
    ):
        d.text((40, y), line, fill="black", font=f)
        y += 38
    img.filter(ImageFilter.GaussianBlur(5)).save(path)


def build(vendor, dept, dep_items, qtys, rates, dt, number, rate_override=None):
    lines = []
    for (desc, unit, _r), q, r in zip(dep_items, qtys, rates, strict=False):
        lines.append(
            {
                "description": desc,
                "quantity": q,
                "unit": unit,
                "unit_rate": r,
                "amount": round(q * r, 2),
            }
        )
    sub = round(sum(x["amount"] for x in lines), 2)
    tax = round(sub * GST, 2)
    return {
        "vendor": vendor,
        "department": dept,
        "invoice_number": number,
        "invoice_date": dt.isoformat(),
        "lines": lines,
        "subtotal": sub,
        "tax": tax,
        "total": round(sub + tax, 2),
    }


def rand_date(a: date, b: date) -> date:
    return a + timedelta(days=random.randint(0, (b - a).days))


def main():
    for d in (CONTRACT_DIR, INVOICE_DIR, GOLDEN_DIR):
        d.mkdir(parents=True, exist_ok=True)
    metas = [contract_meta(c) for c in CONTRACTS]
    for c in CONTRACTS:
        write_contract(c)
    (ROOT / "data/contracts_meta.json").write_text(json.dumps(metas, indent=2))

    golden, counter = [], {"n": 1000}

    def emit(inv, category, status, findings, meta=None, fmt="pdf", hide=()):
        counter["n"] += 1
        fname = f"INV-{counter['n']}_{category}.{fmt}"
        (write_invoice_png if fmt == "png" else write_invoice_pdf)(
            INVOICE_DIR / fname, inv
        ) if fmt == "png" else write_invoice_pdf(INVOICE_DIR / fname, inv, hide)
        golden.append(
            {
                "file": fname,
                "category": category,
                "department": inv["department"],
                "contract_ref": meta["ref"] if meta else None,
                "expected_status": status,
                "expected_findings": findings,
                "needs_controller": inv["total"] >= CONTROLLER_THRESHOLD,
                "expected_extraction": inv,
            }
        )

    def pick(valid_only=True, expired=False):
        today = [m for m in metas if (m["expiry"] < "2026-11-01") == expired]
        return random.choice(today)

    def items_of(m):
        return [(i["description"], i["unit"], i["rate"]) for i in m["items"]]

    def clean_invoice(m, num, rate_bump=None, qty0=None):
        its = items_of(m)
        n_lines = random.randint(1, len(its))
        its = its[:n_lines]
        lo = max(m["effective"], "2026-01-01")
        dt = rand_date(date.fromisoformat(lo), min(TODAY, date.fromisoformat(m["expiry"])))
        qtys = [qty0 if qty0 else random.randint(2, int(m["cap"] * 0.8))] + [
            random.randint(2, 20) for _ in its[1:]
        ]
        rates = [r for _, _, r in its]
        if rate_bump:
            rates[0] = round(rates[0] * (1 + rate_bump))
        return build(m["vendor"], m["department"], its, qtys, rates, dt, num), dt

    # 14 clean
    active = [m for m in metas if m["expiry"] >= "2026-11-01"]
    for i in range(14):
        m = active[i % len(active)]
        inv, _ = clean_invoice(m, f"{m['ref'][4:7].upper()}/{random.randint(100, 999)}")
        emit(inv, "clean", "clean", [], m)

    # 6 wrong rate
    for i in range(6):
        m = active[(i + 1) % len(active)]
        bump = random.choice([0.05, 0.08, 0.10, 0.12, 0.15])
        inv, _ = clean_invoice(m, f"WR/{random.randint(100, 999)}", rate_bump=bump)
        ln = inv["lines"][0]
        exp_rate = m["items"][0]["rate"]
        emit(
            inv,
            "wrong_rate",
            "flagged",
            [
                {
                    "type": "wrong_rate",
                    "citation": f"{m['ref']}, {m['clauses']['rates']}",
                    "expected_rate": exp_rate,
                    "actual_rate": ln["unit_rate"],
                    "overbilled_amount": round((ln["unit_rate"] - exp_rate) * ln["quantity"], 2),
                }
            ],
            m,
        )

    # 4 over cap
    for i in range(4):
        m = active[(i + 2) % len(active)]
        q = m["cap"] + random.randint(3, 15)
        inv, _ = clean_invoice(m, f"OC/{random.randint(100, 999)}", qty0=q)
        emit(
            inv,
            "over_cap",
            "flagged",
            [
                {
                    "type": "over_cap",
                    "citation": f"{m['ref']}, {m['clauses']['volume_cap']}",
                    "cap": m["cap"],
                    "actual_quantity": q,
                }
            ],
            m,
        )

    # 4 expired (invoice dated after expiry)
    expired = [m for m in metas if m["expiry"] < "2026-11-01"]
    for i, dt in enumerate(
        [date(2026, 11, 12), date(2026, 11, 20), date(2026, 8, 14), date(2026, 10, 9)]
    ):
        m = expired[i % len(expired)] if i != 3 else expired[2]
        its = items_of(m)[:2]
        inv = build(
            m["vendor"],
            m["department"],
            its,
            [random.randint(2, 10), 5],
            [r for _, _, r in its],
            max(dt, date.fromisoformat(m["expiry"]) + timedelta(10)),
            f"EX/{random.randint(100, 999)}",
        )
        emit(
            inv,
            "expired",
            "flagged",
            [
                {
                    "type": "expired",
                    "citation": f"{m['ref']}, {m['clauses']['validity']}",
                    "contract_expiry": m["expiry"],
                }
            ],
            m,
        )

    # 4 arithmetic (2 wrong grand total, 2 wrong line amount)
    for i in range(4):
        m = active[(i + 3) % len(active)]
        inv, _ = clean_invoice(m, f"AR/{random.randint(100, 999)}")
        if i < 2:
            inv["total"] = round(inv["total"] + random.choice([4500, 7350, 12000]), 2)
        else:
            inv["lines"][0]["amount"] = round(inv["lines"][0]["amount"] + 6000, 2)
            inv["subtotal"] = round(sum(x["amount"] for x in inv["lines"]), 2)
            inv["tax"] = round(inv["subtotal"] * GST, 2)
            inv["total"] = round(inv["subtotal"] + inv["tax"], 2)
        emit(
            inv,
            "arithmetic",
            "flagged",
            [{"type": "arithmetic", "citation": f"{m['ref']}, {m['clauses']['rates']}"}],
            m,
        )

    # 3 unknown vendor
    for vendor, dept, desc, unit, rate in UNKNOWN:
        inv = build(
            vendor,
            dept,
            [(desc, unit, rate)],
            [random.randint(5, 30)],
            [rate],
            rand_date(date(2026, 9, 1), TODAY),
            f"UV/{random.randint(100, 999)}",
        )
        emit(inv, "unknown_vendor", "flagged", [{"type": "unknown_vendor", "citation": None}])

    # 2 low quality: blurry image, and an incomplete PDF (no invoice no. / total)
    m = active[0]
    inv, _ = clean_invoice(m, "LQ/101")
    emit(
        inv,
        "blurry",
        "needs_human_review",
        [{"type": "low_confidence", "citation": None}],
        m,
        fmt="png",
    )
    m = active[4]
    inv, _ = clean_invoice(m, "LQ/102")
    emit(
        inv,
        "incomplete",
        "needs_human_review",
        [{"type": "low_confidence", "citation": None}],
        m,
        hide=("invoice_number", "total"),
    )

    (GOLDEN_DIR / "golden_set.json").write_text(json.dumps(golden, indent=2))
    print(f"{len(CONTRACTS)} contracts, {len(golden)} invoices -> golden/golden_set.json")


if __name__ == "__main__":
    main()
