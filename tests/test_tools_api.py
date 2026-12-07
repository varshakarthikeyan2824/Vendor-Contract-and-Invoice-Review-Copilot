"""The two agent tools over HTTP: typed inputs, department rules, and errors that never crash."""

import pytest

from tests.test_api import REVIEWER_OF, first
from tests.test_approvals import BIG_IT, SMALL_IT

NIMBUS = {"vendor": "Nimbus Cloud Services Pvt Ltd", "on_date": "2026-06-01"}


def find(api, user, body):
    headers = {"X-User": user} if user else {}
    return api.client.post("/tools/find-contract", json=body, headers=headers)


def compare(api, user, invoice_id):
    headers = {"X-User": user} if user else {}
    return api.client.post(f"/tools/compare-invoice/{invoice_id}", headers=headers)


# ---- identity: always 401, never a crash --------------------------------------------------


@pytest.mark.parametrize("user", [None, "mallory"])
def test_unknown_or_missing_identity_is_401_not_a_server_error(api, user):
    assert find(api, user, NIMBUS).status_code == 401
    assert compare(api, user, 1).status_code == 401


# ---- find_contract ------------------------------------------------------------------------


def test_the_owning_department_finds_the_contract_with_terms_and_citations(api):
    body = find(api, "it_reviewer", NIMBUS).json()
    assert body["found"] is True
    c = body["contract"]
    assert c["ref"] == "MSA-Nimbus-2026" and c["department"] == "IT"
    assert c["terms"]["volume_cap"]["quantity"] == 40
    assert c["clauses"]["rates"]["citation"] == "MSA-Nimbus-2026, Clause 3 Rates and Taxes"
    assert "contract_id" not in str(body) and "chunk_id" not in str(body)  # no internal ids


def test_another_department_gets_the_same_answer_as_for_a_vendor_that_does_not_exist(api):
    other = find(api, "facilities_reviewer", NIMBUS)
    nobody = find(api, "facilities_reviewer", {"vendor": "Nobody Ltd"})
    assert other.status_code == nobody.status_code == 200
    assert (
        other.json()
        == nobody.json()
        == {
            "found": False,
            "contract": None,
            "message": "No contract found for that vendor",
        }
    )


@pytest.mark.parametrize(
    "body",
    [
        {},  # no vendor
        {"vendor": ""},
        {"vendor": "x"},  # too short
        {"vendor": "v" * 201},  # too long
        {"vendor": "Nimbus", "on_date": "not-a-date"},
        {"vendor": 123},
    ],
)
def test_bad_input_is_rejected_with_422(api, body):
    assert find(api, "controller", body).status_code == 422


# ---- compare_invoice ----------------------------------------------------------------------


def test_compare_returns_findings_with_citations_and_who_must_decide_next(api):
    inv = api.upload("it_reviewer", SMALL_IT).json()["id"]
    r = compare(api, "it_reviewer", inv)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "flagged" and body["awaiting"] == "reviewer"
    (finding,) = body["findings"]
    assert finding["type"] == "wrong_rate" and finding["citation"].startswith("MSA-")


def test_compare_twice_gives_the_same_result_and_does_not_pile_up_approval_steps(api):
    inv = api.upload("it_reviewer", BIG_IT).json()["id"]
    first_run = compare(api, "it_reviewer", inv).json()
    second_run = compare(api, "it_reviewer", inv).json()
    assert first_run == second_run
    history = api.get(f"/invoices/{inv}", "it_reviewer").json()["decision_history"]
    assert [h["stage"] for h in history] == ["reviewer", "controller"]


def test_compare_never_approves_or_rejects(api):
    inv = api.upload("it_reviewer", SMALL_IT).json()["id"]
    compare(api, "it_reviewer", inv)
    assert api.get(f"/invoices/{inv}", "it_reviewer").json()["status"] == "flagged"


def test_compare_is_refused_for_another_departments_invoice(api):
    inv = api.upload("controller", first("clean", "Facilities")).json()["id"]
    assert compare(api, "it_reviewer", inv).status_code == 403


def test_compare_on_an_unknown_invoice_is_404(api):
    assert compare(api, "controller", 999999).status_code == 404


def test_compare_after_a_decision_is_a_409_conflict_not_a_crash(api):
    inv = api.upload("it_reviewer", BIG_IT).json()["id"]
    api.decide("it_reviewer", inv, "approve", "First step done")  # step 1 of 2 decided
    assert compare(api, "controller", inv).status_code == 409
    api.decide("controller", inv, "approve", "Final step done")  # fully approved
    assert compare(api, "controller", inv).status_code == 409


def test_a_non_numeric_invoice_id_is_422(api):
    r = api.client.post("/tools/compare-invoice/abc", headers={"X-User": "controller"})
    assert r.status_code == 422

def test_clean_comparison_returns_invoice_and_checked_clause_citations(api):
    g = first("clean")
    user = REVIEWER_OF[g["department"]]

    invoice_id = api.upload(user, g).json()["id"]
    body = compare(api, user, invoice_id).json()

    assert body["status"] == "clean"
    assert body["invoice_number"] == g["expected_extraction"]["invoice_number"]
    assert body["checked_clauses"]
    assert all(
        citation.startswith(g["contract_ref"])
        for citation in body["checked_clauses"]
    )

# ---- the tools are described for the agent -------------------------------------------------


def test_the_tools_are_published_with_typed_schemas(api):
    spec = api.client.get("/openapi.json").json()
    assert (
        "/tools/find-contract" in spec["paths"]
        and "/tools/compare-invoice/{invoice_id}" in spec["paths"]
    )
    schema = spec["components"]["schemas"]["FindContractRequest"]
    assert schema["required"] == ["vendor"] and schema["properties"]["vendor"]["minLength"] == 2
