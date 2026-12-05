"""Shared request dependencies: database connection, caller identity, model client."""

from collections.abc import Iterator

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader
from psycopg import Connection

from app.auth import User, get_user
from app.db import get_conn

x_user_header = APIKeyHeader(
    name="X-User",
    auto_error=False,
    description="Demo identity, e.g. it_reviewer or controller. Use SSO/JWT in production.",
)


def get_db() -> Iterator[Connection]:
    """One transaction per request: committed on success, rolled back on any error."""
    with get_conn() as conn:
        conn.execute("SET LOCAL statement_timeout = '15s'")  # no query may hang a request
        yield conn


def get_chat():
    from app.extraction.llm import GroqChat

    try:
        return GroqChat()
    except RuntimeError as exc:  # no API key configured
        raise HTTPException(status_code=503, detail="Extraction service is not configured") from exc


def current_user(
    x_user: str | None = Security(x_user_header), conn: Connection = Depends(get_db)
) -> User:
    if not x_user:
        raise HTTPException(status_code=401, detail="Missing X-User header")
    try:
        return get_user(conn, x_user)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown user") from exc


def current_user_function(
    x_user: str | None = Security(x_user_header),
    conn: Connection = Depends(get_db, scope="function"),
) -> User:
    if not x_user:
        raise HTTPException(status_code=401, detail="Missing X-User header")
    try:
        return get_user(conn, x_user)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unknown user") from exc


def get_agent_llm():
    from app.agent.llm import GroqAgentLLM

    try:
        return GroqAgentLLM()
    except RuntimeError as exc:  # no API key configured
        raise HTTPException(status_code=503, detail="The assistant is not configured") from exc
