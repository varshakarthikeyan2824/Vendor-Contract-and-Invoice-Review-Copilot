import structlog
from fastapi import FastAPI, HTTPException

from app.api.routes import router
from app.api.tools import router as tools_router
from app.db import get_conn
from app.logging_conf import setup_logging

setup_logging()
log = structlog.get_logger()

app = FastAPI(
    title="Invoice Review Copilot",
    version="0.2.0",
    description="Extracts invoices, checks them against contracts, and holds flagged ones "
    "for a named human to approve or reject.",
)
app.include_router(router)
app.include_router(tools_router)


@app.get("/health", tags=["system"])
def health() -> dict:
    """Liveness + database check."""
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        log.error("health_db_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ok"}
