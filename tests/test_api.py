"""The HTTP API, end to end: the document's acceptance scenarios, plus refusals and bad input."""

import json
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from app.api import routes
from app.api.deps import get_chat, get_db
from app.config import settings
from app.main import app
from tests.test_approvals import BIG_IT, REVIEWER_OF, SMALL_IT

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())


def first(category: str, dept: str | None = None):
    return next(
        g for g in GOLDEN if g["category"] == category and (dept is None or g["department"] == dept)
    )


# ---- who is calling ---------------------------------------------------------------------


def test_requests_without_an_identity_are_refused(api):
    assert api.get("/invoices", None).status_code == 401
    assert api.get("/contracts", None).status_code == 401
    assert api.get("/audit", None).status_code == 401


def test_an_unknown_identity_is_refused(api):
    assert api.get("/invoices", "mallory").status_code == 401


# ---- acceptance scenarios from the use case document -----------------------------------------


def test_scenario_clean_invoice_is_extracted_and_matches_with_no_flags(api):
    g = first("clean", "IT")
    r = api.upload("it_reviewer", g)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "clean" and body["findings"] == [] and body["awaiting"] is None
    assert body["vendor"] == g["expected_extraction"]["vendor"]
    assert body["total"] == pytest.approx(g["expected_extraction"]["total"])  # a number
    assert isinstance(body["total"], float) and isinstance(body["confidence"], float)


def test_scenario_higher_rate_is_flagged_with_the_difference_and_the_rate_clause(api):
    r = api.upload("it_reviewer", SMALL_IT)
    body = r.json()
    assert body["status"] == "flagged" and body["awaiting"] == "reviewer"
    (finding,) = body["findings"]
    want = SMALL_IT["expected_findings"][0]
    assert finding["type"] == "wrong_rate" and finding["citation"] == want["citation"]
    assert f"{want['overbilled_amount']:,.2f}" in finding["explanation"]  # the amount of the gap
    assert finding["clause_text"] and "rates" in finding["clause_text"].lower()


def test_scenario_invoice_after_expiry_is_flagged_with_the_validity_clause(api):
    g = next(x for x in GOLDEN if x["category"] == "expired")
    body = api.upload(REVIEWER_OF[g["department"]], g).json()
    assert body["status"] == "flagged"
    assert [f["citation"] for f in body["findings"]] == [g["expected_findings"][0]["citation"]]
    assert "Term and Validity" in body["findings"][0]["citation"]


def test_scenario_it_reviewer_cannot_open_a_facilities_contract(api):
    r = api.get("/contracts/SVC-GreenLeaf-2026", "it_reviewer")
    assert r.status_code == 403
    assert "clauses" not in r.json() and "GreenLeaf" not in r.text  # nothing leaked
    assert api.get("/contracts/SVC-GreenLeaf-2026", "facilities_reviewer").status_code == 200


def test_scenario_it_reviewer_cannot_open_a_facilities_invoice(api):
    g = first("clean", "Facilities")
    inv = api.upload("controller", g).json()["id"]
    r = api.get(f"/invoices/{inv}", "it_reviewer")
    assert r.status_code == 403 and g["expected_extraction"]["vendor"] not in r.text


def test_scenario_reject_with_a_comment_shows_in_history_and_audit_log(api):
    inv = api.upload("it_reviewer", SMALL_IT).json()["id"]
    r = api.decide("it_reviewer", inv, "reject", "Rate is above the contract rate")
    assert r.status_code == 200 and r.json()["invoice"]["status"] == "rejected"
    (step,) = r.json()["invoice"]["decision_history"]
    assert step["decided_by"] == "it_reviewer" and step["decision"] == "rejected"
    assert step["comment"] == "Rate is above the contract rate"
    audit = api.get("/audit", "controller").json()
    entry = next(a for a in audit if a["action"] == "invoice_rejected")
    assert entry["actor"] == "it_reviewer" and entry["invoice_id"] == inv
    assert entry["detail"]["comment"] == "Rate is above the contract rate"


def test_scenario_blurry_invoice_asks_for_human_review_instead_of_guessing(api):
    g = first("blurry")
    body = api.upload(REVIEWER_OF[g["department"]], g).json()
    assert body["status"] == "needs_human_review"
    assert [f["type"] for f in body["findings"]] == ["low_confidence"]
    assert "image_source_not_verifiable" in body["extraction_issues"]


def test_scenario_incomplete_invoice_asks_for_human_review(api):
    g = first("incomplete")
    body = api.upload(REVIEWER_OF[g["department"]], g).json()
    assert body["status"] == "needs_human_review" and body["awaiting"] == "reviewer"


