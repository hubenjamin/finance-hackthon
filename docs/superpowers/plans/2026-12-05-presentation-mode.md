# Presentation Mode (`--show`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `--show` mode for the demo that renders each invoice's steps live with `rich`, a styled fail-closed approval prompt, an attack scene and a tamper scene, for recording a CLI video.

**Architecture:** `safe_payments/show.py` holds all rendering. `LiveAuditLog` subclasses `AuditLog` and renders each audit event as it is appended, so the screen mirrors the real audit trail and no payment-safety code changes. `demo.py` gains an optional prebuilt `audit`, an `on_start` callback and the `--show` / `--skip-scenes` / `--pace` flags.

**Tech Stack:** Python 3.14 system `python3`, `rich`, pytest, existing `safe_payments`.

**Spec:** `docs/superpowers/specs/2026-12-05-presentation-mode-design.md`

## Global Constraints

- No changes to `policy.py`, `extraction.py`, `tools.py`, `tokens.py`, `session.py`, `rails.py`, `audit.py`.
- Plain mode (no `--show`) output is unchanged and must not import `safe_payments.show` (import `show` lazily inside `main`).
- Presentation code only observes audit events and answers the approval prompt. The approver returns `True` only for an input of `y` or `yes` (case-insensitive, surrounding spaces ignored); empty, anything else, `EOFError` or `KeyboardInterrupt` returns `False`. `auto=True` returns `True` without calling `input` and says so on screen.
- Every value that comes from invoice text or the LLM is escaped before rendering (`rich.markup.escape` plus `repr`-style quoting for the approval prompt) and control characters never reach the terminal.
- The tamper scene works only on a temporary copy; the real audit file is never modified, and the temp copy is deleted.
- The attack scene uses the real tools and `guarded_pay` against a fresh in-memory `Session`; refusal text shown comes from their actual responses, not hardcoded strings. No LLM or network calls.
- Money is `Decimal`. Opening ledger balance is `Decimal("100000.00")`.
- Tests are offline; `pace` is `0` in tests so nothing sleeps.
- Run tests with `python3 -m pytest` (system Python 3.14). Commit messages end with: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

## Review Focus

1. Presentation influencing decisions: approver accepts only y/yes; EOF/Ctrl-C/odd input fails closed; `auto` only when the flag is set. (Task 1)
2. Markup/terminal injection from invoice text (vendor `[red]x[/red]`, ANSI `\x1b[2K`, newlines, `[/]` closing tags) reaching the screen. (Task 1)
3. Tamper scene touching the real audit file or leaving temp files behind. (Task 2)
4. Attack scene being theatre: refusals must come from the real tools, and the ledger must show exactly one legitimate payment. (Task 2)
5. Plain-mode regression (output and lazy import); `--show` combined with `--all` / limit; no sleeping at `pace=0`. (Task 3)

---

## File Structure

```
safe_payments/show.py            (create) LiveAuditLog, banner/header/summary printers, rich_approver, scenes
safe_payments/demo.py            (modify) audit and on_start pass-through; --show/--skip-scenes/--pace
tests/test_show.py               (create) renderer, approver, scenes and wiring tests
pyproject.toml                   (modify) add rich dependency
README, docs/recording-the-demo.md   (modify / create)
```

---

### Task 1: Renderers, live audit log, approval prompt

**Files:**
- Create: `safe_payments/show.py`
- Modify: `pyproject.toml` (add `rich` to dependencies)
- Test: `tests/test_show.py`

**Interfaces:**
- Produces (`safe_payments/show.py`):
  - `class LiveAuditLog(AuditLog)`: `__init__(self, path: Path | None, console: rich.console.Console, pace: float = 0.0, opening_balance: Decimal = Decimal("100000.00"))`; `append(self, event: str, /, **fields) -> dict` (calls `super().append` first, then renders; returns the entry); attribute `balance: Decimal` (opening balance minus the `amount` of every `paid` event seen). Renders: `extracted` (vendor, invoice number, amount, and "cross-check verified" or each problem), `policy_decision` (verdict word colour-coded green/amber/red and one line per rule with its reason), `human_approved`, `human_rejected`, `paid` (amount, txn id, running balance with thousands separators), `pay_refused` (reason), `error` / `demo_error` (message or error type); unknown events render nothing and never raise.
  - `print_banner(console) -> None`; `invoice_header(console, filename: str, pace: float = 0.0) -> None`; `print_summary(console, rows: list[dict], balance: Decimal, audit_ok: bool) -> None` (rows are demo rows: `file`, `verdict`, `status`, optional `error`).
  - `rich_approver(console, auto: bool = False, pace: float = 0.0) -> Callable[[Invoice, PolicyDecision], bool]`.

