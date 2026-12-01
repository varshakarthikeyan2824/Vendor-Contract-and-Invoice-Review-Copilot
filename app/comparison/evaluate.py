"""Score the comparison engine against the golden set.

Run after extraction (python -m app.extraction.evaluate --save):
    python -m app.comparison.evaluate
It processes every stored invoice as the controller, then compares each result with the
golden set. Writes reports/comparison_eval.json.
"""

import json
from collections import Counter, defaultdict
from pathlib import Path

from psycopg import Connection

from app.auth import get_user
from app.comparison.process import process_all

ROOT = Path(__file__).resolve().parents[2]


def score(conn: Connection, golden: list[dict]) -> dict:
    by_category = defaultdict(lambda: Counter(total=0, correct=0))
    problems, missing = [], []
    status_ok = types_ok = citations_ok = citations_total = 0
    false_alarms, missed_errors = [], []

    for g in golden:
        row = conn.execute(
            "SELECT id, status FROM invoices WHERE source_file = %s", (g["file"],)
        ).fetchone()
        if row is None:
            missing.append(g["file"])
            continue
        got = conn.execute(
            "SELECT finding_type, citation FROM findings WHERE invoice_id = %s", (row["id"],)
        ).fetchall()

        got_types = sorted(f["finding_type"] for f in got)
        want_types = sorted(e["type"] for e in g["expected_findings"])
        s_ok = row["status"] == g["expected_status"]
        t_ok = got_types == want_types
        c_ok = True
        for e in g["expected_findings"]:
            if e["citation"]:
                citations_total += 1
                hit = any(
                    f["finding_type"] == e["type"] and f["citation"] == e["citation"] for f in got
                )
                citations_ok += hit
                c_ok &= hit

        status_ok += s_ok
        types_ok += t_ok
        by_category[g["category"]]["total"] += 1
        by_category[g["category"]]["correct"] += s_ok and t_ok and c_ok
        if g["expected_status"] == "clean" and row["status"] != "clean":
            false_alarms.append(g["file"])
        if g["expected_status"] == "flagged" and row["status"] == "clean":
            missed_errors.append(g["file"])
        if not (s_ok and t_ok and c_ok):
            problems.append(
                {"file": g["file"], "status": row["status"], "got": got_types, "want": want_types}
            )

    n = len(golden) - len(missing)
    return {
        "invoices_scored": n,
        "not_in_database": missing,
        "status_correct": f"{status_ok}/{n}",
        "findings_exact": f"{types_ok}/{n}",
        "citations_correct": f"{citations_ok}/{citations_total}",
        "false_alarms_on_clean_invoices": false_alarms,
        "missed_errors": missed_errors,
        "by_category": {k: f"{v['correct']}/{v['total']}" for k, v in sorted(by_category.items())},
        "problems": problems,
    }


def summary(report: dict) -> str:
    lines = [
        f"Scored {report['invoices_scored']} invoices",
        f"Status correct: {report['status_correct']}",
        f"Findings exactly right: {report['findings_exact']}",
        f"Citations correct: {report['citations_correct']}",
        "False alarms (clean invoice flagged): "
        f"{report['false_alarms_on_clean_invoices'] or 'none'}",
        f"Missed errors (bad invoice passed): {report['missed_errors'] or 'none'}",
        "By category: " + ", ".join(f"{k} {v}" for k, v in report["by_category"].items()),
    ]
    if report["not_in_database"]:
        lines.append(f"Not in database (run extraction first): {report['not_in_database']}")
    if report["problems"]:
        lines.append(f"Problems: {report['problems']}")
    return "\n".join(lines)


def main() -> None:
    from app.db import get_conn

    golden = json.loads((ROOT / "golden/golden_set.json").read_text())
    with get_conn() as conn:
        process_all(conn, get_user(conn, "controller"))
        report = score(conn, golden)
    out = ROOT / "reports/comparison_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(summary(report))
    print(f"\nFull report: {out}")


if __name__ == "__main__":
    main()
