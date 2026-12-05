# Scaling notes

How to size this agent for thousands to millions of invoices, and how to measure it.

## Measure first

```bash
python3 -m safe_payments.demo --all --auto-approve --stats \
    --price-in 3 --price-out 15 --per-day 1000000 --stats-json stats.json
```

Use your model's real prices (USD per million tokens); the numbers above are placeholders.
Use `--auto-approve` (otherwise your time at the approval prompt is counted as latency)
and run without `--show` (`--pace` sleeps inside the run). The report warns in both cases. The report covers only the sample you ran (50 invoices with `--all`), so
projections are extrapolations: they assume the sample's average latency and token use,
steady load, and no retries or rate-limit waits.

Reading the report:
- **latency p50/p95/max:** per invoice, wall clock including the LLM tool loop.
- **LLM calls and tokens per invoice:** from the model's usage metadata; calls with no
  usage are listed as unknown and make token and cost figures lower bounds.
- **escalation / block / extraction-problem / error rates:** share of invoices that
  needed a human, were refused, failed the text cross-check, or failed to run.
- **concurrency needed:** arrival rate times average latency, i.e. how many invoices
  must be in flight at once to keep up. The real ceiling is the model's rate limit.

## What breaks first (correctness, not speed)

The state lives in one process: paid history, token store, ledger, audit file. Two workers
could pay the same invoice. For many instances:
- Put state in Postgres. A unique constraint on (vendor, invoice number) makes duplicate
  detection atomic; tokens become single-use with an atomic `UPDATE ... WHERE used = false`;
  real payment rails get idempotency keys.
- Partition the queue by vendor so the duplicate and similar-amount rules see a consistent
  history.
- Use one audit hash chain per partition and anchor signed checkpoints to write-once
  storage (this also closes the truncation gap).
- Workers are stateless and each handles one invoice end to end; coordinate through the
  database, not through agents talking to each other. Key processing by the document hash
  (already logged) so retries are safe; send poison messages to a dead-letter queue.

## Cost levers

The agent loop adds no safety (code decides everything after extraction), so at scale:
1. **Tier 0, no LLM:** parse structured invoices (UBL/EDI, text-layer PDFs, known vendor
   templates) deterministically.
2. **Tier 1, one small-model extraction call** with prompt caching and no tool loop. The
   cross-check against the invoice text catches the model's mistakes, so it fails closed.
3. **Tier 2, escalate to a larger model** only when the cross-check fails.
4. **Tier 3, a human.** Once LLM cost drops, review of escalations dominates, so watch the
   escalation rate.

## Memory

Per-invoice state is tiny. What grows is whole-history structures: the policy scans the
paid list linearly (O(n) per invoice, O(n^2) per run) so it needs a per-vendor index, ADK
sessions are never deleted today (a leak at scale; single-call extraction does not need
them), and audit `verify()` re-reads the whole file (verify per segment).

## Suggested order

1. Thousands a day: swap the in-memory stores for Postgres, add an async worker pool with a
   concurrency limit.
2. Hundreds of thousands a day: add the queue and vendor partitioning, deterministic-first
   extraction, prompt caching, batch calls.
3. Millions a day: multi-region, per-partition audit chains with anchoring, model routing,
   per-invoice cost monitoring.
