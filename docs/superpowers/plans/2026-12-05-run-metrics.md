# Run Metrics (`--stats`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure latency, LLM calls, tokens, tool calls and outcome rates per invoice, report them, and extrapolate to a target daily volume.

**Architecture:** A pure `safe_payments/metrics.py` (dataclasses, summary maths, projection, text and JSON output) plus a thin wiring layer in `demo.py` that wall-clocks each invoice and sums ADK event usage. Nothing in the trust boundary changes.

**Tech Stack:** Python 3.14 system `python3`, pytest, existing `safe_payments`.

**Spec:** `docs/superpowers/specs/2026-12-05-run-metrics-design.md`

## Global Constraints

- No changes to `policy.py`, `extraction.py`, `tools.py`, `tokens.py`, `session.py`, `rails.py`, `audit.py`, `show.py`.
- Demo rows, ledger results and every existing test assertion stay unchanged; metrics are collected beside the rows, never inside them.
- Money is `Decimal`; prices are USD per million tokens and are never hardcoded.
- Missing usage metadata never crashes and is never counted as zero cost silently: it is counted in `calls_without_usage` and shown in the report.
- Percentiles use the nearest-rank method; empty input returns a zeroed summary (no division by zero).
- The stats output (text and JSON) contains no invoice text, bank accounts, vendor names or keys: only file names, numbers and outcome labels.
- With `--pace > 0` the report prints a warning that latency includes pacing.
- Tests are offline (no LLM, no network). Run with `python3 -m pytest`. Commit messages end with: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

## Review Focus

1. Pacing inflating latency (`--show --pace 0.4 --stats`): the warning must appear and the numbers must not be presented as clean. (Task 2)
2. Providers returning no usage (`usage_metadata` is `None`, or token fields are `None`): no crash, counted as unknown. (Task 1)
3. Percentile and rate maths on tiny or empty inputs (n = 0, 1, 2), and cost maths using `Decimal` with per-million prices. (Task 1)
4. Metrics changing decisions or rows: the existing demo/e2e tests must pass untouched. (Task 2)
5. Leakage: JSON/text output must not contain invoice text, bank accounts or vendor names. (Task 1 and 2)

---

## File Structure

```
safe_payments/metrics.py     (create) Usage, InvoiceMetrics, usage_from_events, summarize, project, format_report, to_json
safe_payments/demo.py        (modify) run_one returns Usage; _process_invoices metrics list; flags; report printing
tests/test_metrics.py        (create) pure-module and wiring tests
README.md, docs/scaling-notes.md   (modify / create) how to run and read the report
```

---

### Task 1: The pure metrics module

**Files:**
- Create: `safe_payments/metrics.py`
- Test: `tests/test_metrics.py`

**Interfaces:**
- Produces (`safe_payments/metrics.py`):
  - `@dataclass(frozen=True) class Usage: llm_calls: int = 0; input_tokens: int = 0; output_tokens: int = 0; tool_calls: int = 0; calls_without_usage: int = 0`
  - `@dataclass(frozen=True) class InvoiceMetrics: file: str; wall_seconds: float; usage: Usage; verdict: str; status: str; extraction_problems: int = 0; error: str | None = None`
  - `usage_from_events(events: Iterable) -> Usage`: for each event, `usage_metadata = getattr(event, "usage_metadata", None)`; an event with usage metadata counts one LLM call and adds `prompt_token_count` and `candidates_token_count` (each `None` treated as 0 and, if either was `None`, the call is also counted in `calls_without_usage`); an event that has `get_function_calls()` adds `len(result)` to `tool_calls`; objects lacking these attributes are ignored.
  - `summarize(items: Sequence[InvoiceMetrics], price_in: Decimal | None = None, price_out: Decimal | None = None) -> dict` with keys `n`, `statuses` (dict label -> count), `verdicts` (dict), `escalation_rate`, `block_rate`, `error_rate`, `extraction_problem_rate` (each a fraction of `n`, `0.0` when `n == 0`; escalation = verdict `ESCALATE`, block = verdict `BLOCK`, error = status `ERROR`, extraction problem = `extraction_problems > 0`), `latency` (`avg`, `p50`, `p95`, `max` in seconds, nearest-rank percentiles, all `0.0` when empty), `tokens` (`input_total`, `output_total`, `input_avg`, `output_avg`, `llm_calls_avg`, `tool_calls_avg`, `calls_without_usage`), and `cost` (`per_invoice`, `per_million` as `Decimal`, computed as `tokens / 1_000_000 * price`, or `None` unless both prices are given).
  - `project(summary: dict, invoices_per_day: int) -> dict` with keys `invoices_per_day`, `per_second` (`invoices_per_day / 86400`), `concurrency_needed` (`per_second * latency avg`, rounded up to an int, `0` if no latency), `tokens_per_day` (`(input_avg + output_avg) * invoices_per_day`), `cost_per_day` (`Decimal` or `None`).
  - `format_report(summary: dict, projection: dict | None = None, paced: bool = False) -> str`: multi-line plain text; includes a warning line mentioning `pacing` when `paced`, a line mentioning unknown usage when `calls_without_usage > 0`, a note that cost needs `--price-in/--price-out` when `cost` is `None`, and the projection's assumptions.
  - `to_json(summary: dict, projection: dict | None, items: Sequence[InvoiceMetrics]) -> str`: JSON text (Decimals as strings) with `summary`, `projection` and `per_invoice` (list of `file`, `wall_seconds`, `usage` dict, `verdict`, `status`, `extraction_problems`, `error`).

