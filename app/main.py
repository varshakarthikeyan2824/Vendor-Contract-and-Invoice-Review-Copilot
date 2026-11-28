import structlog
from fastapi import FastAPI, HTTPException

from app.db import get_conn
from app.logging_conf import setup_logging

setup_logging()
log = structlog.get_logger()

app = FastAPI(title="Invoice Review Copilot", version="0.1.0")


@app.get("/health")
def health() -> dict:
    """Liveness + database check."""
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        log.error("health_db_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ok"}
