"""Save an extraction result to the invoices table and record it in the audit log."""

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.extraction.extractor import ExtractionResult


def save_extraction(
    conn: Connection,
    result: ExtractionResult,
    source_file: str,
    department: str | None = None,
) -> int:
    """Insert or update the invoice for this file. Returns the invoice id.

    Re-processing a file refreshes it, but never overwrites an invoice that has already
    moved past extraction (flagged, approved, rejected): that history must be kept.
    """
    ex = result.extraction
    status = "needs_human_review" if result.needs_review else "extracted"
    payload = {
        "extracted": ex.model_dump(mode="json") if ex else None,
        "issues": result.issues,
        "attempts": result.attempts,
        "source_kind": result.source_kind,
        "error": result.error,
    }
    row = conn.execute(
        """
        INSERT INTO invoices
            (invoice_number, vendor, department, invoice_date, total, status,
             confidence, extraction, source_file)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (source_file) DO UPDATE SET
            invoice_number = EXCLUDED.invoice_number, vendor = EXCLUDED.vendor,
            department = EXCLUDED.department, invoice_date = EXCLUDED.invoice_date,
            total = EXCLUDED.total, status = EXCLUDED.status,
            confidence = EXCLUDED.confidence, extraction = EXCLUDED.extraction
        WHERE invoices.status IN ('extracted', 'needs_human_review')
        RETURNING id
        """,
        (
            ex.invoice_number if ex else None,
            ex.vendor if ex else None,
            department or (ex.department if ex else None),
            ex.invoice_date if ex else None,
            ex.total if ex else None,
            status,
            result.confidence,
            Jsonb(payload),
            source_file,
        ),
    ).fetchone()
    if row is None:
        raise ValueError(f"{source_file} has already been processed past extraction; not changed")

    invoice_id = row["id"]
    conn.execute(
        "INSERT INTO audit_log (actor, action, invoice_id, detail) VALUES (%s, %s, %s, %s)",
        (
            "system",
            "invoice_extracted",
            invoice_id,
            Jsonb({"status": status, "confidence": result.confidence, "issues": result.issues}),
        ),
    )
    return invoice_id