- [ ] **Step 1: Write failing tests** in `tests/test_metrics.py`:
  - `test_usage_from_events_sums_tokens_calls_and_tools`: fake events (simple classes with `usage_metadata` objects having `prompt_token_count`/`candidates_token_count` and a `get_function_calls()` method): two LLM events (100/20 and 150/30 tokens) and one tool-call event with 2 calls give `Usage(llm_calls=2, input_tokens=250, output_tokens=50, tool_calls=2)`.
  - `test_usage_without_metadata_is_counted_as_unknown_not_crashed`: an event with `usage_metadata` whose token fields are `None` counts one call, zero tokens and `calls_without_usage == 1`; a plain `object()` is ignored.
  - `test_summarize_rates_latency_and_tokens`: four items (latencies 1.0, 2.0, 3.0, 10.0; verdicts APPROVE, ESCALATE, BLOCK, BLOCK; statuses PAID, PAID, BLOCKED, ERROR; one with `extraction_problems=1`) give `n == 4`, `escalation_rate == 0.25`, `block_rate == 0.5`, `error_rate == 0.25`, `extraction_problem_rate == 0.25`, latency `avg == 4.0`, `p50 == 2.0`, `p95 == 10.0`, `max == 10.0`, and the token averages equal the hand-computed values for the usages you chose.
  - `test_summarize_empty_and_single_item_do_not_divide_by_zero`: `n == 0` returns zeros and `cost is None`; one item gives `p50 == p95 == max == its latency`.
  - `test_cost_uses_decimal_prices_per_million_tokens`: `Usage(input_tokens=1_000_000, output_tokens=500_000)` for one invoice with `price_in=Decimal("3")`, `price_out=Decimal("15")` gives `per_invoice == Decimal("10.5")` and `per_million == Decimal("10500000")`; without prices `cost is None`.
  - `test_project_capacity_and_cost`: `avg latency 10.0`, `invoices_per_day=864_000` gives `per_second == 10.0`, `concurrency_needed == 100`; tokens per day and cost per day match hand-computed values; `invoices_per_day=0` gives zero concurrency.
  - `test_format_report_warnings_and_assumptions`: `paced=True` text contains `pacing`; a summary with `calls_without_usage=2` mentions unknown usage; no prices mentions `--price-in`; the text contains the projection numbers when given.
  - `test_to_json_round_trips_and_leaks_nothing`: `json.loads(to_json(...))` has the three keys; Decimal values are strings; the serialized text contains none of the invoice-text, vendor-name or bank-account strings used to build the items (items only carry file names and numbers).
