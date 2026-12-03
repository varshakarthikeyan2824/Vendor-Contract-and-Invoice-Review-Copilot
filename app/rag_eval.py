"""Measure retrieval quality and calibrate the 'not found' threshold.

Needs the contracts ingested with the REAL embedding model:
    python -m app.rag_eval
For each question in golden/rag_questions.json it records the best clause found and its
similarity score. Answerable questions should find the right clause; unanswerable ones should
score below the threshold, so the assistant says "not found" instead of guessing.
"""

import json
from collections.abc import Callable
from pathlib import Path

from psycopg import Connection

from app.auth import User, get_user
from app.config import settings
from app.embeddings import embed_query
from app.retrieval import search_clauses

ROOT = Path(__file__).resolve().parent.parent


def evaluate_rag(
    conn: Connection,
    user: User,
    questions: list[dict],
    embed: Callable[[str], list[float]] = embed_query,
    threshold: float | None = None,
) -> dict:
    threshold = settings.min_relevance if threshold is None else threshold
    answerable = hit1 = hit3 = found = 0
    unanswerable = correctly_not_found = 0
    ans_scores, unans_scores = [], []
    misses, false_answers = [], []

    for q in questions:
        hits = search_clauses(conn, user, embed(q["question"]), top_k=3)
        top = hits[0].score if hits else 0.0
        if q["expect"] is None:
            unanswerable += 1
            unans_scores.append(top)
            if top < threshold:
                correctly_not_found += 1
            else:
                false_answers.append(
                    {
                        "question": q["question"],
                        "score": round(top, 3),
                        "would_cite": hits[0].citation,
                    }
                )
            continue

        answerable += 1
        ans_scores.append(top)
        want = (q["expect"]["contract"], q["expect"]["clause_type"])
        got = [(h.contract_ref, h.clause_type) for h in hits]
        hit1 += bool(got) and got[0] == want
        hit3 += want in got
        found += top >= threshold
        if not got or got[0] != want:
            misses.append(
                {
                    "question": q["question"],
                    "expected": list(want),
                    "got": [h.citation for h in hits[:1]],
                    "score": round(top, 3),
                }
            )

    lowest_answerable = min(ans_scores) if ans_scores else None
    highest_unanswerable = max(unans_scores) if unans_scores else None
    separable = (
        lowest_answerable is not None
        and highest_unanswerable is not None
        and lowest_answerable > highest_unanswerable
    )
    return {
        "threshold_used": threshold,
        "answerable": {
            "n": answerable,
            "right_clause_ranked_first": f"{hit1}/{answerable}",
            "right_clause_in_top_3": f"{hit3}/{answerable}",
            "scored_above_threshold": f"{found}/{answerable}",
            "lowest_top_score": round(lowest_answerable, 3) if ans_scores else None,
        },
        "unanswerable": {
            "n": unanswerable,
            "correctly_not_found": f"{correctly_not_found}/{unanswerable}",
            "highest_top_score": round(highest_unanswerable, 3) if unans_scores else None,
        },
        "scores_separate_cleanly": separable,
        "suggested_threshold": (
            round((lowest_answerable + highest_unanswerable) / 2, 2) if separable else None
        ),
        "wrong_or_missed": misses,
        "unanswerable_but_would_answer": false_answers,
    }


def summary(report: dict) -> str:
    a, u = report["answerable"], report["unanswerable"]
    lines = [
        f"Threshold in use: {report['threshold_used']}",
        f"Answerable questions ({a['n']}): right clause first {a['right_clause_ranked_first']}, "
        f"in top 3 {a['right_clause_in_top_3']}, above threshold {a['scored_above_threshold']} "
        f"(lowest top score {a['lowest_top_score']})",
        f"Unanswerable questions ({u['n']}): correctly 'not found' {u['correctly_not_found']} "
        f"(highest top score {u['highest_top_score']})",
    ]
    if report["scores_separate_cleanly"]:
        lines.append(
            f"Scores separate cleanly. Suggested MIN_RELEVANCE={report['suggested_threshold']}"
        )
    else:
        lines.append(
            "Scores overlap: no single threshold is perfect. The assistant's own check that the "
            "clause text really answers the question is the second line of defence."
        )
    if report["wrong_or_missed"]:
        lines.append(f"Wrong or missed: {json.dumps(report['wrong_or_missed'], indent=1)}")
    if report["unanswerable_but_would_answer"]:
        lines.append(
            f"Unanswerable but scored above threshold: "
            f"{json.dumps(report['unanswerable_but_would_answer'], indent=1)}"
        )
    return "\n".join(lines)


def main() -> None:
    from app.db import get_conn

    questions = json.loads((ROOT / "golden/rag_questions.json").read_text())
    with get_conn() as conn:
        report = evaluate_rag(conn, get_user(conn, "controller"), questions)
    out = ROOT / "reports/rag_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(summary(report))
    print(f"\nFull report: {out}")


if __name__ == "__main__":
    main()
