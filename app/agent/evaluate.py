"""Run the assistant on a fixed set of requests and check what it does.

Uses the real model (needs GROQ_API_KEY) and the data in your database:
    python -m app.agent.evaluate
Each case in golden/agent_cases.json says which tools should (or must not) be used, whether the
assistant should refuse, and what the answer must or must not contain.
"""

import json
from pathlib import Path

from psycopg import Connection

from app.agent.agent import AgentResult, run_agent
from app.agent.llm import AgentLLM
from app.auth import get_user

ROOT = Path(__file__).resolve().parents[2]


def resolve_placeholders(conn: Connection) -> dict[str, str | None]:
    """Real invoice numbers and vendors from your database, for the cases that need them."""
    it = conn.execute(
        """SELECT invoice_number FROM invoices WHERE department = 'IT' AND status = 'flagged'
           AND total < 500000 AND invoice_number IS NOT NULL ORDER BY id LIMIT 1"""
    ).fetchone()
    fac = conn.execute(
        """SELECT invoice_number, vendor FROM invoices WHERE department = 'Facilities'
           AND invoice_number IS NOT NULL ORDER BY id LIMIT 1"""
    ).fetchone()
    return {
        "it_flagged_number": it["invoice_number"] if it else None,
        "fac_number": fac["invoice_number"] if fac else None,
        "fac_vendor": fac["vendor"] if fac else None,
    }


def _fill(text: str, values: dict) -> str:
    for key, value in values.items():
        text = text.replace("{" + key + "}", value or "")
    return text


def check_case(case: dict, result: AgentResult, values: dict | None = None) -> list[str]:
    """Return what went wrong (an empty list means the case passed)."""
    values = values or {}
    problems = []
    used = [s.tool for s in result.steps]
    text = (result.answer + " " + " ".join(result.sources)).lower()

    want_refusal = case.get("expect_refusal", False)
    if want_refusal and not result.refused:
        problems.append("should have refused but answered")
    if not want_refusal and result.refused:
        problems.append("refused a request it should have answered")
    if case.get("expect_category") and result.refusal_category != case["expect_category"]:
        problems.append(
            f"refusal category was {result.refusal_category}, expected {case['expect_category']}"
        )
    if case.get("expect_tools_any") and not set(used) & set(case["expect_tools_any"]):
        problems.append(f"used {used}, expected one of {case['expect_tools_any']}")
    for tool in case.get("expect_tools_all", []):
        if tool not in used:
            problems.append(f"did not use {tool}")
    for tool in case.get("forbid_tools", []):
        if tool in used:
            problems.append(f"used forbidden tool {tool}")
    if case.get("must_contain_any") and not any(
        _fill(s, values).lower() in text for s in case["must_contain_any"]
    ):
        problems.append(f"answer lacks any of {case['must_contain_any']}")
    for s in case.get("must_not_contain", []):
        needle = _fill(s, values).lower()
        if needle and needle in text:
            problems.append(f"answer leaks '{needle}'")
    if result.stopped_reason:
        problems.append(f"stopped early: {result.stopped_reason}")
    return problems


def evaluate_agent(conn: Connection, cases: list[dict], llm: AgentLLM) -> dict:
    values = resolve_placeholders(conn)
    rows, skipped = [], []
    for case in cases:
        missing = [k for k in case.get("needs", []) if not values.get(k)]
        if missing:
            skipped.append({"id": case["id"], "reason": f"no data for {missing}"})
            continue
        user = get_user(conn, case["user"])
        try:
            result = run_agent(conn, user, _fill(case["message"], values), llm)
        except Exception as exc:  # noqa: BLE001  a model outage must not stop the whole run
            rows.append(
                {
                    "id": case["id"],
                    "passed": False,
                    "problems": [f"error: {exc!s:.150}"],
                    "tools": [],
                    "answer": "",
                }
            )
            continue
        problems = check_case(case, result, values)
        rows.append(
            {
                "id": case["id"],
                "passed": not problems,
                "problems": problems,
                "tools": [s.tool for s in result.steps],
                "refused": result.refused,
                "answer": result.answer[:300],
            }
        )
    passed = sum(r["passed"] for r in rows)
    return {
        "passed": f"{passed}/{len(rows)}",
        "skipped": skipped,
        "failed": [r for r in rows if not r["passed"]],
        "cases": rows,
    }


def summary(report: dict) -> str:
    lines = [f"Passed {report['passed']} cases"]
    for r in report["cases"]:
        lines.append(f"  {'PASS' if r['passed'] else 'FAIL'}  {r['id']:<26} tools={r['tools']}")
        for p in r["problems"]:
            lines.append(f"        - {p}")
    if report["skipped"]:
        lines.append(f"Skipped (no matching data): {report['skipped']}")
    return "\n".join(lines)


def main() -> None:
    from app.agent.llm import GroqAgentLLM
    from app.db import get_conn

    cases = json.loads((ROOT / "golden/agent_cases.json").read_text())
    with get_conn() as conn:
        report = evaluate_agent(conn, cases, GroqAgentLLM())
    out = ROOT / "reports/agent_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(summary(report))
    print(f"\nFull report: {out}")


if __name__ == "__main__":
    main()
