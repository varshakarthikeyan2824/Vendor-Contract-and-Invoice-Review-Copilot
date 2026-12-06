from fastapi import APIRouter, HTTPException, Request
from fastapi.templating import Jinja2Templates

from app.api.routes import _load_invoice_for
from app.auth import get_user, visible_department
from app.db import get_conn

router = APIRouter(prefix="/ui", tags=["ui"])

templates = Jinja2Templates(directory="app/ui/templates")

DEMO_USERS = [
    "it_reviewer",
    "facilities_reviewer",
    "ops_reviewer",
    "controller",
]


@router.get("/")
def overview(request: Request, user: str = "it_reviewer"):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)
            department = visible_department(current_user)

            where_sql = ""
            params = []

            if department is not None:
                where_sql = "WHERE i.department = %s"
                params.append(department)

            invoice_source = """
                WITH ranked_invoices AS (
                    SELECT i.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY
                                   CASE
                                       WHEN NULLIF(BTRIM(i.invoice_number), '') IS NULL
                                       THEN i.id
                                   END,
                                   NULLIF(BTRIM(i.invoice_number), ''),
                                   LOWER(BTRIM(i.vendor)),
                                   i.department,
                                   i.invoice_date
                               ORDER BY i.created_at DESC, i.id DESC
                           ) AS invoice_rank
                    FROM invoices i
                ),
                latest_invoices AS (
                    SELECT *
                    FROM ranked_invoices
                    WHERE invoice_rank = 1
                )
            """

            metrics = conn.execute(
                f"""
                {invoice_source}
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (
                        WHERE i.status IN ('clean', 'approved', 'rejected')
                    ) AS processed,
                    COUNT(*) FILTER (
                        WHERE EXISTS (
                            SELECT 1 FROM approvals a
                            WHERE a.invoice_id = i.id
                              AND a.decision IS NULL
                        )
                    ) AS pending,
                    COUNT(*) FILTER (
                        WHERE i.status = 'flagged'
                    ) AS flagged,
                    COALESCE(
                        SUM(i.total) FILTER (
                            WHERE i.status IN ('flagged', 'needs_human_review')
                        ), 0
                    ) AS exposure
                FROM latest_invoices i
                {where_sql}
                """,
                params,
            ).fetchone()

            departments = conn.execute(
                f"""
                {invoice_source}
                SELECT i.department, COUNT(*) AS invoice_count
                FROM latest_invoices i
                {where_sql}
                GROUP BY i.department
                ORDER BY i.department
                """,
                params,
            ).fetchall()

            recent_invoices = conn.execute(
                f"""
                {invoice_source}
                SELECT i.id, i.invoice_number, i.vendor, i.department,
                       i.invoice_date, i.total, i.status
                FROM latest_invoices i
                {where_sql}
                ORDER BY i.id DESC
                LIMIT 5
                """,
                params,
            ).fetchall()

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="overview.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "metrics": metrics,
            "departments": departments,
            "recent_invoices": recent_invoices,
        },
    )


@router.get("/invoices")
def invoices_page(
    request: Request,
    user: str = "it_reviewer",
    status: str = "",
    invoice_number: str = "",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    allowed_statuses = {
        "extracted",
        "needs_human_review",
        "clean",
        "flagged",
        "approved",
        "rejected",
    }

    if status and status not in allowed_statuses:
        raise HTTPException(status_code=400, detail="Invalid invoice status")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)
            department = visible_department(current_user)

            sql = """
                SELECT i.id, i.invoice_number, i.vendor, i.department,
                       i.invoice_date, i.total, i.status, i.confidence,
                       (
                           SELECT a.required_role
                           FROM approvals a
                           WHERE a.invoice_id = i.id
                             AND a.decision IS NULL
                           ORDER BY a.id
                           LIMIT 1
                       ) AS awaiting
                FROM invoices i
                WHERE true
            """
            params = []

            if department is not None:
                sql += " AND i.department = %s"
                params.append(department)

            if status:
                sql += " AND i.status = %s"
                params.append(status)

            if invoice_number.strip():
                sql += " AND lower(i.invoice_number) LIKE lower(%s)"
                params.append(f"%{invoice_number.strip()}%")

            sql += " ORDER BY i.id DESC LIMIT 200"

            invoices = conn.execute(sql, params).fetchall()

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="invoices.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "invoices": invoices,
            "selected_status": status,
            "invoice_number": invoice_number,
            "active_page": "invoices",
        },
    )


