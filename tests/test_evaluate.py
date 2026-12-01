"""The evaluation harness, tested with scripted fake models (no network)."""

import json
from pathlib import Path

from app.extraction.evaluate import evaluate, summary
from app.extraction.extractor import extract_invoice

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
BY_FILE = {g["file"]: g for g in GOLDEN}
KEYS = ("vendor", "invoice_number", "invoice_date", "department", "lines", "subtotal", "tax")


class Scripted:
    def __init__(self, reply: str):
        self.reply = reply

    def complete(self, messages, *, vision=False):
        return self.reply


def reply_for(g, **overrides) -> str:
    ex = g["expected_extraction"]
    data = {k: ex[k] for k in (*KEYS, "total")} | {"legibility": "high"} | overrides
    return json.dumps(data)


def perfect(path: Path):
    return extract_invoice(path, Scripted(reply_for(BY_FILE[path.name])))


def test_a_perfect_model_scores_100_percent():
    report = evaluate(GOLDEN, ROOT / "data/invoices", perfect)
    assert report["scored_for_fields"] == 35  # incomplete and blurry are judged on routing only
    assert all(v == 1.0 for v in report["field_accuracy"].values())
    assert report["fully_correct"] == "35/35"
    assert report["routing_correct"] == "37/37"
    assert report["missed_reviews"] == [] and report["false_alarms"] == []


def test_a_wrong_value_is_counted_and_named():
    victim = next(g for g in GOLDEN if g["category"] == "clean")

    def sloppy(path: Path):
        g = BY_FILE[path.name]
        extra = {"total": g["expected_extraction"]["total"] + 1} if g is victim else {}
        return extract_invoice(path, Scripted(reply_for(g, **extra)))

    report = evaluate(GOLDEN, ROOT / "data/invoices", sloppy)
    assert report["field_accuracy"]["total"] == round(34 / 35, 3)
    assert report["field_accuracy"]["vendor"] == 1.0
    assert report["failures"] == [{"file": victim["file"], "wrong_fields": ["total"]}]


def test_one_api_error_does_not_stop_the_run():
    def flaky(path: Path):
        if path.name == GOLDEN[0]["file"]:
            raise RuntimeError("429 rate limited")
        return perfect(path)

    report = evaluate(GOLDEN, ROOT / "data/invoices", flaky)
    assert report["invoices_processed"] == 36
    assert report["errors"][0]["file"] == GOLDEN[0]["file"]


def test_a_model_that_never_flags_anything_is_shown_as_dangerous():
    """Pretend extraction always 'succeeds' with no issues: the missed reviews must be listed."""
    from app.extraction.extractor import ExtractionResult

    def overconfident(path: Path):
        real = perfect(path)
        return ExtractionResult(real.extraction, [], 1.0, False, real.source_kind, 1)

    report = evaluate(GOLDEN, ROOT / "data/invoices", overconfident)
    assert len(report["missed_reviews"]) == 2


def test_summary_is_readable():
    report = evaluate(GOLDEN[:3], ROOT / "data/invoices", perfect)
    text = summary(report)
    assert "Processed 3/3" in text and "Missed reviews (dangerous): none" in text
