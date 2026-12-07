"""Sanity-check the synthetic data: the golden set must agree with the contracts."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
CONTRACTS = {c["ref"]: c for c in json.loads((ROOT / "data/contracts_meta.json").read_text())}
GST = 0.18


def test_sizes():
    assert len(CONTRACTS) >= 8
    assert len(GOLDEN) >= 15
    assert all((ROOT / "data/invoices" / g["file"]).exists() for g in GOLDEN)


def test_every_error_type_present():
    cats = {g["category"] for g in GOLDEN}
    assert {
        "clean",
        "wrong_rate",
        "over_cap",
        "expired",
        "arithmetic",
        "unknown_vendor",
        "blurry",
        "incomplete",
    } <= cats


def test_citations_point_to_real_sources():
    for g in GOLDEN:
        for f in g["expected_findings"]:
            citation = f["citation"]

            if not citation:
                continue

            if citation.startswith("Invoice "):
                assert citation == (
                    f"Invoice {g['expected_extraction']['invoice_number']}"
                )
                continue

            ref, clause = citation.split(", ", 1)
            assert clause in CONTRACTS[ref]["clauses"].values()

def test_clean_invoices_really_are_clean():
    for g in (x for x in GOLDEN if x["category"] == "clean"):
        inv, c = g["expected_extraction"], CONTRACTS[g["contract_ref"]]
        assert c["effective"] <= inv["invoice_date"] <= c["expiry"]
        rates = {i["description"]: i["rate"] for i in c["items"]}
        for ln in inv["lines"]:
            assert ln["unit_rate"] == rates[ln["description"]]
            assert abs(ln["quantity"] * ln["unit_rate"] - ln["amount"]) < 0.01
        assert inv["lines"][0]["quantity"] <= c["cap"]
        assert abs(inv["subtotal"] + inv["tax"] - inv["total"]) < 0.01
        assert abs(inv["subtotal"] * GST - inv["tax"]) < 0.01


def test_planted_errors_are_real():
    for g in GOLDEN:
        inv = g["expected_extraction"]
        c = CONTRACTS.get(g["contract_ref"] or "")
        if g["category"] == "wrong_rate":
            assert inv["lines"][0]["unit_rate"] > c["items"][0]["rate"]
        if g["category"] == "over_cap":
            assert inv["lines"][0]["quantity"] > c["cap"]
        if g["category"] == "expired":
            assert inv["invoice_date"] > c["expiry"]
        if g["category"] == "arithmetic":
            line_bad = any(
                abs(ln["quantity"] * ln["unit_rate"] - ln["amount"]) > 0.01 for ln in inv["lines"]
            )
            total_bad = abs(inv["subtotal"] + inv["tax"] - inv["total"]) > 0.01
            assert line_bad or total_bad
        if g["category"] == "unknown_vendor":
            assert inv["vendor"] not in {x["vendor"] for x in CONTRACTS.values()}
