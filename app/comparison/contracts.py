"""Find the contract that governs an invoice, only among contracts the user may see."""

from datetime import date

from psycopg import Connection

from app.auth import User, visible_department
from app.comparison.engine import ClauseRef, ContractRecord
from app.ingestion.chunker import ParsedContract


def _load_clauses(conn: Connection, contract_id: int) -> dict[str, ClauseRef]:
    rows = conn.execute(
        """SELECT id, contract_ref, clause_ref, clause_title, clause_type, content
           FROM contract_chunks WHERE contract_id = %s ORDER BY id""",
        (contract_id,),
    ).fetchall()
    return {
        r["clause_type"]: ClauseRef(
            r["id"], f"{r['contract_ref']}, {r['clause_ref']} {r['clause_title']}", r["content"]
        )
        for r in rows
    }


def find_contract(
    conn: Connection, user: User, vendor: str | None, on_date: date | None
) -> ContractRecord | None:
    """Find a visible vendor contract using exact or unambiguous partial matching."""
    if not vendor or not vendor.strip():
        return None

    def normalize(value: str) -> str:
        return "".join(char.lower() for char in value if char.isalnum())

    search_name = normalize(vendor)
    if not search_name:
        return None

    sql = (
        "SELECT id, contract_ref, vendor, department, effective_date, expiry_date, terms "
        "FROM contracts"
    )
    params = []
    department = visible_department(user)

    if department is not None:
        sql += " WHERE department = %s"
        params.append(department)

    rows = conn.execute(sql, params).fetchall()

    # Prefer an exact vendor-name match.
    exact_rows = [r for r in rows if normalize(r["vendor"]) == search_name]

    if exact_rows:
        rows = exact_rows
    else:
        # Accept a shortened name only when it identifies one vendor.
        matches = [r for r in rows if search_name in normalize(r["vendor"])]
        matched_vendors = {normalize(r["vendor"]) for r in matches}

        if len(matched_vendors) != 1:
            return None

        rows = matches

    covering = [r for r in rows if on_date and r["effective_date"] <= on_date <= r["expiry_date"]]
    row = covering[0] if covering else max(rows, key=lambda r: r["expiry_date"])

    return ContractRecord(
        contract_id=row["id"],
        ref=row["contract_ref"],
        vendor=row["vendor"],
        department=row["department"],
        effective=row["effective_date"],
        expiry=row["expiry_date"],
        terms=row["terms"],
        clauses=_load_clauses(conn, row["id"]),
    )


def from_parsed(parsed: ParsedContract) -> ContractRecord:
    """Build a record straight from a parsed PDF (used by tests, no database needed)."""
    return ContractRecord(
        contract_id=None,
        ref=parsed.ref,
        vendor=parsed.vendor,
        department=parsed.department,
        effective=date.fromisoformat(parsed.effective),
        expiry=date.fromisoformat(parsed.expiry),
        terms=parsed.terms,
        clauses={
            c.clause_type: ClauseRef(
                None, f"{parsed.ref}, {c.clause_ref} {c.clause_title}", c.content
            )
            for c in parsed.chunks
        },
    )