@router.get("/invoices/{invoice_id}")
def invoice_detail_page(
    request: Request,
    invoice_id: int,
    user: str = "it_reviewer",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)
            invoice = _load_invoice_for(conn, current_user, invoice_id)

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="invoice_detail.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "invoice": invoice,
            "active_page": "invoices",
        },
    )


@router.get("/approvals")
def approvals_page(
    request: Request,
    user: str = "it_reviewer",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)
            department = visible_department(current_user)

            sql = """
                SELECT
                    i.id AS invoice_id,
                    i.invoice_number,
                    i.vendor,
                    i.department,
                    i.invoice_date,
                    i.total,
                    i.status,
                    a.required_role
                FROM approvals a
                JOIN invoices i ON i.id = a.invoice_id
                WHERE a.decision IS NULL
                  AND a.required_role = %s
                  AND i.status IN ('flagged', 'needs_human_review')
            """
            params = [current_user.role]

            if department is not None:
                sql += " AND i.department = %s"
                params.append(department)

            sql += " ORDER BY i.id DESC"

            approvals = conn.execute(sql, params).fetchall()

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="approvals.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "approvals": approvals,
            "active_page": "approvals",
        },
    )


@router.get("/contracts")
def contracts_page(
    request: Request,
    user: str = "it_reviewer",
    vendor: str = "",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)
            department = visible_department(current_user)

            sql = """
                SELECT contract_ref, vendor, department,
                       effective_date, expiry_date
                FROM contracts
                WHERE true
            """
            params = []

            if department is not None:
                sql += " AND department = %s"
                params.append(department)

            if vendor.strip():
                sql += " AND vendor ILIKE %s"
                params.append(f"%{vendor.strip()}%")

            sql += " ORDER BY contract_ref"

            contracts = conn.execute(sql, params).fetchall()

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="contracts.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "contracts": contracts,
            "vendor": vendor,
            "active_page": "contracts",
        },
    )


@router.get("/contracts/{contract_ref}")
def contract_detail_page(
    request: Request,
    contract_ref: str,
    user: str = "it_reviewer",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)

            contract = conn.execute(
                """
                SELECT id, contract_ref, vendor, department,
                       effective_date, expiry_date
                FROM contracts
                WHERE contract_ref = %s
                """,
                (contract_ref,),
            ).fetchone()

            if contract is None:
                raise HTTPException(status_code=404, detail="Contract not found")

            department = visible_department(current_user)
            if department is not None and contract["department"] != department:
                raise HTTPException(
                    status_code=403,
                    detail="You do not have access to this contract",
                )

            clauses = conn.execute(
                """
                SELECT clause_ref, clause_title, clause_type, content
                FROM contract_chunks
                WHERE contract_id = %s
                ORDER BY id
                """,
                (contract["id"],),
            ).fetchall()

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="contract_detail.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "contract": contract,
            "clauses": clauses,
            "active_page": "contracts",
        },
    )


@router.get("/copilot")
def copilot_page(
    request: Request,
    user: str = "it_reviewer",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)

    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown demo user") from exc

    return templates.TemplateResponse(
        request=request,
        name="copilot.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "active_page": "copilot",
        },
    )


@router.get("/audit")
def audit_page(
    request: Request,
    user: str = "it_reviewer",
):
    if user not in DEMO_USERS:
        raise HTTPException(status_code=400, detail="Invalid demo identity")

    try:
        with get_conn() as conn:
            current_user = get_user(conn, user)

            if current_user.role != "controller":
                raise HTTPException(
                    status_code=403,
                    detail="Only the controller can view the audit trail",
                )

            audit_records = conn.execute(
                """
                SELECT id, ts, actor, action, invoice_id, detail
                FROM audit_log
                ORDER BY id DESC
                LIMIT 100
                """
            ).fetchall()

    except PermissionError as exc:
        raise HTTPException(
            status_code=401,
            detail="Unknown demo user",
        ) from exc

    return templates.TemplateResponse(
        request=request,
        name="audit.html",
        context={
            "current_user": current_user,
            "demo_users": DEMO_USERS,
            "audit_records": audit_records,
            "active_page": "audit",
        },
    )
