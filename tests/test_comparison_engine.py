"""The comparison rules, checked against the golden set and against hand-made edge cases."""

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

import pytest

from app.comparison.contracts import from_parsed
from app.comparison.engine import compare, inr
from app.extraction.schema import InvoiceExtraction, LineItem
from app.ingestion.chunker import parse_contract

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
CHECKABLE = [
    g
    for g in GOLDEN
    if g["category"] in ("clean", "wrong_rate", "over_cap", "expired", "arithmetic")
]
KEYS = (
    "vendor",
    "invoice_number",
    "invoice_date",
    "department",
    "lines",
    "subtotal",
    "tax",
    "total",
)


@lru_cache
def contract(ref: str):
    return from_parsed(parse_contract(ROOT / f"data/contracts/{ref}.pdf"))


def extraction(g, **changes) -> InvoiceExtraction:
    ex = InvoiceExtraction.model_validate({k: g["expected_extraction"][k] for k in KEYS})
    return ex.model_copy(update=changes) if changes else ex


def first(category: str):
    return next(g for g in GOLDEN if g["category"] == category)


@pytest.mark.parametrize("g", CHECKABLE, ids=lambda g: g["file"])
def test_golden_invoices_get_exactly_the_expected_findings(g):
    found = compare(extraction(g), contract(g["contract_ref"]))
    assert sorted(f.type for f in found) == sorted(e["type"] for e in g["expected_findings"])
    for expected in g["expected_findings"]:
        assert expected["citation"] in {f.citation for f in found if f.type == expected["type"]}


def test_wrong_rate_reports_the_overbilled_amount():
    g = first("wrong_rate")
    (f,) = compare(extraction(g), contract(g["contract_ref"]))
    want = g["expected_findings"][0]
    assert inr(want["overbilled_amount"]) in f.explanation
    assert f.expected == inr(want["expected_rate"]) and f.actual == inr(want["actual_rate"])


def test_underbilling_is_still_reported_as_a_wrong_rate():
    g = first("clean")
    c = contract(g["contract_ref"])
    ex = extraction(g)
    cheap = ex.lines[0].model_copy(update={"unit_rate": 1.0, "amount": ex.lines[0].quantity})
    found = compare(ex.model_copy(update={"lines": [cheap]}), c)
    assert [f.type for f in found if f.type == "wrong_rate"] and "Underbilled" in found[
        0
    ].explanation


def test_item_not_in_the_rate_table_is_reported():
    g = first("clean")
    ex = extraction(g)
    odd = ex.lines[0].model_copy(update={"description": "Gold-plated stapler"})
    found = compare(ex.model_copy(update={"lines": [odd]}), contract(g["contract_ref"]))
    assert "unlisted_item" in {f.type for f in found}


def test_description_matching_ignores_case_and_spaces():
    g = first("clean")
    ex = extraction(g)
    line = ex.lines[0].model_copy(update={"description": f"  {ex.lines[0].description.upper()} "})
    assert compare(ex.model_copy(update={"lines": [line]}), contract(g["contract_ref"])) == []


def test_cap_adds_up_quantities_across_lines_of_the_same_item():
    g = first("clean")
    c = contract(g["contract_ref"])
    cap = c.terms["volume_cap"]
    half = cap["quantity"] / 2 + 1
    rate = c.terms["rates"][0]["rate"]
    line = LineItem(
        description=cap["item"],
        quantity=half,
        unit=cap["unit"],
        unit_rate=rate,
        amount=round(half * rate, 2),
    )
    sub = round(2 * line.amount, 2)
    tax = round(sub * 0.18, 2)
    ex = extraction(g).model_copy(
        update={"lines": [line, line], "subtotal": sub, "tax": tax, "total": round(sub + tax, 2)}
    )
    assert [f.type for f in compare(ex, c)] == ["over_cap"]


def test_exactly_at_the_cap_is_allowed():
    g = first("clean")
    c = contract(g["contract_ref"])
    cap = c.terms["volume_cap"]
    rate = c.terms["rates"][0]["rate"]
    line = LineItem(
        description=cap["item"],
        quantity=cap["quantity"],
        unit=cap["unit"],
        unit_rate=rate,
        amount=round(cap["quantity"] * rate, 2),
    )
    sub = line.amount
    tax = round(sub * 0.18, 2)
    ex = extraction(g).model_copy(
        update={"lines": [line], "subtotal": sub, "tax": tax, "total": round(sub + tax, 2)}
    )
    assert compare(ex, c) == []


def test_validity_window_is_inclusive_and_checks_both_ends():
    g = first("clean")
    c = contract(g["contract_ref"])
    assert compare(extraction(g, invoice_date=c.expiry), c) == []
    assert compare(extraction(g, invoice_date=c.effective), c) == []
    early = compare(extraction(g, invoice_date=date(2000, 1, 1)), c)
    assert [f.type for f in early] == ["not_yet_valid"]


@pytest.mark.parametrize(
    "change",
    [
        {"subtotal": 1.0},  # subtotal does not match the lines
        {"tax": 1.0},  # wrong GST
        {"total": 1.0},  # total does not match subtotal + tax
    ],
)
def test_each_kind_of_arithmetic_error_is_caught(change):
    g = first("clean")
    found = compare(extraction(g, **change), contract(g["contract_ref"]))
    assert "arithmetic" in {f.type for f in found}


def test_tiny_rounding_differences_are_ignored():
    g = first("clean")
    ex = extraction(g)
    assert compare(extraction(g, total=ex.total + 0.004), contract(g["contract_ref"])) == []


def test_several_problems_are_all_reported():
    g = first("wrong_rate")  # wrong rate, then also push it over the cap
    c = contract(g["contract_ref"])
    ex = extraction(g)
    big = ex.lines[0].model_copy(update={"quantity": c.terms["volume_cap"]["quantity"] + 5})
    types = {f.type for f in compare(ex.model_copy(update={"lines": [big]}), c)}
    assert {"wrong_rate", "over_cap"} <= types


def test_every_finding_has_a_supporting_source():
    for g in CHECKABLE:
        for f in compare(extraction(g), contract(g["contract_ref"])):
            assert f.citation
            assert (
                f.citation.startswith(g["contract_ref"])
                or f.citation.startswith("Invoice ")
            )
