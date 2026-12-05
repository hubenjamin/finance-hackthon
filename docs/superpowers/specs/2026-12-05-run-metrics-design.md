# Run Metrics (`--stats`) — Design (short)

Date: 2026-12-05. Follows the scalability discussion: we cannot size a production design (workers, rate limits, cost) without measured numbers.

## Intent and why
Measure what one invoice really costs: wall-clock latency, LLM calls, tokens in and out, tool calls, and how often invoices escalate, block, fail extraction or error. Then extrapolate to a target volume (workers needed, tokens and cost per day). Today every number in the scaling discussion is an estimate.

## Goals
- `python3 -m safe_payments.demo --stats [--all]` prints a metrics report after the run: counts and rates (escalation, block, extraction-problem, error), latency (avg, p50, p95, max), token totals and averages, LLM calls and tool calls per invoice.
- Optional prices (`--price-in`, `--price-out`, USD per million tokens) give cost per invoice and per million invoices. Prices are never hardcoded.
- Optional `--per-day N` extrapolates: invoices per second, concurrency needed (`rate x average latency`), tokens per day, cost per day (if prices given). Assumptions are printed with the numbers.
- Optional `--stats-json PATH` writes the summary and per-invoice metrics for later aggregation. It never contains invoice text, bank accounts or keys.
- Works offline in tests: a pure `safe_payments/metrics.py` with a scripted runner standing in for the ADK agent.

## Non-goals
- A load-test harness that hammers the LLM API, distributed tracing, dashboards, any change to policy, tools, tokens, session, rails or audit.
- Exact billing (provider invoices are authoritative; this is a sizing aid).

## Anti-goals
- Measurement changing a decision or a row (existing row and ledger assertions must stay as they are).
- Inflated latency: `--pace` sleeps inside the run, so a run with `--pace > 0` must warn that latency includes pacing.
- Crashing when a provider returns no usage data (count it as unknown, never as zero cost silently).
- Logging invoice contents or secrets into the stats output.

## Approaches considered
1. **Collect from ADK events and wall-clock the run (chosen).** `run_one` sums `usage_metadata` and function calls over the ADK events of one invoice; the loop times each invoice. No changes to the trust-boundary code. Trade-off: counts only what the provider reports.
2. Wrap the model client to count tokens. More exact, but couples to LiteLlm internals.
3. Parse provider logs or billing exports after the fact. Not available offline, not per invoice.

## Design (decided)
- New pure module `safe_payments/metrics.py`: `Usage`, `InvoiceMetrics`, `usage_from_events`, `summarize`, `project`, `format_report`, `to_json`. Money in `Decimal`. Percentiles use nearest-rank; empty input yields a zeroed summary, not an error.
- `demo.py`: `run_one` returns a `Usage`; `_process_invoices` takes an optional `metrics` list and appends one `InvoiceMetrics` per invoice (wall time via `time.perf_counter`, extraction-problem count from the `extracted` audit events recorded during that invoice). Rows are unchanged. New flags `--stats`, `--price-in`, `--price-out`, `--per-day`, `--stats-json`; any of them enables the report. With `--pace > 0` the report warns that latency includes pacing.
- Calls with no usage metadata are counted separately (`calls_without_usage`) and shown in the report.

## Left to the builder
Report layout and wording, JSON field names beyond those listed, rounding.