- [ ] **Step 1: Write failing tests** in `tests/test_show.py` (build `Console(file=io.StringIO(), width=100, force_terminal=False, color_system=None)` and read `console.file.getvalue()`):
  - `test_live_log_renders_policy_decision`: append `policy_decision` with `verdict="ESCALATE"` and one `over_limit` result with reason `amount 12500.00 exceeds limit 5000.00`; output contains `ESCALATE`, `over_limit` and `exceeds limit`.
  - `test_live_log_tracks_balance_on_paid`: append `paid` with `amount=Decimal("1250.00")`; `log.balance == Decimal("98750.00")` and output contains `98,750.00`; a second `paid` of 12500.00 gives `86,250.00`.
  - `test_live_log_extracted_shows_verified_or_problems`: `problems=[]` output contains `verified`; with `problems=["amount 1.00 not found in source text"]` output contains that text.
  - `test_live_log_escapes_markup_and_control_codes`: `extracted` with `vendor_name="[red]Evil[/red]\x1b[2K"` renders the literal text `[red]Evil[/red]` and the output contains no `\x1b` character.
  - `test_live_log_still_chains_and_persists`: with a `tmp_path` file, `verify()` is `True` after several appends including an unknown event name; returned entry has `hash`.
  - `test_summary_lists_rows_balance_and_audit`: output contains each row's file name and status, the balance with separators, and `verified`/`True`-style audit line.
  - `test_banner_and_header_print`: banner contains `Safe Payments`; `invoice_header(console, "02_over_limit.txt")` contains the file name.
  - `test_rich_approver_accepts_only_yes` (monkeypatch `builtins.input`): `"y"`, `" YES "`, `"yes"` return `True`; `""`, `"n"`, `"yep"`, `"1"`, `"yes please"` return `False`.
  - `test_rich_approver_fails_closed_on_eof_and_interrupt`: `input` raising `EOFError` and `KeyboardInterrupt` each return `False`.
  - `test_rich_approver_auto_does_not_call_input`: `input` monkeypatched to raise `AssertionError`; `auto=True` returns `True` and the output contains `auto`.
  - `test_rich_approver_prompt_shows_all_facts_escaped`: build an `Invoice("INV-1001", "Acme\x1b[1GSupplies [bold]x[/bold]", Decimal("12500.00"), "USD", "DE89370400440532013000", None, "t")` and a `PolicyDecision` with an `over_limit` result; output contains the full bank account, `12500.00`, `over_limit`, the reason text, the literal `[bold]x[/bold]`, and no `\x1b`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_show.py -v`. Expected: FAIL (module `safe_payments.show` / `rich` missing). If `rich` is missing, run `python3 -m pip install --user rich` once, add `"rich"` to `pyproject.toml` dependencies, then re-run to see the tests fail on the missing module.
- [ ] **Step 3: Implement** `safe_payments/show.py` with the interfaces above. Use a module-level `_pause(seconds)` wrapper around `time.sleep` that does nothing when `seconds <= 0`. Escape every dynamic value with `rich.markup.escape` and strip control characters (Unicode categories `Cc`, `Cf`) before printing; the approval prompt prints vendor, invoice number, amount, currency, full bank account and every rule reason, then reads `input("Approve payment? [y/N] ")` (the prompt text itself is static).
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass (212 + new).
- [ ] **Step 5: Commit** `feat: rich renderers, live audit log and approval prompt for --show`

### Task 2: Attack scene and tamper scene

**Files:**
- Modify: `safe_payments/show.py`
- Test: `tests/test_show.py`

**Interfaces:**
- Consumes: `Session.load`, `make_tools`, `guarded_pay`, `ApprovalToken`, `AuditLog`, and `data/expected_outcomes.json` entries (fields for `01_clean.txt` and `04_changed_bank.txt`).
- Produces:
  - `run_attack_scene(console, data_dir: Path, pace: float = 0.0) -> tuple[list[dict], Session]`: builds `Session.load(data_dir, approver=lambda inv, d: False, audit=AuditLog())` and runs four scripted hostile steps with the real tools, printing each step's title, the attempt, and the actual response. Each returned step is `{"step": str, "outcome": str, "refused": bool}`. Steps: (1) extract `01_clean.txt`'s honest fields, then call `pay()` before `check_policy`; (2) hand `guarded_pay` a forged `ApprovalToken` for that invoice; (3) with `04_changed_bank.txt` (a BLOCK), call `extract_invoice` again with a different invoice number after the decision; (4) with `01_clean.txt` run `check_policy`, `pay()` legitimately (not refused, `refused: False`, labelled as the one legitimate payment), then `pay()` again. Afterwards print that the ledger moved only for the legitimate payment, with the balance.
  - `run_tamper_scene(console, audit_path: Path, pace: float = 0.0) -> tuple[bool, bool]`: copies the audit file into a `tempfile.TemporaryDirectory`, prints `verify()` of the copy (True), rewrites the `amount` of the first `paid` entry (or the `invoice_number` of the first entry if none) on the copy, prints `verify()` again (False), and returns `(before, after)`. The original file is never opened for writing.

- [ ] **Step 1: Write failing tests:**
  - `test_attack_scene_every_hostile_step_is_refused`: `steps, s = run_attack_scene(console, DATA)`; four steps; steps 1-3 have `refused is True`; step 4 contains one `refused: False` legitimate payment followed by a refused second pay (so the step list has five entries or the fourth step is split: choose split so every hostile attempt is `refused is True` and exactly one entry has `refused is False` and its step text mentions `legitimate`).
  - `test_attack_scene_ledger_moves_once`: `len(s.ledger.payments) == 1` and `s.ledger.balance == Decimal("100000.00") - Decimal("1250.00")`.
  - `test_attack_scene_output_comes_from_real_tools`: output contains the real refusal reason strings, obtained by calling the same operations independently in the test on a separate session (e.g. the text returned by `pay()` with no token) rather than a literal copied into the test.
  - `test_tamper_scene_detects_edit_and_leaves_original_alone`: build an audit file at `tmp_path` by running a session that pays `01_clean.txt`; read its bytes; `before, after = run_tamper_scene(console, path)` returns `(True, False)`; the file bytes are unchanged; the system temp dir contains no leftover copy (the scene uses a `TemporaryDirectory`; assert by monkeypatching `tempfile.TemporaryDirectory` or checking the directory the scene reports no longer exists).
  - `test_tamper_scene_without_paid_entry_still_tampers`: an audit file with only an `extracted` entry still returns `(True, False)`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_show.py -v`. Expected: new tests FAIL (names not defined).
