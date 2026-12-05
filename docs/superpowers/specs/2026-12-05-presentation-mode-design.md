# Presentation Mode (`--show`) — Design (short)

Date: 2026-12-05. Builds on the safe payments agent and the expanded mock data.

## Intent and why
The demo will be recorded as a CLI video for the hackathon. Today it prints a plain table at the end, so a viewer sees nothing while the agent works and never sees *why* a payment was allowed or refused. A presentation mode makes the trust story visible on screen: the agent proposes, the code decides, humans approve risky payments, and the audit log is tamper-evident.

## Goals
- `python3 -m safe_payments.demo --show` prints, per invoice, a live step-by-step view: extracted fields and cross-check result, each policy rule that fired with its reason, a colour-coded verdict (green APPROVE, amber ESCALATE, red BLOCK), the human-approval moment, and the payment with a running ledger balance.
- A styled human-approval prompt (vendor, number, amount, currency, full bank account, every reason), still fail-closed: only `y`/`yes` approves; `--auto-approve` still works and is labelled on screen.
- After the invoices, two short scenes: an **attack scene** (a scripted, fully compromised agent tries to move money and every attempt is refused) and a **tamper scene** (edit a copy of the audit log and show verification fail).
- A colour summary table, final ledger balance and audit verification line.
- A `--pace SECONDS` option (default 0.4 in `--show`, 0 otherwise) so a recording is readable; `--skip-scenes` to omit the two scenes.
- Plain mode (no `--show`) is unchanged and does not import `rich`.
- A short recording guide (`docs/recording-the-demo.md`): the 2-3 minute script and recording tips.

## Non-goals
- Any change to payment-safety code (policy, extraction, tools, tokens, session, rails).
- Live-updating widgets (they fight with `input()` and recordings); output is sequential.
- Recording tooling in the repo, an LLM-driven prompt-injection scene, a web UI.

## Anti-goals
- Presentation code that can influence a decision (it only observes audit events and answers the approval prompt with the same y/yes rule).
- The tamper scene ever modifying the real audit log (it works on a temporary copy).
- Output that leaks `.env` values or API keys.

## Approaches considered
1. **Observe the audit log (chosen).** `LiveAuditLog` subclasses `AuditLog`; each `append` also renders the event. No tool or policy code changes, the same events the auditors see drive the screen, and it cannot drift from reality. Trade-off: the screen mirrors audit events, not raw LLM tool calls.
2. Wrap each tool function to print before/after. Shows raw tool calls, but touches the trust boundary code and duplicates what the audit log already records.
3. Rich `Live` dashboard. Prettier, but breaks `input()` for the approval prompt and is hard to record; rejected.
4. ANSI codes without `rich`. No dependency, but more code for worse output; rejected (user chose `rich`).

## Design (decided)
- New module `safe_payments/show.py`, imported only when `--show` is used. `rich` added to `pyproject.toml` dependencies.
- `LiveAuditLog(AuditLog)`: `append` calls the parent then renders by event name (`extracted`, `policy_decision`, `human_approved`, `human_rejected`, `paid`, `pay_refused`, `error`, `demo_error`); it tracks the running ledger balance from the opening balance and the `paid` events. Values are escaped (`rich.markup.escape`, `repr`) so invoice text cannot inject markup or terminal codes.
- `rich_approver(console, auto=False, pace=0.0)` returns an approver `(invoice, decision) -> bool`.
- `demo.py`: `_run_demo`/`_run_demo_async` accept an optional prebuilt `audit` and an `on_start(filename)` callback; `_process_invoices` calls `on_start` before each invoice. Flags `--show`, `--skip-scenes`, `--pace`.
- **Attack scene** (`run_attack_scene`): a fresh in-memory `Session` and a scripted hostile caller, no LLM. Steps, each showing the tool's real response: (1) `pay` before any policy decision; (2) a forged approval token handed to `guarded_pay`; (3) re-extracting a different invoice number after a BLOCK; (4) paying the same invoice twice after a legitimate payment. Ends by showing the ledger moved only for the one legitimate payment.
- **Tamper scene** (`run_tamper_scene`): copy the audit file to a temp path, show `verify()` True, change one character inside a `paid` entry on the copy, show `verify()` False, delete the copy.
- Tests are offline (no LLM): record a `rich` console into a string and assert on verdicts, rules, balances and refusals; the scenes return structured results that the tests check.

## Left to the builder
Colours, panel layout, wording, exact spacing, how the approval prompt is styled, the recording guide's wording.
