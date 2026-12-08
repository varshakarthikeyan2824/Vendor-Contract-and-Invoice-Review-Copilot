# Vendor Contract and Invoice Review Copilot
**Client proposal | Fieldstone Manufacturing**

### 1. The problem

Fieldstone processes hundreds of vendor invoices every month. Finance reviewers manually compare invoices with contract PDFs before approving payments.

This creates three business challenges:

- **Slow reviews:** Finding and checking contract terms manually takes time.
- **Payment leakage:** Incorrect rates, excess quantities, expired contracts and calculation errors can go unnoticed.
- **Limited traceability:** Approval reasons and supporting evidence are difficult to track across email conversations.

In our test scenario, one invoice contained **₹9,120 in overbilling**. Across the test set, ₹100,106 in overbilling was identified in six invoices.

### 2. Who will use the solution?

| User | Business responsibility |
|---|---|
| Department reviewer | Reviews, approves or rejects invoices within their own department. |
| Finance controller | Reviews all departments and provides additional approval for invoices of ₹5,00,000 or more. |
| Auditor | Checks who made each decision, when it was made and what evidence supported it. |

### 3. Proposed solution

The Invoice Review Copilot helps finance teams identify invoice discrepancies before payment.

1. **Upload:** Submit an invoice as a PDF or image.
2. **Extract:** AI reads the invoice and extracts key information.
3. **Verify:** The system finds the relevant vendor contract and checks rates, volume caps, validity dates and totals.
4. **Highlight:** Any discrepancy is flagged with the supporting contract clause.
5. **Approve:** An authorised person reviews the evidence and approves or rejects the invoice.

**Business principle: AI reads, system rules verify, and people make the final decision.**

### 4. Key risks and controls

| Risk or limitation | Proposed control / next step |
|---|---|
| Unreadable or incomplete invoices | Send them for manual review; do not allow approval. |
| Incorrect AI extraction | Validate extracted fields and use a repair retry; require human review when confidence is low. |
| Unauthorised access to department data | Enforce department-level access in the service and database queries. |
| Monthly volume limits not yet checked | Extend validation to consider cumulative monthly contract limits. |
| Duplicate invoices not detected | Add duplicate-invoice detection before wider rollout. |
| Company login not integrated | Integrate company SSO before production use. |

### 5. Evidence and proposed next steps

**Current test results:** 37/37 invoices routed correctly, 21/21 planted errors caught, 14/14 clean invoices left unchanged, and 18/18 findings cited the correct clause. The automated test suite passed 355 tests.

*These results use synthetic invoices based on one template. They demonstrate the current design and test performance, not proven production accuracy.*

**Proposed four-week pilot**

- **Week 1 – Shadow mode:** Run the solution in one department without affecting actual payment decisions.
- **Week 2 – Compare:** Compare system findings with finance reviewers' decisions.
- **Week 3 – Integrate:** Add company SSO and a read-only ERP connection.
- **Week 4 – Evaluate:** Review agreed success measures and make a go/no-go decision.

### Recommendation

Approve a controlled four-week pilot in one department. Evaluate review efficiency, discrepancy detection, evidence quality and access controls before considering wider deployment.
