# Vendor Contract and Invoice Review Copilot

Field Ready FDE Capstone. Extracts invoice fields, compares against the governing contract,
flags mismatches with the clause that proves it, and leaves approve/reject to a human.

## Quick start
```bash
cp .env.example .env        # fill in GROQ_API_KEY and passwords
docker compose up --build
curl localhost:8000/health  # {"status":"ok"}
```
n8n runs at http://localhost:5678.

## Application UI

Open http://localhost:8000/ui/ after starting the application.

The application provides:

- **Overview:** Invoice review dashboard and summary.
- **Invoices:** Browse invoices and inspect invoice details.
- **Approval Centre:** Review flagged invoices and manage approval decisions.
- **Vendor Contracts:** Browse contracts and inspect contract clauses.
- **AI Copilot:** Ask questions about vendor contracts and invoices with clause citations.
- **Audit Trail:** Review recorded invoice and approval activities.

Use the demo identity selector to switch between department reviewers and the finance controller. Access to invoices, contracts, and audit information is restricted according to the signed-in user's permissions.

## Dev
```bash
pip install -e ".[dev]"
ruff check . && pytest
```

## Status
- [x] Step 1: scaffold, schema, compose
- [x] Step 2: synthetic contracts, invoices, golden set (`python scripts/generate_data.py`)
- [x] Step 3: contract ingestion (chunk + embed + pgvector)
- [x] Step 4: invoice extraction
- [x] Step 5: comparison tool + agent
- [x] Step 6: permissions, approvals, audit
- [x] Step 7: n8n workflow, review screen
- [ ] Step 8: tests, golden eval, deck

## AI-use log
See `docs/ai_use_log.md` (log every AI-assisted step).

## Synthetic data
`python scripts/generate_data.py` (needs `pip install -e ".[data]"`) writes 8 contracts, 37 invoices
and `golden/golden_set.json`. Mix: 14 clean, 6 wrong rate, 4 over cap, 4 expired, 4 arithmetic,
3 unknown vendor, 2 low quality (blurry image, incomplete PDF). 5 invoices exceed the controller
threshold (INR 500,000). All vendors are fictional.

## n8n email notifications

The application sends invoice events to n8n through an authenticated webhook.
n8n routes each event to the appropriate Gmail SMTP notification.

### Workflow

1. **Webhook** receives events at `flagged-invoice`.
2. **Conditional routing** checks the event type.
3. **Send Email** sends the notification to the finance team.

### Supported events

| Event | When it is triggered |
|---|---|
| `invoice_flagged` | Invoice comparison identifies a contract mismatch |
| `invoice_needs_human_review` | Invoice requires manual review |
| `approval_decided` | A reviewer or controller approves or rejects an invoice |

### Configuration

Add these variables to your local `.env` file:

```env
N8N_WEBHOOK_URL=http://n8n:5678/webhook/flagged-invoice
N8N_WEBHOOK_SECRET=your_webhook_secret
```

The webhook secret must match the Header Auth credential configured in n8n.

Configure Gmail SMTP credentials directly in n8n. Never commit secrets or credentials to the repository.

### Test the integration

Run a test notification from the API container:

```bash
docker compose exec api python -c "from app.integrations.n8n import notify_n8n; print(notify_n8n('invoice_flagged', {'invoice_id': 9999, 'invoice_number': 'TEST-001', 'vendor': 'Test Vendor', 'department': 'IT', 'total': 12500, 'status': 'flagged'}))"
```

A successful webhook delivery returns `True`. Verify the n8n execution history and the configured finance-team email inbox.
