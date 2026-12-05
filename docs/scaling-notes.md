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

## Measured results (50-invoice sample, 2026-12-05)

Run with `--all --auto-approve --stats --price-in 2 --price-out 10 --per-day 1000000`
(prices in USD per million tokens):

```
Run metrics (50 invoices)
  outcomes: PAID 35, BLOCKED 15
  rates: escalation 26.0%, block 30.0%, extraction problems 4.0%, errors 0.0%
  latency per invoice: avg 4.98s, p50 4.66s, p95 6.99s, max 7.36s
  per invoice: 4.0 LLM calls, 3.0 tool calls, 6737 input + 401 output tokens
  cost: $0.0175 per invoice, $17,486 per million invoices
Projection at 1,000,000 invoices/day (11.57/s):
  concurrency needed: 58 (arrival rate x average latency)
  tokens per day: 7,138,620,000
  cost per day: $17,486.36
```

What it tells us (derived from the numbers above; the single-call figures are estimates):
- **Input tokens are about 77% of the cost.** The 6,737 input tokens come from 4 LLM
  calls that each resend the instructions, tool schemas and history (about 1,700 tokens
  per call). Output is only 401 tokens.
- **Roughly 4x cheaper with one extraction call.** The agent loop makes 4 calls (3 tool
  turns plus a final summary the code does not need). One structured extraction call
  would send about 1,700 input tokens and little output, around $0.004 per invoice at
  the same prices, and less with a smaller model or prompt caching.
- **The rate limit is the real ceiling.** 7.14 billion tokens a day is about 5 million
  tokens a minute and about 2,800 LLM requests a minute (4 calls x 11.57 invoices a
  second). Check your provider's limits before sizing workers.
- **58 concurrent invoices is a mean.** Provision headroom: p95 latency is about 1.4x
  the average, so plan for roughly 80-100 workers at this volume with the current loop.
- **Extraction was clean.** The 4% extraction-problem rate is the two deliberate EUR
  invoices; the other 48 extracted without a single cross-check problem, and there
  were no errors.
- **Do not extrapolate the rates.** The sample is a synthetic mix built to exercise
  every policy path (26% escalations and 30% blocks are by design). At 26% escalation,
  a million invoices a day would mean 260,000 human reviews; real volumes will differ,
  and human review would then dominate the cost.
- **The invoices are short** (five lines). Real invoices from PDFs or OCR are much longer,
  so expect higher input tokens per invoice. Re-measure with representative invoices.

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
