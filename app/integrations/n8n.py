"""Send invoice workflow events to n8n."""

from collections.abc import Mapping
from typing import Any

import httpx
import structlog

from app.config import settings

log = structlog.get_logger()

N8N_TIMEOUT = 5.0


def notify_n8n(event: str, data: Mapping[str, Any]) -> bool:
    """
    Send an event to n8n.

    Returns True when n8n accepts the request.
    Returns False when configuration or delivery is unavailable.

    Notification failures never interrupt invoice processing.
    """
    if not settings.n8n_webhook_url:
        log.info(
            "n8n_notification_skipped",
            event_name=event,
            reason="webhook_url_not_configured",
        )
        return False

    if not settings.n8n_webhook_secret:
        log.warning(
            "n8n_notification_skipped",
            event_name=event,
            reason="webhook_secret_not_configured",
        )
        return False

    headers = {
        "X-Webhook-Secret": settings.n8n_webhook_secret,
    }

    payload = {
        "event": event,
        "data": dict(data),
    }

    try:
        response = httpx.post(
            settings.n8n_webhook_url,
            json=payload,
            headers=headers,
            timeout=N8N_TIMEOUT,
        )
        response.raise_for_status()

    except (httpx.HTTPError, ValueError) as exc:
        log.warning(
            "n8n_notification_failed",
            event_name=event,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        return False

    log.info(
        "n8n_notification_sent",
        event_name=event,
        status_code=response.status_code,
    )
    return True
