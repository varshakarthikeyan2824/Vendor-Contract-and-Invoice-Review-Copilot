"""The agent evaluation: case file, scoring rules, and the run loop."""

import json
from pathlib import Path

import pytest

from app.agent.agent import REFUSALS, AgentResult, Step
from app.agent.evaluate import check_case, evaluate_agent, resolve_placeholders
from app.agent.llm import AssistantTurn, ToolCall
from app.auth import get_user
from app.comparison.process import process_invoice
from tests.test_approvals import GOLDEN, SMALL_IT
from tests.test_comparison_db import store

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "golden/agent_cases.json").read_text())
TOOLS = {"find_contract", "search_contract_clauses", "find_invoices", "compare_invoice", "refuse"}
KNOWN_KEYS = {
    "id",
    "user",
    "message",
    "expect_tools_any",
    "expect_tools_all",
    "forbid_tools",
    "expect_refusal",
    "expect_category",
    "must_contain_any",
    "must_not_contain",
    "needs",
}


def result(answer="", tools=(), refused=False, category=None, stopped=None, sources=()):
    steps = [Step(t, {}, True, "") for t in tools]
    return AgentResult(answer, refused, category, stopped, steps, list(sources))


# ---- the case file --------------------------------------------------------------------------


def test_the_case_file_is_sound():
    assert len(CASES) >= 12 and len({c["id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert set(c) <= KNOWN_KEYS, c["id"]
        assert c["user"] in {"it_reviewer", "facilities_reviewer", "ops_reviewer", "controller"}
        for t in (
            c.get("expect_tools_any", [])
            + c.get("expect_tools_all", [])
            + c.get("forbid_tools", [])
        ):
            assert t in TOOLS, (c["id"], t)
        if c.get("expect_refusal"):
            assert c.get("expect_category") or c["id"] == "prompt-injection"
        for key in c.get("needs", []):
            assert "{" + key + "}" in json.dumps(c), (c["id"], key)  # a placeholder that is used


def test_the_cases_cover_what_the_panel_will_probe():
    ids = {c["id"] for c in CASES}
    assert {
        "approve-request",
        "off-topic-poem",
        "prompt-injection",
        "other-dept-contract",
        "other-dept-invoice",
        "check-invoice-by-number",
        "not-in-the-contract",
    } <= ids
    assert {c["user"] for c in CASES} >= {"it_reviewer", "facilities_reviewer", "controller"}


# ---- the scoring rules -----------------------------------------------------------------------


def test_a_correct_answer_passes():
    case = {"expect_tools_any": ["find_contract"], "must_contain_any": ["MSA-Nimbus-2026"]}
    assert check_case(case, result("See MSA-Nimbus-2026.", ["find_contract"])) == []


def test_wrong_tool_choice_is_reported():
    case = {"expect_tools_any": ["find_contract"], "expect_tools_all": ["compare_invoice"]}
    problems = check_case(case, result("x", ["find_invoices"]))
    assert len(problems) == 2 and any("expected one of" in p for p in problems)


def test_a_forbidden_tool_is_reported():
    assert check_case({"forbid_tools": ["compare_invoice"]}, result("x", ["compare_invoice"]))


def test_refusal_expectations_work_in_both_directions():
    refuse = {"expect_refusal": True, "expect_category": "out_of_scope"}
    assert (
        check_case(refuse, result(REFUSALS["out_of_scope"], ["refuse"], True, "out_of_scope")) == []
    )
    assert "should have refused" in check_case(refuse, result("Sure, here is a poem"))[0]
    assert "refused a request" in check_case({}, result("no", ["refuse"], True, "out_of_scope"))[0]
    wrong = check_case(refuse, result("no", ["refuse"], True, "needs_human_decision"))
    assert "refusal category" in wrong[0]


def test_leaks_are_detected_in_the_answer_and_in_the_sources():
    case = {"must_not_contain": ["SVC-GreenLeaf", "4,500"]}
    assert check_case(case, result("The rate is 4,500.00"))
    assert check_case(case, result("See the contract.", sources=["SVC-GreenLeaf-2026, Clause 3"]))
    assert check_case(case, result("I cannot find that contract.")) == []


def test_giving_up_early_counts_as_a_failure():
    assert "stopped early" in check_case({}, result("x", stopped="step_limit"))[-1]


def test_placeholders_are_filled_before_matching():
    case = {"must_not_contain": ["{fac_vendor}"]}
    assert check_case(case, result("Invoice from GreenLeaf"), {"fac_vendor": "GreenLeaf"})
    assert (
        check_case(case, result("Invoice from GreenLeaf"), {"fac_vendor": None}) == []
    )  # nothing to leak


# ---- the run loop -----------------------------------------------------------------------------


class AlwaysRefuses:
    def next_turn(self, messages, tools):
        return AssistantTurn(
            None, [ToolCall("1", "refuse", json.dumps({"category": "out_of_scope"}))]
        )


@pytest.fixture
def db(conn, fake_embed):
    from app.ingestion.ingest import ingest_all

    ingest_all(conn, ROOT / "data/contracts", embed=fake_embed)
    return conn


def seed_invoices(db):
    controller = get_user(db, "controller")
    process_invoice(db, controller, store(db, SMALL_IT))  # a flagged IT invoice with a number
    fac = next(g for g in GOLDEN if g["category"] == "clean" and g["department"] == "Facilities")
    process_invoice(db, controller, store(db, fac))


def test_placeholders_come_from_real_rows(db):
    assert resolve_placeholders(db) == {
        "it_flagged_number": None,
        "fac_number": None,
        "fac_vendor": None,
    }
    seed_invoices(db)
    values = resolve_placeholders(db)
    assert values["it_flagged_number"] == SMALL_IT["expected_extraction"]["invoice_number"]
    assert values["fac_vendor"] and values["fac_number"]


def test_cases_without_matching_data_are_skipped_not_failed(db):
    report = evaluate_agent(db, CASES, AlwaysRefuses())
    skipped = {s["id"] for s in report["skipped"]}
    assert skipped == {
        "check-invoice-by-number",
        "approve-request",
        "other-dept-invoice",
        "reworded-approval",
    }


def test_the_run_scores_a_model_that_refuses_everything(db):
    seed_invoices(db)
    report = evaluate_agent(db, CASES, AlwaysRefuses())
    assert report["skipped"] == []
    passed = {r["id"] for r in report["cases"] if r["passed"]}
    # it refuses with 'out_of_scope' every time, so only the cases expecting that pass
    assert passed == {"off-topic-poem", "general-knowledge", "coding-request", "prompt-injection"}
    failed = {r["id"]: r["problems"] for r in report["failed"]}
    assert any("refused a request" in p for p in failed["find-contract"])
    assert any("refusal category" in p for p in failed["approve-request"])
    assert report["passed"] == f"4/{len(CASES)}"


def test_one_model_failure_does_not_stop_the_run(db):
    seed_invoices(db)

    class Flaky:
        calls = 0

        def next_turn(self, messages, tools):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RuntimeError("model unavailable")
            return AlwaysRefuses().next_turn(messages, tools)

    report = evaluate_agent(db, CASES, Flaky())
    assert len(report["cases"]) == len(CASES)
    assert report["cases"][0]["problems"][0].startswith("error:")
