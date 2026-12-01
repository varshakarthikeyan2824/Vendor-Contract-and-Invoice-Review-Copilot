"""The chunker must recover exactly what the generator wrote (contracts_meta.json)."""

import json
from pathlib import Path

import pytest

from app.ingestion.chunker import parse_contract

ROOT = Path(__file__).resolve().parent.parent
META = {c["ref"]: c for c in json.loads((ROOT / "data/contracts_meta.json").read_text())}
PDFS = sorted((ROOT / "data/contracts").glob("*.pdf"))


def test_all_contracts_found():
    assert len(PDFS) == len(META) == 8


@pytest.mark.parametrize("pdf", PDFS, ids=lambda p: p.stem)
def test_parse_matches_ground_truth(pdf):
    c = parse_contract(pdf)
    m = META[c.ref]
    assert (c.vendor, c.department) == (m["vendor"], m["department"])
    assert (c.effective, c.expiry) == (m["effective"], m["expiry"])
    assert c.terms["volume_cap"]["quantity"] == m["cap"]
    assert c.terms["volume_cap"]["item"] == m["cap_item"]
    assert c.terms["payment_days"] == m["payment_days"]
    assert [(r["description"], r["unit"], r["rate"]) for r in c.terms["rates"]] == [
        (i["description"], i["unit"], float(i["rate"])) for i in m["items"]
    ]


@pytest.mark.parametrize("pdf", PDFS, ids=lambda p: p.stem)
def test_citations_match_golden_format(pdf):
    c = parse_contract(pdf)
    m = META[c.ref]
    cites = {ch.clause_type: f"{ch.clause_ref} {ch.clause_title}" for ch in c.chunks}
    for ctype, expected in m["clauses"].items():
        assert cites[ctype] == expected
