# AI-use log (L2: AI allowed, must be logged)

| Date | Tool | What I asked | What I used / changed |
|---|---|---|---|
| 2026-11-29 | Claude | Project scaffold, DB schema, compose | Used as base; reviewed schema and permission design |
| 2026-11-29 | Claude | Synthetic contracts, invoices, golden set generator | Reviewed clause numbering and planted errors; added consistency tests |
| 2026-11-30 | Claude | Chunker, embeddings, ingest, department-filtered search, permission tests | Reviewed design; ran mutation check on the permission filter |
| 2026-12-01 | Claude | Invoice extraction, quality checks, evaluation harness | Reviewed design; ran live Groq evaluation (37/37 routing) |
| 2026-12-01 | Claude | Deterministic comparison engine, contract lookup, processing, scoring | Reviewed rules; ran mutation checks (cap rule, rate tolerance) |
| 2026-12-02 | Claude | Approval flow, FastAPI endpoints, agent tools, assistant loop, evaluations | I reviewed the design, ran the full test suite, and ran the retrieval and agent evaluations on my machine |