"""Permission-aware search over contract clauses.

The department filter is built from the USER, inside the same SQL query as the vector
search. Callers cannot pass a department, so they cannot forget or override it.
"""

from dataclasses import dataclass

from psycopg import Connection

from app.auth import User, visible_department
from app.db import vector_literal
from app.embeddings import embed_query

MAX_TOP_K = 50


@dataclass
class ClauseHit:
    id: int
    contract_ref: str
    vendor: str
    department: str
    clause_ref: str
    clause_title: str
    clause_type: str
    content: str
    score: float  # cosine similarity: 1.0 = identical meaning

    @property
    def citation(self) -> str:
        return f"{self.contract_ref}, {self.clause_ref} {self.clause_title}"


def search_clauses(
    conn: Connection,
    user: User,
    query_vec: list[float],
    *,
    vendor: str | None = None,
    clause_type: str | None = None,
    top_k: int = 5,
) -> list[ClauseHit]:
    """Return the clauses closest in meaning to query_vec that this user may see."""
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}")

    conditions: list[str] = []
    params: list = []

    department = visible_department(user)  # raises if the user must not search at all
    if department is not None:
        conditions.append("department = %s")
        params.append(department)
    if vendor is not None:
        conditions.append("vendor = %s")
        params.append(vendor)
    if clause_type is not None:
        conditions.append("clause_type = %s")
        params.append(clause_type)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    vec = vector_literal(query_vec)
    rows = conn.execute(
        f"""
        SELECT id, contract_ref, vendor, department, clause_ref, clause_title,
               clause_type, content, 1 - (embedding <=> %s::vector) AS score
        FROM contract_chunks
        {where}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        [vec, *params, vec, top_k],
    ).fetchall()
    return [ClauseHit(**row) for row in rows]


def search_text(conn: Connection, user: User, question: str, **kwargs) -> list[ClauseHit]:
    """Convenience: embed a plain-English question, then search."""
    return search_clauses(conn, user, embed_query(question), **kwargs)
