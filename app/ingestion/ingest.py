"""Load contract PDFs into Postgres: contracts, clause chunks and their embeddings.

Run inside the API container:  python -m app.ingestion.ingest
Safe to run repeatedly: existing contracts are updated and their chunks replaced.
"""

from collections.abc import Callable
from pathlib import Path

import structlog
from psycopg import Connection
from psycopg.types.json import Jsonb

from app.config import settings
from app.db import get_conn, vector_literal
from app.embeddings import EMBEDDING_DIM, build_embedding_text, embed_passages
from app.ingestion.chunker import ParsedContract, parse_contract
from app.logging_conf import setup_logging

log = structlog.get_logger()

Embedder = Callable[[list[str]], list[list[float]]]


def store_contract(conn: Connection, contract: ParsedContract, vectors: list[list[float]]) -> int:
    """Insert or update one contract and replace its chunks. Returns the chunk count."""
    if len(vectors) != len(contract.chunks):
        raise ValueError("Need exactly one vector per chunk")
    for vec in vectors:
        if len(vec) != EMBEDDING_DIM:
            raise ValueError(f"Expected {EMBEDDING_DIM} dimensions, got {len(vec)}")

    row = conn.execute(
        """
        INSERT INTO contracts
            (contract_ref, vendor, department, effective_date, expiry_date, source_file, terms)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (contract_ref) DO UPDATE SET
            vendor = EXCLUDED.vendor,
            department = EXCLUDED.department,
            effective_date = EXCLUDED.effective_date,
            expiry_date = EXCLUDED.expiry_date,
            source_file = EXCLUDED.source_file,
            terms = EXCLUDED.terms
        RETURNING id
        """,
        (
            contract.ref,
            contract.vendor,
            contract.department,
            contract.effective,
            contract.expiry,
            contract.source_file,
            Jsonb(contract.terms),
        ),
    ).fetchone()
    contract_id = row["id"]

    conn.execute("DELETE FROM contract_chunks WHERE contract_id = %s", (contract_id,))
    for chunk, vec in zip(contract.chunks, vectors, strict=True):
        conn.execute(
            """
            INSERT INTO contract_chunks
                (contract_id, contract_ref, vendor, department, clause_ref, clause_title,
                 clause_type, content, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
            """,
            (
                contract_id,
                contract.ref,
                contract.vendor,
                contract.department,
                chunk.clause_ref,
                chunk.clause_title,
                chunk.clause_type,
                chunk.content,
                vector_literal(vec),
            ),
        )

    conn.execute(
        "INSERT INTO audit_log (actor, action, detail) VALUES (%s, %s, %s)",
        ("system", "contract_ingested", Jsonb({"contract": contract.ref, "chunks": len(vectors)})),
    )
    return len(vectors)


def ingest_all(
    conn: Connection, directory: Path, embed: Embedder = embed_passages
) -> list[tuple[str, int]]:
    """Ingest every PDF in a folder. All-or-nothing: one bad file rolls everything back."""
    pdfs = sorted(directory.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"No PDF contracts found in {directory.resolve()}")

    results = []
    for pdf in pdfs:
        contract = parse_contract(pdf)
        texts = [build_embedding_text(contract, ch) for ch in contract.chunks]
        count = store_contract(conn, contract, embed(texts))
        log.info(
            "contract_ingested",
            contract=contract.ref,
            department=contract.department,
            chunks=count,
        )
        results.append((contract.ref, count))
    return results


def main() -> None:
    setup_logging()
    with get_conn() as conn:  # commits when the block ends without an error
        results = ingest_all(conn, Path(settings.contracts_dir))
    print(f"Ingested {len(results)} contracts, {sum(n for _, n in results)} chunks.")


if __name__ == "__main__":
    main()