- [ ] **Step 2: Run** `python3 -m pytest tests/test_metrics.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `safe_payments/metrics.py` per the signatures above.
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass (250 + new).
- [ ] **Step 5: Commit** `feat: pure run-metrics module (usage, summary, projection, report)`

### Task 2: Wire metrics into the demo; docs

**Files:**
- Modify: `safe_payments/demo.py`, `README.md`
- Create: `docs/scaling-notes.md`
- Test: `tests/test_metrics.py`

**Interfaces:**
- Consumes: Task 1 functions.
- Produces: `run_one` (inside `_run_demo_async`) returns `usage_from_events(events)` after consuming all ADK events for the invoice; `_process_invoices(session, data_dir, run_one, limit=None, on_start=None, metrics: list | None = None)`: when `metrics` is a list, each invoice appends an `InvoiceMetrics` (`wall_seconds` from `time.perf_counter()` around `await run_one(text)`, `usage` from the runner's return value or `Usage()` when it returns `None`, `verdict`/`status` from the row, `extraction_problems` from `extracted` audit events recorded during that invoice that have a non-empty `problems` list, `error` the exception type name or `None`); rows are not modified. `_run_demo_async`, `_run_demo` and `run_demo` accept `metrics: list | None = None` and pass it through. CLI flags `--stats`, `--price-in FLOAT`, `--price-out FLOAT`, `--per-day INT`, `--stats-json PATH`; any of them enables the report, built with `summarize`, `project` (when `--per-day` given) and `format_report(..., paced=pace > 0)`, printed after the results (plain `print`) and written with `to_json` when `--stats-json` is given. Prices are converted with `Decimal(str(value))`.

- [ ] **Step 1: Write failing tests** in `tests/test_metrics.py` (`from test_demo import scripted_runner` for the offline stand-in):
  - `test_process_invoices_collects_metrics_without_changing_rows`: run `_process_invoices` over the first 5 invoices twice, once with `metrics=[]` and once without; rows are equal; the metrics list has 5 entries in file order with the expected verdicts/statuses (`APPROVE/PAID`, `ESCALATE/PAID`, `BLOCK/BLOCKED` x3), non-negative `wall_seconds`, and `usage == Usage()` for the scripted runner.
  - `test_runner_usage_is_recorded`: a stub `run_one` that returns `Usage(llm_calls=3, input_tokens=900, output_tokens=60)` makes every metric carry that usage.
  - `test_extraction_problems_counted_from_audit_events`: a stub runner that extracts with a wrong amount for one invoice produces `extraction_problems >= 1` for that file only.
  - `test_failing_runner_records_error_type_and_continues`: a runner raising `RuntimeError` for one invoice gives that metric `error == "RuntimeError"` and later invoices still have metrics.
  - `test_stats_flags_print_report_and_write_json` (monkeypatch `demo._run_demo` with a recorder that fills the `metrics` list it is handed and returns `([], stub)`): `demo.main(["--stats", "--price-in", "3", "--price-out", "15", "--per-day", "100000", "--stats-json", str(path)])` prints a report containing the cost line and the projection, writes valid JSON, and `--stats` alone prints the "needs --price-in" note; without any stats flag nothing is printed and `metrics` is `None`.
  - `test_pacing_warning_with_show_and_stats` (monkeypatch `show` scenes as in the earlier wiring tests): `demo.main(["--show", "--pace", "0.4", "--stats", "--skip-scenes"])` output contains `pacing`; `--pace 0` does not.
  - `test_existing_demo_rows_unchanged`: not a new test: the whole existing suite (`tests/test_demo.py`, `tests/test_e2e_scripted.py`) must pass untouched.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_metrics.py -v`. Expected: new tests FAIL.
- [ ] **Step 3: Implement** the `demo.py` changes and write `docs/scaling-notes.md` (the scalability answer in short: what breaks first, how to run `--stats --all --per-day N`, how to read the report, the tier plan, and that figures are measured only for the sample run) and a README.md line for the flags.
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass. Then sanity-check the report with synthetic data: `python3 -c "from decimal import Decimal; from safe_payments import metrics as m; items=[m.InvoiceMetrics('a.txt',2.0,m.Usage(3,900,60,4),'APPROVE','PAID'),m.InvoiceMetrics('b.txt',4.0,m.Usage(5,1500,80,6),'ESCALATE','PAID')]; s=m.summarize(items,Decimal('3'),Decimal('15')); print(m.format_report(s,m.project(s,100000)))"` and read the output once.
- [ ] **Step 5: Commit** `feat: --stats run metrics with cost and capacity projection`
