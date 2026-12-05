This is a PoC and demo for Finance Hackathon in New York on 12/05/2026.

Run the demo (needs ANTHROPIC_API_KEY, optionally ANTHROPIC_API_BASE, in .env):

  python3 -m safe_payments.demo [--auto-approve] [--all]

- The demo runs the first 5 invoices without options;
- `--all` runs all 50 invoices.
- Without `--auto-approve` you are prompted y/n for escalated invoices.
- Presentation mode (for recording): add `--show` for a live colour-coded view, a styled approval prompt, and an attack scene and a tamper scene at the end.
- `--skip-scenes` omits the scenes;
- `--pace SECONDS` sets the delay between steps (default 0.4). See `docs/recording-the-demo.md`.
- Run metrics: `--stats` prints latency, LLM calls, tokens and outcome rates; add `--price-in` and `--price-out` (USD per million tokens) for cost, `--per-day N` to project capacity and cost, and `--stats-json PATH` to save the numbers. Run it with `--auto-approve` and without `--show` (human approval time and pacing inflate latency). See `docs/scaling-notes.md`.
- Tests (no LLM): `python3 -m pytest`
- `-W ignore::UserWarning` silences the UserWarning (harmless). Google ADK prints it because it marks JSON-schema generation for tool declarations as experimental.

To record the terminal:
- `brew install asciinema agg` if not installed yet
- `asciinema rec demo.cast -c "python3 -m safe_payments.demo --show --pace 0.6"`
- `agg demo.cast demo.gif` converts the recording to an animated GIF.

All validation rules and constraints: `docs/validation-rules.md`.

Mock data: data/ holds 50 invoices, 10 vendors and 12 purchase orders. Invoices
01-05 are hand-written; 06-50 come from `python3 scripts/generate_mock_data.py`
(seeded, reproducible). data/expected_outcomes.json lists each invoice's expected
verdict, final status and the policy rules that fire; tests/test_mock_data.py
checks all 50 against the real policy engine.

Known limitations:
  - The hash-chained audit log detects edited entries and deletions in the
    middle, but not truncation of the final entries.
  - Mock payment rails only; no real money moves.
  - Single currency: only USD invoices can be approved and paid.
  - Single process: session, ledger and token state live in memory.