# ---- approval through the API --------------------------------------------------------------


def test_above_the_threshold_both_the_reviewer_and_the_controller_approve(api):
    inv = api.upload("it_reviewer", BIG_IT).json()["id"]
    first_step = api.decide("it_reviewer", inv, "approve", "Overage verified")
    assert first_step.json()["invoice"]["status"] == "flagged"
    assert first_step.json()["invoice"]["awaiting"] == "controller"
    assert api.decide("it_reviewer", inv, "approve", "Trying again").status_code == 403
    final = api.decide("controller", inv, "approve", "Approved above the threshold")
    assert final.json()["invoice"]["status"] == "approved"
    assert len(final.json()["invoice"]["decision_history"]) == 2


def test_decision_refusals_use_the_right_status_codes(api):
    inv = api.upload("it_reviewer", BIG_IT).json()["id"]
    assert api.decide("controller", inv, "approve").status_code == 403  # must wait for reviewer
    assert api.decide("facilities_reviewer", inv, "reject").status_code == 403  # wrong department
    assert api.decide("it_reviewer", 999999, "reject").status_code == 404
    api.decide("it_reviewer", inv, "reject", "Overbilled")
    assert api.decide("it_reviewer", inv, "reject", "Again").status_code == 409  # already decided


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "reject"},  # no comment
        {"decision": "reject", "comment": "ok"},  # too short
        {"decision": "reject", "comment": "   "},  # blank
        {"decision": "maybe", "comment": "Not sure"},  # not a valid decision
        {"comment": "Missing the decision"},
    ],
)
def test_a_decision_needs_a_valid_choice_and_a_real_comment(api, body):
    inv = api.upload("it_reviewer", SMALL_IT).json()["id"]
    r = api.client.post(f"/invoices/{inv}/decision", json=body, headers={"X-User": "it_reviewer"})
    assert r.status_code == 422
    assert api.get(f"/invoices/{inv}", "it_reviewer").json()["status"] == "flagged"  # unchanged


def test_an_unreadable_invoice_cannot_be_approved_over_the_api(api):
    g = first("blurry")
    reviewer = REVIEWER_OF[g["department"]]
    inv = api.upload(reviewer, g).json()["id"]
    assert api.decide(reviewer, inv, "approve", "Looks fine").status_code == 409
    assert api.decide(reviewer, inv, "reject", "Please resend").status_code == 200


# ---- listing and reading ---------------------------------------------------------------------


def test_lists_only_show_what_the_user_may_see(api):
    api.upload("controller", first("clean", "IT"))
    api.upload("controller", first("clean", "Facilities"))
    it = api.get("/invoices", "it_reviewer").json()
    assert {i["department"] for i in it} == {"IT"} and len(it) == 1
    assert isinstance(it[0]["total"], float)
    assert {i["department"] for i in api.get("/invoices", "controller").json()} == {
        "IT",
        "Facilities",
    }


def test_the_list_can_be_filtered_and_its_inputs_are_validated(api):
    api.upload("it_reviewer", SMALL_IT)
    api.upload("it_reviewer", first("clean", "IT"))
    flagged = api.get("/invoices?status=flagged", "it_reviewer").json()
    assert [i["status"] for i in flagged] == ["flagged"] and flagged[0]["awaiting"] == "reviewer"
    assert api.get("/invoices?status=banana", "it_reviewer").status_code == 422
    assert api.get("/invoices?limit=0", "it_reviewer").status_code == 422
    assert api.get("/invoices?limit=1", "it_reviewer").json().__len__() == 1


def test_an_unknown_invoice_or_contract_is_not_found(api):
    assert api.get("/invoices/999999", "controller").status_code == 404
    assert api.get("/contracts/NOPE-2026", "controller").status_code == 404


def test_contract_lists_are_limited_to_the_users_department(api):
    refs = {c["contract_ref"] for c in api.get("/contracts", "it_reviewer").json()}
    assert refs == {"MSA-Nimbus-2026", "MSA-Brightwave-2026", "MSA-Corelink-2025"}
    assert len(api.get("/contracts", "controller").json()) == 8
    detail = api.get("/contracts/SVC-GreenLeaf-2026", "controller").json()
    assert len(detail["clauses"]) == 7 and detail["department"] == "Facilities"


def test_only_the_controller_can_read_the_audit_log(api):
    assert api.get("/audit", "it_reviewer").status_code == 403
    assert api.get("/audit", "controller").status_code == 200
    assert api.get("/audit?limit=0", "controller").status_code == 422


# ---- the upload is validated -----------------------------------------------------------------


