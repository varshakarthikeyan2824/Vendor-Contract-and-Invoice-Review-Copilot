"""The assistant endpoint: ask a question in plain English."""

import time
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException
from openai import APIError
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, StringConstraints

from app.agent.agent import run_agent
from app.agent.llm import AgentLLM
from app.api.deps import current_user, get_agent_llm, get_db
from app.auth import User

log = structlog.get_logger()
router = APIRouter(prefix="/agent", tags=["assistant"])


class AskRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class StepOut(BaseModel):
    tool: str
    arguments: dict
    ok: bool
    summary: str


class AskResponse(BaseModel):
    answer: str
    refused: bool
    refusal_category: str | None
    stopped_reason: str | None
    steps: list[StepOut]
    sources: list[str]


@router.post("/ask", response_model=AskResponse)
def ask(
    body: AskRequest,
    user: User = Depends(current_user),
    conn: Connection = Depends(get_db),
    llm: AgentLLM = Depends(get_agent_llm),
) -> AskResponse:
    """Ask about contracts and invoices. The assistant uses tools as YOU: it sees only what you
    may see, it cannot approve or reject anything, and it declines anything out of scope."""
    started = time.monotonic()
    try:
        result = run_agent(conn, user, body.message, llm)
    except APIError as exc:
        log.error(
            "assistant_model_failed",
            error_type=type(exc).__name__,
            http_status=getattr(exc, "status_code", None),
            error=str(exc)[:300],
        )
        raise HTTPException(status_code=502, detail="The assistant is unavailable") from exc

    tools_used = [s.tool for s in result.steps]
    conn.execute(
        "INSERT INTO audit_log (actor, action, detail) VALUES (%s, %s, %s)",
        (
            user.name,
            "agent_question",
            Jsonb(
                {
                    "question": body.message[:300],
                    "tools": tools_used,
                    "refused": result.refused,
                    "stopped_reason": result.stopped_reason,
                }
            ),
        ),
    )
    log.info(
        "assistant_answered",
        user=user.name,
        tools=tools_used,
        refused=result.refused,
        stopped_reason=result.stopped_reason,
        seconds=round(time.monotonic() - started, 2),
    )
    return AskResponse(
        answer=result.answer,
        refused=result.refused,
        refusal_category=result.refusal_category,
        stopped_reason=result.stopped_reason,
        steps=[StepOut(**s.__dict__) for s in result.steps],
        sources=result.sources,
    )
