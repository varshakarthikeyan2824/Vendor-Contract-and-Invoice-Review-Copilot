"""Deterministic comparison of an extracted invoice against its governing contract.

No LLM is used here. Every finding comes from plain arithmetic on the contract's structured
terms, and cites the clause that proves it.
"""

from dataclasses import dataclass, field
from datetime import date

from app.extraction.schema import InvoiceExtraction

TOLERANCE = 0.01  # rupees; ignores floating-point noise only


def inr(x: float) -> str:
    return f"₹{x:,.2f}"


@dataclass(frozen=True)
class ClauseRef:
    chunk_id: int | None
    citation: str  # "MSA-Nimbus-2026, Clause 3 Rates and Taxes"
    text: str


@dataclass
class ContractRecord:
    contract_id: int | None
    ref: str
    vendor: str
    department: str
    effective: date
    expiry: date
    terms: dict
    clauses: dict[str, ClauseRef] = field(default_factory=dict)  # keyed by clause_type


@dataclass
class Finding:
    type: str
    explanation: str
    expected: str | None = None
    actual: str | None = None
    citation: str | None = None
    chunk_id: int | None = None


@dataclass
class ComparisonResult:
    findings: list[Finding]
    checked_clauses: list[ClauseRef]


def _finding(c: ContractRecord, clause_type: str, type_: str, text: str, exp=None, act=None):
    clause = c.clauses.get(clause_type)
    citation = clause.citation if clause else None
    return Finding(type_, text, exp, act, citation, clause.chunk_id if clause else None)


def _check_validity(ex: InvoiceExtraction, c: ContractRecord) -> list[Finding]:
    if ex.invoice_date is None:
        return []
    window = f"{c.effective} to {c.expiry}"
    if ex.invoice_date > c.expiry:
        return [
            _finding(
                c,
                "validity",
                "expired",
                f"Invoice is dated {ex.invoice_date}, after contract {c.ref} expired on "
                f"{c.expiry}. Invoices after expiry are not payable unless renewed.",
                f"on or before {c.expiry}",
                str(ex.invoice_date),
            )
        ]
    if ex.invoice_date < c.effective:
        return [
            _finding(
                c,
                "validity",
                "not_yet_valid",
                f"Invoice is dated {ex.invoice_date}, before contract {c.ref} took effect "
                f"on {c.effective}.",
                f"within {window}",
                str(ex.invoice_date),
            )
        ]
    return []


def _check_rates(ex: InvoiceExtraction, c: ContractRecord) -> list[Finding]:
    rates = {r["description"].strip().lower(): r for r in c.terms["rates"]}
    findings = []
    for ln in ex.lines:
        agreed = rates.get(ln.description.strip().lower())
        if agreed is None:
            findings.append(
                _finding(
                    c,
                    "rates",
                    "unlisted_item",
                    f"'{ln.description}' is not in the contract's rate table, so no "
                    "agreed price exists for it.",
                    "an item listed in the rate table",
                    ln.description,
                )
            )
            continue
        diff = ln.unit_rate - agreed["rate"]
        if abs(diff) > TOLERANCE:
            impact = abs(diff) * ln.quantity
            word = "Overbilled" if diff > 0 else "Underbilled"
            findings.append(
                _finding(
                    c,
                    "rates",
                    "wrong_rate",
                    f"'{ln.description}' is billed at {inr(ln.unit_rate)} per {agreed['unit']}; "
                    f"the contract rate is {inr(agreed['rate'])}. {word} by {inr(impact)} "
                    f"on {ln.quantity:g} {agreed['unit']} (before GST).",
                    inr(agreed["rate"]),
                    inr(ln.unit_rate),
                )
            )
    return findings


def _check_cap(ex: InvoiceExtraction, c: ContractRecord) -> list[Finding]:
    cap = c.terms["volume_cap"]
    item = cap["item"].strip().lower()
    qty = sum(ln.quantity for ln in ex.lines if ln.description.strip().lower() == item)
    if qty > cap["quantity"] + TOLERANCE:
        return [
            _finding(
                c,
                "volume_cap",
                "over_cap",
                f"{qty:g} {cap['unit']} of '{cap['item']}' are invoiced, but the contract "
                f"allows at most {cap['quantity']:g} per calendar month without written approval.",
                f"at most {cap['quantity']:g} {cap['unit']}",
                f"{qty:g} {cap['unit']}",
            )
        ]
    return []


