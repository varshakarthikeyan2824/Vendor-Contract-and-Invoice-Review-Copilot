"""The HTTP API: upload and review invoices, record decisions, read contracts and the audit log.

Every endpoint takes the caller from the X-User header and enforces department and role rules
on the server. Nothing here is trusted to the UI.
"""

import re
from pathlib import Path
from typing import Literal
from uuid import uuid4

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, UploadFile
from openai import APIError
from psycopg import Connection
from pydantic import BaseModel, Field

from app.api.deps import current_user, current_user_function, get_chat, get_db
from app.approvals.service import StateError, decide
from app.auth import User, visible_department
from app.comparison.process import process_invoice
from app.config import settings
from app.extraction.extractor import extract_invoice
from app.extraction.store import save_extraction
from app.integrations.n8n import notify_n8n

log = structlog.get_logger()
router = APIRouter()

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SIGNATURES = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG",),
    ".jpg": (b"\xff\xd8",),
    ".jpeg": (b"\xff\xd8",),
}
Status = Literal["extracted", "needs_human_review", "clean", "flagged", "approved", "rejected"]


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = Field(min_length=3, max_length=2000, description="Why you decided this")


# ---- helpers ----------------------------------------------------------------------------


def _money(value) -> float | None:
    """Postgres numerics arrive as Decimal; the API returns plain JSON numbers."""
    return None if value is None else float(value)


def _check_invoice_access(user: User, department: str | None) -> None:
    allowed = visible_department(user)
    if allowed is not None and department != allowed:
        raise HTTPException(status_code=403, detail="You do not have access to this invoice")


def invoice_detail(conn: Connection, invoice_id: int) -> dict:
    inv = conn.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    findings = conn.execute(
        """SELECT f.finding_type AS type, f.explanation, f.expected, f.actual, f.citation,
                  c.content AS clause_text
           FROM findings f LEFT JOIN contract_chunks c ON c.id = f.chunk_id
           WHERE f.invoice_id = %s ORDER BY f.id""",
        (invoice_id,),
    ).fetchall()
    history = conn.execute(
        """SELECT a.required_role AS stage, u.name AS decided_by, a.decision, a.comment,
                  a.decided_at
           FROM approvals a LEFT JOIN users u ON u.id = a.decided_by
           WHERE a.invoice_id = %s ORDER BY a.id""",
        (invoice_id,),
    ).fetchall()
    payload = inv["extraction"] or {}
    awaiting = next((h["stage"] for h in history if h["decision"] is None), None)
    return {
        "id": inv["id"],
        "source_file": inv["source_file"],
        "invoice_number": inv["invoice_number"],
        "vendor": inv["vendor"],
        "department": inv["department"],
        "invoice_date": inv["invoice_date"],
        "total": _money(inv["total"]),
        "status": inv["status"],
        "confidence": inv["confidence"],
        "extracted": payload.get("extracted"),
        "extraction_issues": payload.get("issues", []),
        "findings": findings,
        "decision_history": history,
        "awaiting": awaiting,
    }


def _load_invoice_for(conn: Connection, user: User, invoice_id: int) -> dict:
    row = conn.execute("SELECT department FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _check_invoice_access(user, row["department"])
    return invoice_detail(conn, invoice_id)


# ---- invoices -----------------------------------------------------------------------------


@router.post("/invoices", status_code=201, tags=["invoices"])
def upload_invoice(
    file: UploadFile,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_user_function),
    conn: Connection = Depends(get_db, scope="function"),
    chat=Depends(get_chat),
) -> dict:
    """Upload an invoice (PDF, PNG or JPG): extract it, check it against its contract."""
    original = Path(file.filename or "").name
    suffix = Path(original).suffix.lower()
    if suffix not in SIGNATURES:
        raise HTTPException(status_code=415, detail="Only PDF, PNG and JPG files are accepted")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 10 MB")
    if not data.startswith(SIGNATURES[suffix]):
        raise HTTPException(status_code=415, detail="File content does not match its extension")

    safe = re.sub(r"[^A-Za-z0-9._-]", "_", original)[:80]
    path = Path(settings.upload_dir) / f"{uuid4().hex[:8]}_{safe}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)

    try:
        result = extract_invoice(path, chat)
    except APIError as exc:
        path.unlink(missing_ok=True)
        log.error(
            "extraction_service_failed",
            error_type=type(exc).__name__,
            http_status=getattr(exc, "status_code", None),
            error=str(exc)[:300],
        )
        raise HTTPException(status_code=502, detail="Extraction service is unavailable") from exc
    except Exception as exc:  # noqa: BLE001  unreadable or corrupt file
        path.unlink(missing_ok=True)
        log.warning("invoice_unreadable", file=original, error=str(exc)[:200])
        raise HTTPException(status_code=422, detail="The file could not be read") from exc

    ex = result.extraction
    department = (ex.department if ex else None) or user.department
    if user.role == "reviewer" and department != user.department:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=403, detail="This invoice belongs to another department")

    invoice_id = save_extraction(conn, result, path.name, department=department)
    outcome = process_invoice(conn, user, invoice_id)
    log.info(
        "invoice_uploaded",
        invoice_id=invoice_id,
        user=user.name,
        status=outcome.status,
        findings=[f.type for f in outcome.findings],
        confidence=result.confidence,
    )

    response = invoice_detail(conn, invoice_id)

    if outcome.status in {"flagged", "needs_human_review"}:
        background_tasks.add_task(
            notify_n8n,
            "invoice_flagged" if outcome.status == "flagged" else "invoice_needs_human_review",
            {
                "invoice_id": invoice_id,
                "invoice_number": response["invoice_number"],
                "vendor": response["vendor"],
                "department": response["department"],
                "total": response["total"],
                "status": response["status"],
                "awaiting": response["awaiting"],
            },
        )

    return response


