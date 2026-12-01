"""Read a contract PDF and split it into clause-level chunks plus structured terms."""

import re
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

CLAUSE_RE = re.compile(r"^Clause (\d+) (.+)$", re.MULTILINE)
RATE_LINE_RE = re.compile(r"^(?P<desc>.+?) (?P<unit>\S+) (?P<rate>[\d,]+\.\d{2})$")


@dataclass
class Chunk:
    clause_ref: str  # "Clause 3"
    clause_title: str  # "Rates and Taxes"
    clause_type: str  # rates | payment_terms | validity | volume_cap | other
    content: str


@dataclass
class ParsedContract:
    ref: str
    vendor: str
    department: str
    effective: str
    expiry: str
    source_file: str
    terms: dict = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)


def extract_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages)


def classify(title: str) -> str:
    t = title.lower()
    if "rates" in t:
        return "rates"
    if "payment" in t:
        return "payment_terms"
    if "validity" in t:
        return "validity"
    if "volume cap" in t:
        return "volume_cap"
    return "other"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _search(pattern: str, text: str, what: str) -> re.Match:
    m = re.search(pattern, text)
    if not m:
        raise ValueError(f"Could not find {what}")
    return m


def parse_contract(path: Path) -> ParsedContract:
    text = extract_text(path)
    matches = list(CLAUSE_RE.finditer(text))
    if not matches:
        raise ValueError(f"No clauses found in {path.name}")

    header = _flat(text[: matches[0].start()])
    ref = _search(r"AGREEMENT (\S+)", header, "contract reference").group(1)
    vendor = _search(r'and (.+?) \("Supplier"\)', header, "vendor").group(1)
    department = _search(r"Department: (\w+)", header, "department").group(1)

    chunks: list[Chunk] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end() : end].strip()
        chunks.append(Chunk(f"Clause {m.group(1)}", m.group(2).strip(), classify(m.group(2)), body))

    by_type = {c.clause_type: c for c in chunks}
    validity = _flat(by_type["validity"].content)
    dates = _search(
        r"takes effect on (\d{4}-\d{2}-\d{2}) and remains valid until (\d{4}-\d{2}-\d{2})",
        validity,
        "validity dates",
    )

    rates = []
    for line in by_type["rates"].content.splitlines():
        m = RATE_LINE_RE.match(line.strip())
        if m:
            rates.append(
                {
                    "description": m["desc"],
                    "unit": m["unit"],
                    "rate": float(m["rate"].replace(",", "")),
                }
            )

    cap = _search(
        r"not invoice more than (\d+) (\S+) of '(.+?)' in any calendar month",
        _flat(by_type["volume_cap"].content),
        "volume cap",
    )
    pay = _search(r"within (\d+) days", _flat(by_type["payment_terms"].content), "payment terms")

    terms = {
        "rates": rates,
        "gst_percent": 18,
        "volume_cap": {"quantity": int(cap[1]), "unit": cap[2], "item": cap[3]},
        "payment_days": int(pay[1]),
    }
    return ParsedContract(
        ref=ref,
        vendor=vendor,
        department=department,
        effective=dates[1],
        expiry=dates[2],
        source_file=path.name,
        terms=terms,
        chunks=chunks,
    )
