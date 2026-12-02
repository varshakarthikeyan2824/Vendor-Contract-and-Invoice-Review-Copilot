"""Human approval: every flagged invoice waits for a named person's decision.

Rules:
  * A flagged invoice needs a reviewer from its department. At or above the value threshold
    it ALSO needs the controller, after the reviewer (two steps, two different people).
  * A rejection at any step ends the process.
  * An invoice the system could not read reliably can be rejected, but never approved.
  * Every decision records who, what and why, and is written to the audit log.
The system itself never approves or rejects anything.
"""

from dataclasses import dataclass

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.auth import User, visible_department
from app.config import settings

MIN_COMMENT_LENGTH = 3


class StateError(Exception):
    """The invoice is not in a state where this action makes sense (maps to HTTP 409)."""


@dataclass
class DecisionResult:
    invoice_id: int
    decision: str
    stage_role: str
    status: str  # invoice status after this decision
    awaiting: str | None  # role still needed, if any


def required_roles(total: float | None, status: str) -> list[str]:
    roles = ["reviewer"]
    if status == "flagged" and total is not None and total >= settings.controller_threshold:
        roles.append("controller")
    return roles


def open_approvals(conn: Connection, invoice_id: int, total: float | None, status: str) -> None:
    """Create the pending approval steps for a flagged (or unreadable) invoice."""
    decided = conn.execute(
        "SELECT 1 FROM approvals WHERE invoice_id = %s AND decision IS NOT NULL", (invoice_id,)
    ).fetchone()
    if decided:
        raise StateError(f"Invoice {invoice_id} already has decisions; it cannot be reopened")
    conn.execute("DELETE FROM approvals WHERE invoice_id = %s", (invoice_id,))
    for role in required_roles(total, status):
        conn.execute(
            "INSERT INTO approvals (invoice_id, required_role) VALUES (%s, %s)",
            (invoice_id, role),
        )


def clear_approvals(conn: Connection, invoice_id: int) -> None:
    conn.execute("DELETE FROM approvals WHERE invoice_id = %s AND decision IS NULL", (invoice_id,))


def pending_stage(conn: Connection, invoice_id: int) -> dict | None:
    return conn.execute(
        """SELECT id, required_role FROM approvals
           WHERE invoice_id = %s AND decision IS NULL ORDER BY id LIMIT 1""",
        (invoice_id,),
    ).fetchone()


def decide(
    conn: Connection, user: User, invoice_id: int, decision: str, comment: str
) -> DecisionResult:
    """Record an approve ('approved') or reject ('rejected') decision by a named person."""
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be 'approved' or 'rejected'")
    comment = (comment or "").strip()
    if len(comment) < MIN_COMMENT_LENGTH:
        raise ValueError("A comment explaining the decision is required")

    inv = conn.execute(
        "SELECT id, status, department FROM invoices WHERE id = %s FOR UPDATE", (invoice_id,)
    ).fetchone()  # FOR UPDATE: two people deciding at once cannot both succeed
    if inv is None:
        raise LookupError(f"Invoice {invoice_id} not found")

    allowed = visible_department(user)
    if allowed is not None and inv["department"] != allowed:
        raise PermissionError("You may only decide invoices from your own department")
    if inv["status"] not in ("flagged", "needs_human_review"):
        raise StateError(f"Invoice is {inv['status']}; no decision is pending")

    stage = pending_stage(conn, invoice_id)
    if stage is None:
        raise StateError("No approval step is pending for this invoice")
    if stage["required_role"] != user.role:
        raise PermissionError(f"The next step needs a {stage['required_role']}, not a {user.role}")
    if inv["status"] == "needs_human_review" and decision == "approved":
        raise StateError(
            "This invoice could not be read reliably, so it cannot be approved. "
            "Reject it and ask the vendor for a clearer copy."
        )

    conn.execute(
        """UPDATE approvals SET decided_by = %s, decision = %s, comment = %s, decided_at = now()
           WHERE id = %s""",
        (user.id, decision, comment, stage["id"]),
    )
    if decision == "rejected":
        clear_approvals(conn, invoice_id)  # nothing further to approve
        new_status, awaiting, action = "rejected", None, "invoice_rejected"
    else:
        nxt = pending_stage(conn, invoice_id)
        if nxt is None:
            new_status, awaiting, action = "approved", None, "invoice_approved"
        else:
            new_status, awaiting, action = inv["status"], nxt["required_role"], "stage_approved"

    conn.execute("UPDATE invoices SET status = %s WHERE id = %s", (new_status, invoice_id))
    conn.execute(
        "INSERT INTO audit_log (actor, action, invoice_id, detail) VALUES (%s, %s, %s, %s)",
        (
            user.name,
            action,
            invoice_id,
            Jsonb(
                {
                    "stage": stage["required_role"],
                    "decision": decision,
                    "comment": comment,
                    "status_after": new_status,
                }
            ),
        ),
    )
    return DecisionResult(invoice_id, decision, stage["required_role"], new_status, awaiting)
