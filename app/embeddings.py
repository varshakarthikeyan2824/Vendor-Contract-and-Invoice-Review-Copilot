"""Turn text into 384-number vectors with a small local model (no API key needed)."""

from functools import lru_cache

from fastembed import TextEmbedding

from app.config import settings
from app.ingestion.chunker import Chunk, ParsedContract

EMBEDDING_DIM = 384  # must match vector(384) in db/init.sql


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    """Load the model once per process (loading takes seconds, embedding takes milliseconds)."""
    return TextEmbedding(
        model_name=settings.embedding_model, cache_dir=settings.embedding_cache_dir
    )


def build_embedding_text(contract: ParsedContract, chunk: Chunk) -> str:
    """Prefix each clause with its context so it stays findable on its own.

    Without this, "Clause 5 Volume Cap" from every vendor looks almost identical.
    """
    return (
        f"{contract.vendor} | {contract.ref} | {contract.department} | "
        f"{chunk.clause_ref} {chunk.clause_title}\n{chunk.content}"
    )


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Embed documents (clauses) for storage."""
    return [vec.tolist() for vec in _model().embed(texts)]


def embed_query(text: str) -> list[float]:
    """Embed a search question. BGE models use a special query mode for better retrieval."""
    return next(iter(_model().query_embed(text))).tolist()
