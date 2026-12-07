"""The assistant's tools.

Each tool reuses the same functions as the HTTP API and runs AS THE CALLER, so department
rules apply and the model can never see more than the signed-in user could. Arguments are
validated, every failure comes back as an error message the model can read, and one failing
tool never takes the request down.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import structlog
from fastapi import HTTPException
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.routes import list_invoices
from app.api.tools import FindContractRequest, compare_invoice_tool, find_contract_tool
from app.auth import User
from app.config import settings
from app.embeddings import embed_query
from app.retrieval import search_clauses

log = structlog.get_logger()

TOOL_STATEMENT_TIMEOUT = "5s"  # no single tool may hold the database longer than this
MAX_PAYLOAD_CHARS = 6000  # what the model is allowed to read back from one tool call


class ToolError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unexpected arguments are an error, not ignored


class FindContractArgs(_Args):
    vendor: str = Field(min_length=2, max_length=200, description="Vendor name as on the invoice")
    on_date: str = Field(
        default="",
        description="Optional invoice date as YYYY-MM-DD; prefers the contract valid then",
    )


class SearchClausesArgs(_Args):
    question: str = Field(
        min_length=3,
        max_length=300,
        description="What to look up in the contracts, in plain English. Include the vendor name.",
    )
    clause_type: Literal["any", "rates", "payment_terms", "validity", "volume_cap", "other"] = "any"


class FindInvoicesArgs(_Args):
    invoice_number: str = Field(
        default="", max_length=100, description="The number printed on the invoice, e.g. NIM/754"
    )
    status: Literal[
        "any", "extracted", "needs_human_review", "clean", "flagged", "approved", "rejected"
    ] = "any"


class CompareInvoiceArgs(_Args):
    invoice_id: int = Field(ge=1, description="Internal invoice id, taken from find_invoices")


class RefuseArgs(_Args):
    category: Literal["out_of_scope", "needs_human_decision"]


@dataclass
class ToolOutcome:
    ok: bool
    payload: dict
    citations: list[str] = field(default_factory=list)


def _as_caller(fn: Callable[[], Any]) -> Any:
    """Run an API function; turn its HTTP errors into tool errors."""
    try:
        return fn()
    except HTTPException as exc:
        raise ToolError(str(exc.detail), exc.status_code) from exc


# ---- the tools ----------------------------------------------------------------------------


def _find_contract(conn: Connection, user: User, a: FindContractArgs) -> dict:
    try:
        on = date.fromisoformat(a.on_date) if a.on_date else None
    except ValueError as exc:
        raise ToolError("on_date must look like 2026-06-01") from exc
    request = FindContractRequest(vendor=a.vendor, on_date=on)
    return _as_caller(lambda: find_contract_tool(request, user, conn)).model_dump(mode="json")


def _search_clauses(conn: Connection, user: User, a: SearchClausesArgs) -> dict:
    kind = None if a.clause_type == "any" else a.clause_type
    hits = search_clauses(conn, user, embed_query(a.question), clause_type=kind, top_k=3)
    relevant = [h for h in hits if h.score >= settings.min_relevance]
    if not relevant:  # honest "not found" instead of the nearest-but-irrelevant clause
        return {"found": False, "message": "No relevant contract text was found for that question"}
    return {
        "found": True,
        "results": [
            {"citation": h.citation, "text": h.content, "relevance": round(h.score, 3)}
            for h in relevant
        ],
    }


def _find_invoices(conn: Connection, user: User, a: FindInvoicesArgs) -> dict:
    rows = list_invoices(
        status=None if a.status == "any" else a.status,
        invoice_number=a.invoice_number or None,
        limit=5,
        user=user,
        conn=conn,
    )
    keep = ("id", "invoice_number", "vendor", "department", "total", "status", "awaiting")
    return {"count": len(rows), "invoices": [{k: r[k] for k in keep} for r in rows]}


def _compare_invoice(conn: Connection, user: User, a: CompareInvoiceArgs) -> dict:
    result = _as_caller(lambda: compare_invoice_tool(a.invoice_id, user, conn))
    return result.model_dump(mode="json")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[Connection, User, Any], dict] | None  # None: handled by the agent itself


TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec(
            "find_contract",
            "Find the contract for a vendor and get its rates, volume cap, validity dates, "
            "payment terms and clause text. Use for 'which contract covers X' or when you "
            "need a vendor's agreed terms.",
            FindContractArgs,
            _find_contract,
        ),
        ToolSpec(
            "search_contract_clauses",
            "Search the text of contracts for a topic (for example 'late delivery penalty' or "
            "'termination notice'). Returns the most relevant clauses with citations, or "
            "found=false if nothing relevant exists. Use when no specific vendor lookup fits.",
            SearchClausesArgs,
            _search_clauses,
        ),
        ToolSpec(
            "find_invoices",
            "Look up invoices by the number printed on them and/or by status. Returns the "
            "internal id needed by compare_invoice. Use first whenever the user names an "
            "invoice number.",
            FindInvoicesArgs,
            _find_invoices,
        ),
        ToolSpec(
            "compare_invoice",
           "Check one stored invoice against its contract (rate, volume cap, validity, "
            "arithmetic, unknown vendor). Returns findings and the exact text of every "
            "contract clause checked,with citations.For clean invoices,use checked_clause_evidence "
            "to explain which contract terms were verified. Never invent values or infer "
            "invoice quantities from totals. It never approves or rejects anything.",
            CompareInvoiceArgs,
            _compare_invoice,
        ),
        ToolSpec(
            "refuse",
            "Decline a request. Use category 'out_of_scope' for anything not about vendor "
            "contracts or invoices, and 'needs_human_decision' when asked to approve, reject, "
            "pay or change an invoice.",
            RefuseArgs,
            None,
        ),
    ]
}


def tool_schemas() -> list[dict]:
    """The tools as the model sees them: name, description and a typed JSON schema."""
    out = []
    for spec in TOOLS.values():
        schema = spec.args.model_json_schema()
        schema.pop("title", None)
        out.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": schema,
                },
            }
        )
    return out


def citations_in(name: str, data: dict) -> list[str]:
    citations: list[str] = []

    if name == "find_contract" and data.get("found"):
        citations.extend(
            clause["citation"]
            for clause in data["contract"]["clauses"].values()
        )

    elif name == "search_contract_clauses":
        citations.extend(
            result["citation"]
            for result in data.get("results", [])
        )

    elif name == "find_invoices":
        citations.extend(
            f"Invoice {invoice['invoice_number']}"
            for invoice in data.get("invoices", [])
            if invoice.get("invoice_number")
        )

    elif name == "compare_invoice":
        if data.get("invoice_number"):
            citations.append(f"Invoice {data['invoice_number']}")

        citations.extend(data.get("checked_clauses", []))

        citations.extend(
            finding["citation"]
            for finding in data.get("findings", [])
            if finding.get("citation")
        )

    return list(dict.fromkeys(citations))

def _error(message: str, status: int | None = None) -> ToolOutcome:
    payload: dict = {"error": message}
    if status:
        payload["status"] = status
    return ToolOutcome(False, payload)


def execute_tool(conn: Connection, user: User, name: str, raw_arguments: str) -> ToolOutcome:
    """Run one tool call safely. Never raises: every problem becomes an error for the model."""
    spec = TOOLS.get(name)
    if spec is None or spec.run is None:
        return _error(f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}")
    try:
        args = spec.args.model_validate_json(raw_arguments or "{}")
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()
        )
        return _error(f"Invalid arguments: {problems}")
    try:
        with conn.transaction():  # a savepoint: a failing tool cannot poison the request
            conn.execute(f"SET LOCAL statement_timeout = '{TOOL_STATEMENT_TIMEOUT}'")
            data = spec.run(conn, user, args)
    except ToolError as exc:
        return _error(exc.message, exc.status)
    except Exception:  # noqa: BLE001  database timeouts, bugs: report, do not crash
        log.exception("tool_crashed", tool=name, user=user.name)
        return _error("The tool failed unexpectedly. Tell the user to try again or ask a person.")
    return ToolOutcome(True, data, citations_in(name, data))


def to_model_text(outcome: ToolOutcome) -> str:
    text = json.dumps(outcome.payload, default=str, ensure_ascii=False)
    if len(text) > MAX_PAYLOAD_CHARS:
        text = text[:MAX_PAYLOAD_CHARS] + "... [truncated]"
    return text