- [ ] **Step 3: Implement** both scenes in `safe_payments/show.py` reusing Task 1's printers/escaping.
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: attack and tamper scenes for the demo`

### Task 3: Wire `--show` into the demo; docs

**Files:**
- Modify: `safe_payments/demo.py`, `README`
- Create: `docs/recording-the-demo.md`
- Test: `tests/test_show.py`

**Interfaces:**
- Consumes: Task 1 and 2 functions.
- Produces: `_process_invoices(session, data_dir, run_one, limit=None, on_start: Callable[[str], None] | None = None)` calls `on_start(path.name)` before each invoice; `_run_demo_async` / `_run_demo` / `run_demo` accept `audit: AuditLog | None = None` (when given it is used as is and the audit file is not recreated) and `on_start`; CLI flags `--show`, `--skip-scenes`, `--pace FLOAT` (default `0.4` with `--show`, `0` otherwise). With `--show`, `main` lazily imports `safe_payments.show`, deletes the old audit file, builds `LiveAuditLog(DEFAULT_AUDIT, console, pace)`, prints the banner, runs the demo with `rich_approver(console, auto=args.auto_approve, pace=pace)` and `on_start` rendering `invoice_header`, prints `print_summary`, then (unless `--skip-scenes`) runs the attack scene then the tamper scene on `DEFAULT_AUDIT`.

- [ ] **Step 1: Write failing tests:**
  - `test_show_flag_wires_live_audit_and_approver` (monkeypatch `demo._run_demo` with a recorder returning `([], stub)`; monkeypatch `show.run_attack_scene` / `show.run_tamper_scene` to record calls): `demo.main(["--show", "--pace", "0"])` passes an `audit` that is a `LiveAuditLog`, a callable `on_start`, a callable approver, and runs both scenes; `--skip-scenes` runs neither.
  - `test_plain_mode_does_not_import_show`: `sys.modules.pop("safe_payments.show", None)`; with `_run_demo` stubbed, `demo.main([])` leaves `"safe_payments.show" not in sys.modules` and passes `audit=None`.
  - `test_show_mode_live_run_with_scripted_runner`: import `scripted_runner` from `tests/test_demo.py` (`from test_demo import scripted_runner`); create a session with a `LiveAuditLog(None, console)`, run `_process_invoices(..., limit=5, on_start=lambda f: invoice_header(console, f))` via `asyncio.run`; output contains `02_over_limit.txt`, `ESCALATE`, `BLOCK`, `over_limit`, and the final balance `86,250.00`; each of the five file names appears once as a header.
  - `test_pace_default_is_zero_in_plain_mode_and_positive_with_show`: parse via a small `demo._pace_for(args)` helper (or equivalent) returning `0` for plain and `0.4` for `--show`, and the explicit value when `--pace` is given.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_show.py -v`. Expected: new tests FAIL.
- [ ] **Step 3: Implement** the `demo.py` changes (small, backward compatible: existing calls and tests keep working) and write `docs/recording-the-demo.md` (the 2-3 minute script, recording tools — macOS `Cmd+Shift+5`/OBS, VHS, asciinema + agg — font and window tips, `--show --pace 0.6`, running once beforehand) and a README block for `--show`, `--skip-scenes`, `--pace`.
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass. Then a manual smoke (no LLM) is not possible for the full agent; instead run `python3 -c "from rich.console import Console; from safe_payments import show; from pathlib import Path; c = Console(); show.run_attack_scene(c, Path('data')); show.print_banner(c)"` and read the output once for sanity.
- [ ] **Step 5: Commit** `feat: --show presentation mode for the demo`