def _check_arithmetic(ex: InvoiceExtraction, c: ContractRecord) -> list[Finding]:
    def bad(
        text: str, exp: float, act: float, clause_type: str | None = None
    ) -> Finding:
        if clause_type is None:
            return Finding(
                "arithmetic",
                text,
                inr(exp),
                inr(act),
                f"Invoice {ex.invoice_number}" if ex.invoice_number else "Invoice",
            )
        return _finding(c, clause_type, "arithmetic", text, inr(exp), inr(act))

    findings = []
    for ln in ex.lines:
        expected = round(ln.quantity * ln.unit_rate, 2)
        if abs(expected - ln.amount) > TOLERANCE:
            findings.append(
                bad(
                    f"Line '{ln.description}': {ln.quantity:g} × {inr(ln.unit_rate)} is "
                    f"{inr(expected)}, but the invoice shows {inr(ln.amount)}.",
                    expected,
                    ln.amount,
                )
            )
    line_sum = round(sum(ln.amount for ln in ex.lines), 2)
    subtotal = ex.subtotal if ex.subtotal is not None else line_sum
    if ex.subtotal is not None and abs(line_sum - ex.subtotal) > TOLERANCE:
        findings.append(
            bad(
                f"Line amounts add up to {inr(line_sum)}, but the subtotal shows "
                f"{inr(ex.subtotal)}.",
                line_sum,
                ex.subtotal,
            )
        )
    gst = c.terms.get("gst_percent", 18)
    if ex.tax is not None:
        expected_tax = round(subtotal * gst / 100, 2)
        if abs(expected_tax - ex.tax) > TOLERANCE:
            findings.append(
                bad(
                    f"GST at {gst}% on {inr(subtotal)} is {inr(expected_tax)}, but the invoice "
                    f"shows {inr(ex.tax)}.",
                    expected_tax,
                    ex.tax,
                    "rates",
                )
            )
    if ex.total is not None and ex.tax is not None:
        expected_total = round(subtotal + ex.tax, 2)
        if abs(expected_total - ex.total) > TOLERANCE:
            findings.append(
                bad(
                    f"Subtotal {inr(subtotal)} plus GST {inr(ex.tax)} is {inr(expected_total)}, "
                    f"but the invoice total is {inr(ex.total)}.",
                    expected_total,
                    ex.total,
                )
            )
    return findings


def compare_with_evidence(
    ex: InvoiceExtraction, contract: ContractRecord
) -> ComparisonResult:
    """Return comparison findings and the contract clauses actually checked."""
    checked: list[ClauseRef] = []

    def record_clause(clause_type: str) -> None:
        clause = contract.clauses.get(clause_type)
        if clause is not None and clause not in checked:
            checked.append(clause)

    if ex.invoice_date is not None:
        record_clause("validity")
    if ex.lines:
        record_clause("rates")
        record_clause("volume_cap")
    elif ex.tax is not None:
        record_clause("rates")

    findings = (
        _check_validity(ex, contract)
        + _check_rates(ex, contract)
        + _check_cap(ex, contract)
        + _check_arithmetic(ex, contract)
    )
    return ComparisonResult(findings=findings, checked_clauses=checked)


def compare(ex: InvoiceExtraction, contract: ContractRecord) -> list[Finding]:
    """Compatibility wrapper: return only the comparison findings."""
    return compare_with_evidence(ex, contract).findings


def unknown_vendor_finding(vendor: str | None) -> Finding:
    return Finding(
        "unknown_vendor",
        f"No contract was found for vendor '{vendor}', so this invoice cannot be checked "
        "against agreed terms.",
        expected="a contract on file for this vendor",
        actual=vendor,
    )


def low_confidence_finding(issues: list[str]) -> Finding:
    return Finding(
        "low_confidence",
        "The invoice could not be read reliably (" + ", ".join(issues or ["unknown"]) + "). "
        "A person must check the original document; no automatic checks were run.",
    )
