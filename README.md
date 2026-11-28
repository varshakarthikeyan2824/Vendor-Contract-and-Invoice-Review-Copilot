# Vendor Contract and Invoice Review Copilot

Field Ready FDE Capstone. Extracts invoice fields, compares against the governing contract,
flags mismatches with the clause that proves it, and leaves approve/reject to a human.

## Quick start
```bash
cp .env.example .env        # fill in ANTHROPIC_API_KEY and passwords
docker compose up --build
curl localhost:8000/health  # {"status":"ok"}
```
n8n runs at http://localhost:5678.

## Dev
```bash
pip install -e ".[dev]"
ruff check . && pytest
```

## Status
- [x] Step 1: scaffold, schema, compose
- [x] Step 2: synthetic contracts, invoices, golden set (`python scripts/generate_data.py`)
- [ ] Step 3: contract ingestion (chunk + embed + pgvector)
- [ ] Step 4: invoice extraction
- [ ] Step 5: comparison tool + agent
- [ ] Step 6: permissions, approvals, audit
- [ ] Step 7: n8n workflow, review screen
- [ ] Step 8: tests, golden eval, deck

## AI-use log
See `docs/ai_use_log.md` (log every AI-assisted step).

## Synthetic data
`python scripts/generate_data.py` (needs `pip install -e ".[data]"`) writes 8 contracts, 37 invoices
and `golden/golden_set.json`. Mix: 14 clean, 6 wrong rate, 4 over cap, 4 expired, 4 arithmetic,
3 unknown vendor, 2 low quality (blurry image, incomplete PDF). 5 invoices exceed the controller
threshold (INR 500,000). All vendors are fictional.