def test_only_invoice_file_types_are_accepted(api):
    g = first("clean", "IT")
    assert api.upload("it_reviewer", g, filename="notes.txt", content=b"hello").status_code == 415
    fake_pdf = api.upload("it_reviewer", g, filename="a.pdf", content=b"not really a pdf")
    assert fake_pdf.status_code == 415
    assert api.upload("it_reviewer", g, filename="a.pdf", content=b"").status_code == 415


def test_oversized_uploads_are_refused(api, monkeypatch):
    monkeypatch.setattr(routes, "MAX_UPLOAD_BYTES", 100)
    r = api.upload("it_reviewer", first("clean", "IT"))
    assert r.status_code == 413


def test_a_corrupt_pdf_is_refused_cleanly(api):
    g = first("clean", "IT")
    r = api.upload("it_reviewer", g, content=b"%PDF-1.4 this is garbage")
    assert r.status_code == 422
    assert api.get("/invoices", "it_reviewer").json() == []  # nothing half-saved


def test_filenames_cannot_escape_the_upload_folder(api, tmp_path):
    g = first("clean", "IT")
    r = api.upload("it_reviewer", g, filename="../../etc/evil name!.pdf")
    assert r.status_code == 201
    saved = list((tmp_path / "uploads").iterdir())
    assert len(saved) == 1 and saved[0].parent == tmp_path / "uploads"
    assert ".." not in saved[0].name and "/" not in saved[0].name and "!" not in saved[0].name


def test_a_reviewer_cannot_upload_another_departments_invoice(api):
    r = api.upload("it_reviewer", first("clean", "Facilities"))
    assert r.status_code == 403
    assert api.get("/invoices", "controller").json() == []  # nothing was saved
    assert list((Path(settings.upload_dir)).glob("*")) == []  # and the file was removed


def test_a_missing_model_key_gives_a_clear_error(conn, monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")

    def db():
        yield conn

    app.dependency_overrides[get_db] = db
    try:
        files = {"file": ("a.pdf", b"%PDF-1.4")}
        r = TestClient(app).post("/invoices", files=files, headers={"X-User": "controller"})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 503


# ---- the gates the panel checks ------------------------------------------------------------


def test_the_whole_golden_set_through_the_api_and_nothing_is_approved_without_a_human(api):
    """Upload all 37 invoices. Every status must match the golden set, and the system must never
    approve or reject anything by itself."""
    for g in GOLDEN:
        r = api.upload("controller", g)
        assert r.status_code == 201, (g["file"], r.text)
        assert r.json()["status"] == g["expected_status"], g["file"]
    statuses = {i["status"] for i in api.get("/invoices?limit=200", "controller").json()}
    assert statuses <= {"clean", "flagged", "needs_human_review"}
    actions = {a["action"] for a in api.get("/audit?limit=500", "controller").json()}
    assert not actions & {"invoice_approved", "invoice_rejected", "stage_approved"}


def test_an_invoice_can_be_found_by_the_number_printed_on_it(api):
    g = first("clean", "IT")
    api.upload("it_reviewer", g)
    api.upload("it_reviewer", SMALL_IT)
    number = g["expected_extraction"]["invoice_number"]  # e.g. "NIM/754": needs URL-encoding
    url = f"/invoices?invoice_number={quote(number, safe='')}"
    (hit,) = api.get(url, "it_reviewer").json()
    assert hit["invoice_number"] == number and isinstance(hit["id"], int)
    lower = f"/invoices?invoice_number={quote(number.lower(), safe='')}"
    assert len(api.get(lower, "it_reviewer").json()) == 1  # case does not matter
    assert api.get("/invoices?invoice_number=NO-SUCH-NUMBER", "it_reviewer").json() == []


def test_searching_by_number_never_reveals_another_departments_invoice(api):
    g = first("clean", "Facilities")
    api.upload("controller", g)
    url = f"/invoices?invoice_number={quote(g['expected_extraction']['invoice_number'], safe='')}"
    assert api.get(url, "it_reviewer").json() == []
    assert len(api.get(url, "controller").json()) == 1


def test_a_failing_extraction_service_gives_a_502_and_leaves_nothing_behind(api, tmp_path):
    class Down:
        def complete(self, messages, *, vision=False):
            raise APIConnectionError(request=httpx.Request("POST", "https://api.groq.com"))

    app.dependency_overrides[get_chat] = lambda: Down()
    r = api.upload("it_reviewer", first("clean", "IT"))
    assert r.status_code == 502 and "unavailable" in r.json()["detail"]
    assert api.get("/invoices", "it_reviewer").json() == []  # nothing saved
    assert list((tmp_path / "uploads").glob("*")) == []  # and the file was removed
