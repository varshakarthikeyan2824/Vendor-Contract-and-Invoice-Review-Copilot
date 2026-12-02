"""Run the comparison for stored invoices: set the status, save findings, write the audit log."""

from dataclasses import dataclass

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.approvals.service import clear_approvals, open_approvals
from app.auth import User, visible_department
from app.comparison.contracts import find_contract
from app.comparison.engine import (
    Finding,
    compare,
    low_confidence_finding,
    unknown_vendor_finding,
)
from app.extraction.schema import InvoiceExtraction

PROCESSABLE = ("extracted", "needs_human_review", "clean", "flagged")


@dataclass
class ProcessResult:
    invoice_id: int
    status: str
    findings: list[Finding]


def process_invoice(conn: Connection, user: User, invoice_id: int) -> ProcessResult:
    row = conn.execute(
        "SELECT id, status, department, total, extraction FROM invoices WHERE id = %s",
        (invoice_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"Invoice {invoice_id} not found")

    allowed = visible_department(user)
    if allowed is not None and row["department"] != allowed:
        raise PermissionError(f"{user.name} may not process invoices from other departments")
    if row["status"] not in PROCESSABLE:
        raise ValueError(f"Invoice {invoice_id} is already {row['status']}; it cannot be rerun")

    payload = row["extraction"] or {}
    extracted = payload.get("extracted")
    trusted = row["status"] != "needs_human_review" and extracted is not None

    if not trusted:
        findings = [low_confidence_finding(payload.get("issues", []))]
        status = "needs_human_review"
    else:
        ex = InvoiceExtraction.model_validate(extracted)
        contract = find_contract(conn, user, ex.vendor, ex.invoice_date)
        findings = (
            [unknown_vendor_finding(ex.vendor)] if contract is None else compare(ex, contract)
        )
        status = "flagged" if findings else "clean"

    conn.execute("DELETE FROM findings WHERE invoice_id = %s", (invoice_id,))
    for f in findings:
        conn.execute(
            """INSERT INTO findings
                   (invoice_id, finding_type, explanation, expected, actual, chunk_id, citation)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (invoice_id, f.type, f.explanation, f.expected, f.actual, f.chunk_id, f.citation),
        )
    conn.execute("UPDATE invoices SET status = %s WHERE id = %s", (status, invoice_id))
    if status == "clean":
        clear_approvals(conn, invoice_id)
    else:  # flagged or needs_human_review: a person must decide
        total = float(row["total"]) if row["total"] is not None else None
        open_approvals(conn, invoice_id, total, status)
    conn.execute(
        "INSERT INTO audit_log (actor, action, invoice_id, detail) VALUES (%s, %s, %s, %s)",
        (
            user.name,
            "invoice_compared",
            invoice_id,
            Jsonb({"status": status, "findings": [f.type for f in findings]}),
        ),
    )
    return ProcessResult(invoice_id, status, findings)


def process_all(conn: Connection, user: User) -> list[ProcessResult]:
    """Process every invoice this user is allowed to see."""
    sql = "SELECT id FROM invoices WHERE status = ANY(%s)"
    params: list = [list(PROCESSABLE)]
    department = visible_department(user)
    if department is not None:
        sql += " AND department = %s"
        params.append(department)
    ids = [r["id"] for r in conn.execute(sql + " ORDER BY id", params).fetchall()]
    return [process_invoice(conn, user, i) for i in ids]
