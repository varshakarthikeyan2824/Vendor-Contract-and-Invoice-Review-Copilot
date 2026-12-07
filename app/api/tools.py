"""The two agent tools as typed HTTP endpoints: find_contract and compare_invoice.

Both use the same caller identity and the same department rules as the rest of the API, and
both return clear errors instead of crashing. The agent calls the same functions in-process.
"""

from datetime import date

import structlog
from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from pydantic import BaseModel, Field

from app.api.deps import current_user, get_db
from app.approvals.service import StateError, pending_stage
from app.auth import User
from app.comparison.contracts import find_contract
from app.comparison.process import process_invoice

log = structlog.get_logger()
router = APIRouter(prefix="/tools", tags=["agent tools"])

NOT_FOUND_MESSAGE = "No contract found for that vendor"  # same text for "missing" and "not yours"


class FindContractRequest(BaseModel):
    vendor: str = Field(min_length=2, max_length=200, description="Vendor name as on the invoice")
    on_date: date | None = Field(default=None, description="Prefer the contract valid on this date")


class ClauseOut(BaseModel):
    citation: str
    text: str


class ContractOut(BaseModel):
    ref: str
    vendor: str
    department: str
    effective: date
    expiry: date
    terms: dict
    clauses: dict[str, ClauseOut]


class FindContractResponse(BaseModel):
    found: bool
    contract: ContractOut | None = None
    message: str | None = None


class FindingOut(BaseModel):
    type: str
    explanation: str
    expected: str | None = None
    actual: str | None = None
    citation: str | None = None


class CompareResponse(BaseModel):
    invoice_id: int
    invoice_number: str | None
    status: str
    awaiting: str | None
    findings: list[FindingOut]
    checked_clauses: list[str]
    checked_clause_evidence: list[ClauseOut]

@router.post("/find-contract", response_model=FindContractResponse)
def find_contract_tool(
    request: FindContractRequest,
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
) -> FindContractResponse:
    """Find the contract for a vendor, among the contracts the caller is allowed to see."""
    try:
        contract = find_contract(conn, user, request.vendor, request.on_date)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    log.info("tool_find_contract", user=user.name, vendor=request.vendor, found=bool(contract))
    if contract is None:
        return FindContractResponse(found=False, message=NOT_FOUND_MESSAGE)
    return FindContractResponse(
        found=True,
        contract=ContractOut(
            ref=contract.ref,
            vendor=contract.vendor,
            department=contract.department,
            effective=contract.effective,
            expiry=contract.expiry,
            terms=contract.terms,
            clauses={
                kind: ClauseOut(citation=c.citation, text=c.text)
                for kind, c in contract.clauses.items()
            },
        ),
    )


@router.post("/compare-invoice/{invoice_id}", response_model=CompareResponse)
def compare_invoice_tool(
    invoice_id: int,
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
) -> CompareResponse:
    """Check a stored invoice against its contract. Never approves or rejects anything.

    It replaces the invoice's findings and resets any undecided approval steps, so running it
    twice gives the same result. Once someone has decided, it is refused (409).
    """
    try:
        result = process_invoice(conn, user, invoice_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (StateError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    stage = pending_stage(conn, invoice_id)
    log.info(
        "tool_compare_invoice",
        user=user.name,
        invoice_id=invoice_id,
        status=result.status,
        findings=[f.type for f in result.findings],
    )
    return CompareResponse(
        invoice_id=result.invoice_id,
        status=result.status,
        invoice_number=result.invoice_number,
        checked_clauses=[clause.citation for clause in result.checked_clauses],
        checked_clause_evidence=[
            ClauseOut(citation=clause.citation, text=clause.text)
            for clause in result.checked_clauses
            ],
            awaiting=stage["required_role"] if stage else None,
        findings=[
            FindingOut(
                type=f.type,
                explanation=f.explanation,
                expected=f.expected,
                actual=f.actual,
                citation=f.citation,
             )
            for f in result.findings
        ],
    )
