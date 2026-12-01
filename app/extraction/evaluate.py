"""Score extraction against the golden set: field accuracy and human-review routing.

Run (needs GROQ_API_KEY; ~37 model calls):
    python -m app.extraction.evaluate                 # all invoices
    python -m app.extraction.evaluate --limit 5       # quick trial
    python -m app.extraction.evaluate --save          # also store results in the database
Writes reports/extraction_eval.json.
"""

import argparse
import json
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from app.extraction.extractor import ExtractionResult, extract_invoice
from app.extraction.schema import InvoiceExtraction

ROOT = Path(__file__).resolve().parents[2]
FIELDS = ("vendor", "invoice_number", "invoice_date", "department", "subtotal", "tax", "total")
UNREADABLE = ("incomplete", "blurry")  # we judge these on routing only, not on field values


def _same(got, want) -> bool:
    if got is None or want is None:
        return got is None and want is None
    if isinstance(want, int | float):
        return abs(float(got) - float(want)) < 0.01
    return str(got) == str(want)


def _lines_match(ex: InvoiceExtraction, expected: list[dict]) -> bool:
    if len(ex.lines) != len(expected):
        return False
    return all(
        ln.description == e["description"]
        and _same(ln.quantity, e["quantity"])
        and _same(ln.unit_rate, e["unit_rate"])
        and _same(ln.amount, e["amount"])
        for ln, e in zip(ex.lines, expected, strict=True)
    )


def wrong_fields(ex: InvoiceExtraction | None, expected: dict) -> list[str]:
    if ex is None:
        return [*FIELDS, "lines"]
    wrong = [f for f in FIELDS if not _same(getattr(ex, f), expected[f])]
    if not _lines_match(ex, expected["lines"]):
        wrong.append("lines")
    return wrong


def evaluate(
    golden: list[dict], invoices_dir: Path, extract_fn: Callable[[Path], ExtractionResult]
) -> dict:
    hits, attempts = Counter(), Counter()
    scored = fully_correct = routing_correct = 0
    failures, errors, missed, false_alarms = [], [], [], []

    for g in golden:
        try:
            result = extract_fn(invoices_dir / g["file"])
        except Exception as exc:  # noqa: BLE001  one bad call must not stop the run
            errors.append({"file": g["file"], "error": str(exc)[:200]})
            continue
        attempts[result.attempts] += 1

        want_review = g["expected_status"] == "needs_human_review"
        routing_correct += want_review == result.needs_review
        if want_review and not result.needs_review:
            missed.append(g["file"])
        if result.needs_review and not want_review:
            false_alarms.append({"file": g["file"], "issues": result.issues})

        if g["category"] in UNREADABLE:
            continue
        scored += 1
        wrong = wrong_fields(result.extraction, g["expected_extraction"])
        for f in (*FIELDS, "lines"):
            hits[f] += f not in wrong
        if wrong:
            failures.append({"file": g["file"], "wrong_fields": wrong})
        else:
            fully_correct += 1

    done = len(golden) - len(errors)
    return {
        "invoices_total": len(golden),
        "invoices_processed": done,
        "errors": errors,
        "scored_for_fields": scored,
        "field_accuracy": {f: round(hits[f] / scored, 3) for f in (*FIELDS, "lines")}
        if scored
        else {},
        "fully_correct": f"{fully_correct}/{scored}",
        "routing_correct": f"{routing_correct}/{done}",
        "missed_reviews": missed,
        "false_alarms": false_alarms,
        "attempts": dict(attempts),
        "failures": failures,
    }


def summary(report: dict) -> str:
    lines = [
        f"Processed {report['invoices_processed']}/{report['invoices_total']} invoices",
        f"Fully correct (readable invoices): {report['fully_correct']}",
        "Field accuracy: " + ", ".join(f"{k} {v:.0%}" for k, v in report["field_accuracy"].items()),
        f"Review routing correct: {report['routing_correct']}",
        f"Missed reviews (dangerous): {report['missed_reviews'] or 'none'}",
        f"False alarms: {[f['file'] for f in report['false_alarms']] or 'none'}",
        f"Model attempts per invoice: {report['attempts']}",
    ]
    if report["failures"]:
        lines.append(f"Wrong fields: {report['failures']}")
    if report["errors"]:
        lines.append(f"API/other errors: {report['errors']}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--limit", type=int, help="only the first N invoices")
    parser.add_argument("--category", help="only one category, e.g. clean or wrong_rate")
    parser.add_argument("--save", action="store_true", help="store results in the database")
    args = parser.parse_args()

    golden = json.loads((ROOT / "golden/golden_set.json").read_text())
    if args.category:
        golden = [g for g in golden if g["category"] == args.category]
    if args.limit:
        golden = golden[: args.limit]

    from app.extraction.llm import GroqChat

    chat = GroqChat()
    with ExitStack() as stack:
        conn = None
        if args.save:
            from app.db import get_conn
            from app.extraction.store import save_extraction

            conn = stack.enter_context(get_conn())

        def run_one(path: Path) -> ExtractionResult:
            result = extract_invoice(path, chat)
            if conn is not None:
                save_extraction(conn, result, path.name)
                conn.commit()  # keep each invoice even if a later one fails
            return result

        report = evaluate(golden, ROOT / "data/invoices", run_one)

    out = ROOT / "reports/extraction_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(summary(report))
    print(f"\nFull report: {out}")


if __name__ == "__main__":
    main()