@router.get("/invoices", tags=["invoices"])
def list_invoices(
    status: Status | None = None,
    invoice_number: str | None = Query(
        default=None, max_length=100, description="Find by the number printed on the invoice"
    ),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
) -> list[dict]:
    """Invoices you may see: your department's (controllers: all), newest first."""
    sql = """SELECT i.id, i.invoice_number, i.vendor, i.department, i.invoice_date, i.total,
                    i.status, i.confidence,
                    (SELECT a.required_role FROM approvals a
                     WHERE a.invoice_id = i.id AND a.decision IS NULL
                     ORDER BY a.id LIMIT 1) AS awaiting
             FROM invoices i WHERE true"""
    params: list = []
    department = visible_department(user)
    if department is not None:
        sql += " AND i.department = %s"
        params.append(department)
    if status is not None:
        sql += " AND i.status = %s"
        params.append(status)
    if invoice_number is not None:
        sql += " AND lower(i.invoice_number) = lower(%s)"
        params.append(invoice_number.strip())
    sql += " ORDER BY i.id DESC LIMIT %s"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [{**r, "total": _money(r["total"])} for r in rows]


@router.get("/contracts", tags=["contracts"])
def list_contracts(
    vendor: str | None = Query(default=None, min_length=1, max_length=200),
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
) -> list[dict]:
    sql = """SELECT contract_ref, vendor, department, effective_date, expiry_date
             FROM contracts WHERE true"""
    params: list = []

    department = visible_department(user)
    if department is not None:
        sql += " AND department = %s"
        params.append(department)

    if vendor:
        sql += " AND vendor ILIKE %s"
        params.append(f"%{vendor.strip()}%")

    return conn.execute(sql + " ORDER BY contract_ref", params).fetchall()


@router.get("/invoices/{invoice_id}", tags=["invoices"])
def get_invoice(
    invoice_id: int, user: User = Depends(current_user), conn: Connection = Depends(get_db)
) -> dict:
    """One invoice with its findings, the cited clauses and the decision history."""
    return _load_invoice_for(conn, user, invoice_id)


@router.post("/invoices/{invoice_id}/decision", tags=["approval"])
def decide_invoice(
    invoice_id: int,
    body: DecisionRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_user_function),
    conn: Connection = Depends(get_db, scope="function"),
) -> dict:
    """Approve or reject a flagged invoice. A comment is required. Recorded in the audit log."""
    try:
        result = decide(
            conn,
            user,
            invoice_id,
            "approved" if body.decision == "approve" else "rejected",
            body.comment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log.info(
        "decision_recorded",
        invoice_id=invoice_id,
        user=user.name,
        decision=result.decision,
        stage=result.stage_role,
        status=result.status,
    )
    response = invoice_detail(conn, invoice_id)

    background_tasks.add_task(
        notify_n8n,
        "approval_decided",
        {
            "invoice_id": invoice_id,
            "invoice_number": response["invoice_number"],
            "vendor": response["vendor"],
            "department": response["department"],
            "decision": result.decision,
            "stage_role": result.stage_role,
            "status": result.status,
            "awaiting": result.awaiting,
        },
    )

    return {"result": result.__dict__, "invoice": response}


# ---- contracts ----------------------------------------------------------------------------


@router.get("/contracts/{contract_ref}", tags=["contracts"])
def get_contract(
    contract_ref: str, user: User = Depends(current_user), conn: Connection = Depends(get_db)
) -> dict:
    """A contract and its clauses. Refused (403) if it belongs to another department."""
    row = conn.execute(
        "SELECT * FROM contracts WHERE contract_ref = %s", (contract_ref,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    allowed = visible_department(user)
    if allowed is not None and row["department"] != allowed:
        log.warning("contract_access_refused", user=user.name, contract=contract_ref)
        raise HTTPException(status_code=403, detail="You do not have access to this contract")
    clauses = conn.execute(
        """SELECT clause_ref, clause_title, clause_type, content
           FROM contract_chunks WHERE contract_id = %s ORDER BY id""",
        (row["id"],),
    ).fetchall()
    return {
        "contract_ref": row["contract_ref"],
        "vendor": row["vendor"],
        "department": row["department"],
        "effective_date": row["effective_date"],
        "expiry_date": row["expiry_date"],
        "clauses": clauses,
    }


# ---- audit log ----------------------------------------------------------------------------


@router.get("/audit", tags=["audit"])
def audit_log(
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
) -> list[dict]:
    """The full audit trail. Controllers only."""
    if user.role != "controller":
        raise HTTPException(status_code=403, detail="Only the controller can view the audit log")
    return conn.execute(
        "SELECT id, ts, actor, action, invoice_id, detail FROM audit_log ORDER BY id DESC LIMIT %s",
        (limit,),
    ).fetchall()
