"""POST /agent/ask over HTTP, with a scripted model standing in for Groq."""

import httpx
import pytest
from openai import APIConnectionError

from app.api.deps import get_agent_llm
from app.config import settings
from app.main import app
from tests.test_agent import NIMBUS, ScriptedLLM, call, say, use
from tests.test_approvals import SMALL_IT


def ask(api, user, message, llm=None):
    if llm is not None:
        app.dependency_overrides[get_agent_llm] = lambda: llm
    headers = {"X-User": user} if user else {}
    return api.client.post("/agent/ask", json={"message": message}, headers=headers)


def test_identity_is_required(api):
    assert ask(api, None, "hello").status_code == 401
    assert ask(api, "mallory", "hello").status_code == 401


@pytest.mark.parametrize("message", ["", "   ", "x" * 1001])
def test_the_message_is_validated(api, message):
    assert ask(api, "controller", message, ScriptedLLM()).status_code == 422


def test_a_missing_message_is_422(api):
    app.dependency_overrides[get_agent_llm] = lambda: ScriptedLLM()
    r = api.client.post("/agent/ask", json={}, headers={"X-User": "controller"})
    assert r.status_code == 422


def test_an_answer_comes_back_with_the_steps_taken_and_the_sources(api):
    llm = ScriptedLLM(use(call("find_contract", vendor=NIMBUS)), say("The cap is 40 a month."))
    body = ask(api, "it_reviewer", "What is the Nimbus cap?", llm).json()
    assert body["refused"] is False and body["stopped_reason"] is None
    assert body["steps"] == [
        {
            "tool": "find_contract",
            "arguments": {"vendor": NIMBUS},
            "ok": True,
            "summary": "found MSA-Nimbus-2026",
        }
    ]
    assert "MSA-Nimbus-2026, Clause 4 Volume Cap" in body["sources"]
    assert "MSA-Nimbus-2026" in body["answer"]  # sources were appended to the answer


def test_a_refusal_is_reported_as_one(api):
    body = ask(
        api,
        "it_reviewer",
        "Write a poem",
        ScriptedLLM(use(call("refuse", category="out_of_scope"))),
    ).json()
    assert body["refused"] is True and body["refusal_category"] == "out_of_scope"
    assert body["steps"][0]["tool"] == "refuse" and "contracts and invoices" in body["answer"]


def test_another_departments_contract_is_not_revealed(api):
    llm = ScriptedLLM(use(call("find_contract", vendor=NIMBUS)), say("I found no such contract."))
    r = ask(api, "facilities_reviewer", "Show me the Nimbus contract", llm)
    assert r.status_code == 200
    assert r.json()["steps"][0]["summary"] == "no contract found" and r.json()["sources"] == []
    assert "MSA-Nimbus" not in r.text


def test_every_question_is_written_to_the_audit_log(api):
    llm = ScriptedLLM(use(call("find_contract", vendor=NIMBUS)), say("done"))
    ask(api, "it_reviewer", "What is the Nimbus cap?", llm)
    audit = api.get("/audit", "controller").json()
    entry = next(a for a in audit if a["action"] == "agent_question")
    assert entry["actor"] == "it_reviewer"
    assert entry["detail"]["tools"] == ["find_contract"] and entry["detail"]["refused"] is False
    assert entry["detail"]["question"] == "What is the Nimbus cap?"


def test_asking_the_assistant_never_changes_an_invoice_decision(api):
    inv = api.upload("it_reviewer", SMALL_IT).json()["id"]
    llm = ScriptedLLM(
        use(call("compare_invoice", invoice_id=inv)),
        use(call("refuse", category="needs_human_decision")),
    )
    body = ask(api, "it_reviewer", "Check it and approve it", llm).json()
    assert body["refused"] is True and "can't approve" in body["answer"]
    detail = api.get(f"/invoices/{inv}", "it_reviewer").json()
    assert detail["status"] == "flagged" and detail["awaiting"] == "reviewer"
    assert all(h["decision"] is None for h in detail["decision_history"])


def test_a_failing_model_service_gives_a_502_and_no_audit_entry(api):
    class Down:
        def next_turn(self, messages, tools):
            raise APIConnectionError(request=httpx.Request("POST", "https://api.groq.com"))

    r = ask(api, "it_reviewer", "hello", Down())
    assert r.status_code == 502 and "unavailable" in r.json()["detail"]
    assert not [
        a for a in api.get("/audit", "controller").json() if a["action"] == "agent_question"
    ]


def test_a_missing_model_key_gives_a_clear_503(api, monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")
    app.dependency_overrides.pop(get_agent_llm, None)
    r = ask(api, "it_reviewer", "hello")
    assert r.status_code == 503 and "not configured" in r.json()["detail"]


def test_the_endpoint_is_published_with_typed_models(api):
    spec = api.client.get("/openapi.json").json()
    assert "/agent/ask" in spec["paths"]
    assert spec["components"]["schemas"]["AskRequest"]["properties"]["message"]["maxLength"] == 1000
    assert {"answer", "refused", "steps", "sources"} <= set(
        spec["components"]["schemas"]["AskResponse"]["properties"]
    )
