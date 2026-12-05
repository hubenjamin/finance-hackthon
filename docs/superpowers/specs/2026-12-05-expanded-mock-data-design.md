# Expanded Mock Data — Design (short)

Date: 2026-12-05. Builds on `2026-12-04-safe-payments-agent-design.md`.

## Intent and why
Show scale and policy coverage at the hackathon: grow the mock data from 5 invoices / 2 vendors / 1 PO to 50 invoices / 10 vendors / ~12 POs, while keeping the short 5-invoice live demo as the default story.

## Goals
- 50 invoices, 10 vendors (the 2 existing plus 8 new, each with a distinct valid-looking IBAN), about 12 purchase orders.
- Every policy path exercised: clean (about 25, paid), over-limit ESCALATE (about 8, some approved, some rejected), duplicates (about 4), changed bank details (about 3), unknown vendor (about 3), PO mismatch (about 2), similar-amount ESCALATE (a few), EUR/non-USD and PO-reference-format cases that fail closed (a few).
- `01`-`05` unchanged (files, vendors, PO-7001) so the existing story and tests keep working.
- Offline test that asserts every invoice's verdict, final status, the exact ledger balance, and the audit chain.
- `python3 -m safe_payments.demo` still runs the first 5 invoices by default; a new `--all` flag runs all 50.

## Non-goals
- Real vendor data, new policy rules, new currencies, UI, running all 50 through the live LLM in tests.

## Anti-goals
- Hand-edited data that drifts from its expected outcomes; expected outcomes that are not asserted by a test.
- Any change to policy/extraction logic to make the new data pass (the data must fit the rules, not the reverse).

## Approaches considered
1. **Seeded generator script + expected-outcomes manifest (chosen).** `scripts/generate_mock_data.py` writes `data/vendors.json`, `data/purchase_orders.json`, `data/invoices/06..50_*.txt` and `data/expected_outcomes.json`; output is committed. Reproducible, easy to extend, and the manifest is the single source of truth for tests. Trade-off: one more script to maintain.
2. Hand-written files. Simple, but 45 files plus a manifest drift easily and are tedious to review.
3. Random data at test time. Not reproducible for a demo; rejected.

## Design (decided)
- **Manifest** `data/expected_outcomes.json`: for each invoice file, the fields an honest LLM extracts (`vendor_name, invoice_number, amount, currency, bank_account, po_number`), `verdict` (APPROVE/ESCALATE/BLOCK), `approve` (what the scripted approver answers for ESCALATE invoices), and `status` (PAID / BLOCKED / REJECTED).
- **Ordering:** files sort by name; duplicates and similar-amount invoices come after the invoice they depend on. The first five stay the demo story; the first five entries of the manifest describe `01`-`05`.
- **Totals:** the ledger opening balance stays at 100,000.00 (changed from my first proposal of 250,000: many existing tests assert 100,000.00 and nothing else needs the change). Instead the generator sizes amounts so all expected payments, including `01`-`05`, fit, and asserts it.
- **Demo:** `--all` runs every invoice in `data/invoices`; without it, only the first 5 by filename. Row mapping and per-invoice isolation are unchanged.
- **Tests:** the scripted e2e test is parametrised from the manifest and runs all 50 in one Session; the original 5-invoice assertions stay as a focused test. A generator test checks the committed output equals a fresh seeded run (no drift).
- **Docs:** `docs/validation-rules.md` and `README` get a short "Mock data" section and the `--all` flag.

## Left to the builder
Vendor names, IBANs, amounts, PO numbers, exact counts per category (within the ranges above), seed value, generator structure.
