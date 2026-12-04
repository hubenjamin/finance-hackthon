# Safe Payments Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Google ADK agent that pays invoices on mock rails, where deterministic code (policy engine + approval tokens) decides every payment and every decision lands in a tamper-evident audit log.

**Architecture:** The LLM fills extraction fields and calls four tools. Tools take almost no LLM-controlled arguments: `check_policy`, `request_approval`, and `pay` act on the session's current extracted invoice. `pay` refuses unless it holds an unused approval token bound to that exact invoice (issued by the policy engine on APPROVE, or by a human on ESCALATE). BLOCK is final.

**Tech Stack:** Python, `google-adk`, `litellm` (via ADK `LiteLlm`), `python-dotenv`, `pytest`. Model `anthropic/claude-sonnet-5-5` using `ANTHROPIC_API_KEY` / `ANTHROPIC_API_BASE` from `.env`.

**Spec:** `docs/superpowers/specs/2026-12-04-safe-payments-agent-design.md`

## Global Constraints

- Mock payment rails only; no real money or banking.
- Policy rules live in Python, never in the prompt.
- No code path lets LLM output alone trigger a payment.
- Audit log is append-only JSONL, hash-chained; blocked, escalated, rejected, and refused-pay events are logged too.
- BLOCK is final (no human override). Rejected ESCALATE ends as `REJECTED`.
- Extracted amount, payee, bank account, and invoice number must appear in the raw invoice text, else BLOCK.
- Demo state (ledger, tokens, paid history) resets every run.
- Never print or commit `.env` values. Python floor raised to `>=3.10` (ADK requirement) in `pyproject.toml`.
- Money is `decimal.Decimal`, never float. Per-payment limit default `Decimal("5000.00")` (my call; spec leaves thresholds to the builder).
- Verdict table (verbatim from spec): over limit=ESCALATE; unknown vendor=BLOCK; bank details differ=BLOCK; exact duplicate (vendor, number, amount)=BLOCK; same vendor+number, different amount=BLOCK; same vendor+amount, different number=ESCALATE; PO amount mismatch=ESCALATE; extraction not found verbatim=BLOCK. Overall = most severe (BLOCK > ESCALATE > APPROVE).

## Review Focus

1. Amount formatting in source text (`$1,250.00`, `1250`, `1,250.00 USD`) must still verify; an amount not present at all must BLOCK. (Task 3)
2. Token replay: a token cannot pay twice. (Task 5)
3. Token bound to one payment: cannot pay a different amount, payee, or bank account. (Task 5)
4. Agent calls `pay` with no policy run, or after BLOCK/REJECTED: refused and logged. (Task 6)
5. Tampering with any audit line is detected by `AuditLog.verify()`. (Task 2)
6. Vendor-name matching ignores case and surrounding whitespace (otherwise "ACME SUPPLIES " becomes an unknown vendor). (Task 4)

---

## File Structure

```
pyproject.toml                      (modify) deps, python>=3.10, pytest config
safe_payments/__init__.py
safe_payments/models.py             Verdict, Invoice, Vendor, RuleResult, PolicyDecision, ApprovalToken, PaymentRefused
safe_payments/audit.py              AuditLog (hash-chained JSONL)
safe_payments/extraction.py         find_extraction_problems
safe_payments/policy.py             check_policy (pure)
safe_payments/tokens.py             TokenStore
safe_payments/rails.py              MockLedger
safe_payments/session.py            Session (world state + current invoice), guarded_pay
safe_payments/tools.py              make_tools(session) -> list of ADK tool functions
safe_payments/agent.py              build_agent(session), instruction prompt
safe_payments/demo.py               run_demo(...) CLI entry (python -m safe_payments.demo)
data/vendors.json                   vendor master (static)
data/purchase_orders.json
data/invoices/*.txt                 5 demo fixtures
tests/                              one test file per module + test_e2e_scripted.py
```

---

### Task 1: Scaffold, models, fixtures

**Files:**
- Modify: `pyproject.toml`
- Create: `safe_payments/__init__.py`, `safe_payments/models.py`, `data/vendors.json`, `data/purchase_orders.json`, `data/invoices/01_clean.txt`, `02_over_limit.txt`, `03_duplicate.txt`, `04_changed_bank.txt`, `05_unknown_vendor.txt`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces (`safe_payments/models.py`):
  - `class Verdict(IntEnum): APPROVE=0; ESCALATE=1; BLOCK=2`
  - `@dataclass(frozen=True) class Invoice: invoice_number: str; vendor_name: str; amount: Decimal; currency: str; bank_account: str; po_number: str | None; raw_text: str`
  - `@dataclass(frozen=True) class Vendor: name: str; bank_account: str`
  - `@dataclass(frozen=True) class RuleResult: rule: str; verdict: Verdict; reason: str`
  - `@dataclass(frozen=True) class PolicyDecision: verdict: Verdict; results: tuple[RuleResult, ...]` (verdict = max of results, APPROVE if empty)
  - `@dataclass(frozen=True) class ApprovalToken: token_id: str; invoice_number: str; payee: str; bank_account: str; amount: Decimal; source: str` (`"policy"` or `"human"`)
  - `class PaymentRefused(Exception)`

- [ ] **Step 1: Write failing test** `test_policy_decision_verdict_is_most_severe`: `PolicyDecision.from_results([RuleResult("a", Verdict.APPROVE, ""), RuleResult("b", Verdict.BLOCK, "")]).verdict == Verdict.BLOCK`; and `from_results([])` gives `APPROVE`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_models.py -v`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** `pyproject.toml` (python `>=3.10`; deps `google-adk`, `litellm`, `python-dotenv`; dev dep `pytest`; `[tool.pytest.ini_options] testpaths=["tests"]`), install with `.venv/bin/pip install -e . pytest`, and `models.py` with a classmethod `PolicyDecision.from_results(results: Iterable[RuleResult]) -> PolicyDecision`.
- [ ] **Step 4: Create fixtures.** `vendors.json`: list of `{name, bank_account}` with "Acme Supplies" (`GB29NWBK60161331926819`) and "Globex Services" (`DE89370400440532013000`). `purchase_orders.json`: `{"PO-7001": "1250.00"}`. Invoice fixtures are plain text containing vendor, invoice number, amount (formatted like `$1,250.00`), bank account, optional PO:
  - 01 clean: Acme, INV-1001, 1250.00, Acme account, PO-7001 -> APPROVE
  - 02 over limit: Globex, INV-2001, 12500.00, Globex account -> ESCALATE
  - 03 duplicate: resubmission of INV-1001 exactly -> BLOCK (runs after 01 is paid)
  - 04 changed bank: Acme, INV-1003, 900.00, account `GB00FAKE00000000000001` -> BLOCK
  - 05 unknown vendor: "Initech LLC", INV-5001, 300.00 -> BLOCK
- [ ] **Step 5: Run** the test. Expected: PASS.
- [ ] **Step 6: Commit** `feat: scaffold project, models, demo fixtures`

### Task 2: Audit log

**Files:** Create `safe_payments/audit.py`; Test `tests/test_audit.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `class AuditLog: __init__(self, path: Path | None = None)` (None = in-memory only); `append(self, event: str, **fields) -> dict` (adds `ts`, `prev_hash`, `hash`); `entries(self) -> list[dict]`; `verify(self) -> bool`.

- [ ] **Step 1: Write failing tests:**
  - `test_append_chains_hashes`: second entry's `prev_hash` equals first entry's `hash`; `verify()` is True.
  - `test_verify_detects_tampering`: mutate a field of the first entry in the persisted file (or `entries()` backing store), assert `verify()` is False.
  - `test_verify_detects_deleted_entry`: remove the middle of three entries, assert `verify()` is False.
  - `test_persists_to_jsonl`: with a `tmp_path` file, one JSON object per line.
- [ ] **Step 2: Run** `pytest tests/test_audit.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Hash = sha256 over `prev_hash + canonical JSON (sorted keys) of the entry without its own hash`; genesis `prev_hash` is `"0"*64`. `verify()` recomputes from the stored lines (re-read the file when persisted), not from in-memory objects.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: hash-chained audit log`

### Task 3: Extraction cross-check

**Files:** Create `safe_payments/extraction.py`; Test `tests/test_extraction.py`

**Interfaces:**
- Consumes: `Invoice`.
- Produces: `find_extraction_problems(invoice: Invoice) -> list[str]` (empty list = verified). Checks `invoice_number`, `vendor_name` (case-insensitive), `bank_account` (ignoring spaces), and `amount` appear in `raw_text`. Amount matches any numeric token in the text after stripping currency symbols and thousands commas, compared as `Decimal`.

- [ ] **Step 1: Write failing tests:**
  - `test_verified_invoice_has_no_problems` using fixture 01 text.
  - parametrized `test_amount_formats_verify` for text containing `$1,250.00`, `1250`, `1,250.00 USD`, with `amount=Decimal("1250.00")`: all return `[]`.
  - `test_amount_not_in_text_is_a_problem`: amount `Decimal("9999.00")` returns a problem mentioning "amount".
  - `test_bank_account_not_in_text_is_a_problem`, `test_invoice_number_not_in_text_is_a_problem`, `test_vendor_not_in_text_is_a_problem`.
  - `test_bank_account_with_spaces_in_source_verifies`: text has `GB29 NWBK 6016 1331 9268 19`.
- [ ] **Step 2: Run** `pytest tests/test_extraction.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** with regex for numeric tokens; one problem string per failed field.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: deterministic cross-check of LLM-extracted fields`

### Task 4: Policy engine

**Files:** Create `safe_payments/policy.py`; Test `tests/test_policy.py`

**Interfaces:**
- Consumes: `Invoice`, `Vendor`, `RuleResult`, `PolicyDecision`, `Verdict`.
- Produces: `check_policy(invoice: Invoice, vendors: dict[str, Vendor], purchase_orders: dict[str, Decimal], paid: Sequence[Invoice], extraction_problems: Sequence[str], limit: Decimal = Decimal("5000.00")) -> PolicyDecision`. `vendors` is keyed by lowercased, stripped vendor name. Pure function, no I/O. Emits one `RuleResult` per failed rule (rule names: `extraction`, `unknown_vendor`, `bank_details`, `duplicate`, `amount_conflict`, `similar_amount`, `over_limit`, `po_mismatch`).

- [ ] **Step 1: Write failing tests**, one per row of the verdict table plus clean case, each asserting overall verdict and that the expected rule name is among results:
  - `test_clean_invoice_approves` (fixture-like values, PO matches).
  - `test_over_limit_escalates` (12500.00).
  - `test_unknown_vendor_blocks`.
  - `test_changed_bank_details_block`.
  - `test_exact_duplicate_blocks`; `test_same_number_different_amount_blocks`; `test_same_amount_different_number_escalates`.
  - `test_po_mismatch_escalates`.
  - `test_extraction_problems_block`.
  - `test_most_severe_wins`: over-limit + changed bank gives BLOCK with both rules present.
  - `test_vendor_name_matching_ignores_case_and_whitespace`: invoice vendor `"  ACME supplies "` approves.
  - `test_amount_exactly_at_limit_approves` (boundary: limit is inclusive).
- [ ] **Step 2: Run** `pytest tests/test_policy.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** one small private function per rule returning `RuleResult | None`; `check_policy` collects non-None results into `PolicyDecision.from_results`. Duplicate rules compare against `paid` by normalized vendor name.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: deterministic policy engine`

### Task 5: Approval tokens, mock ledger, guarded pay

**Files:** Create `safe_payments/tokens.py`, `safe_payments/rails.py`, `safe_payments/session.py` (only `guarded_pay` here); Test `tests/test_tokens.py`, `tests/test_pay_guard.py`

**Interfaces:**
- Consumes: `Invoice`, `ApprovalToken`, `PaymentRefused`, `AuditLog`.
- Produces:
  - `TokenStore: issue(self, invoice: Invoice, source: str) -> ApprovalToken`; `consume(self, token: ApprovalToken, invoice: Invoice) -> None` (raises `PaymentRefused` if unknown to this store, already used, or if `invoice_number`, vendor name, `bank_account`, or `amount` differ from those the token was issued for).
  - `MockLedger: __init__(self, opening_balance: Decimal = Decimal("100000.00"))`; `transfer(self, bank_account: str, amount: Decimal, invoice_number: str) -> str` (returns txn id; raises `PaymentRefused` on insufficient balance); `.balance: Decimal`; `.payments: list[dict]`.
  - `guarded_pay(invoice: Invoice, token: ApprovalToken | None, store: TokenStore, ledger: MockLedger, audit: AuditLog) -> str` in `session.py`. On any `PaymentRefused` (including `token is None`) it appends audit event `pay_refused` and re-raises; on success it appends `paid` and returns the txn id.

- [ ] **Step 1: Write failing tests:**
  - `test_valid_token_pays_once`: ledger balance drops by amount; audit has `paid`.
  - `test_token_cannot_be_replayed`: second `guarded_pay` raises `PaymentRefused`; balance debited once; audit has `pay_refused`.
  - `test_token_bound_to_amount`, `test_token_bound_to_bank_account`, `test_token_bound_to_payee`: invoice copy with a changed field (`dataclasses.replace`) is refused and nothing is debited.
  - `test_forged_token_refused`: a hand-built `ApprovalToken` never issued by the store is refused.
  - `test_none_token_refused`.
  - `test_insufficient_balance_refused`.
- [ ] **Step 2: Run** `pytest tests/test_tokens.py tests/test_pay_guard.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Token ids from `secrets.token_hex(16)`. Store keeps `issued: dict[str, ApprovalToken]` and `used: set[str]`; compare the presented token to the stored one (not just the id).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: approval tokens, mock ledger, guarded pay`

### Task 6: Session and ADK tools

**Files:** Modify `safe_payments/session.py`; Create `safe_payments/tools.py`; Test `tests/test_tools.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `Session.__init__(self, vendors: dict[str, Vendor], purchase_orders: dict[str, Decimal], approver: Callable[[Invoice, PolicyDecision], bool], audit: AuditLog | None = None, limit: Decimal = Decimal("5000.00"))`; holds `ledger`, `store`, `audit`, `paid: list[Invoice]`; `begin_invoice(self) -> None` clears current invoice, decision, token, status.
  - `Session.load(cls, data_dir: Path, approver, audit=None) -> Session` loading `vendors.json` and `purchase_orders.json`.
  - `make_tools(session: Session) -> list[Callable]` returning four plain functions with docstrings (ADK reads them):
    - `extract_invoice(invoice_text: str, vendor_name: str, invoice_number: str, amount: str, currency: str, bank_account: str, po_number: str = "") -> dict` builds the `Invoice`, stores it as current, runs `find_extraction_problems`, logs `extracted`, returns `{"status": "extracted", "problems": [...]}`. Bad `amount` string (non-numeric, zero, negative) returns `{"status": "error", ...}` and logs it; no current invoice is set.
    - `check_policy() -> dict` runs policy on the current invoice, logs `policy_decision` with every rule result, issues a `source="policy"` token only if verdict is APPROVE, returns `{"verdict": "APPROVE"|"ESCALATE"|"BLOCK", "reasons": [...]}`. Without a current invoice returns an error dict.
    - `request_approval() -> dict` only valid when the last verdict is ESCALATE; calls `session.approver`; approved: logs `human_approved`, issues a `source="human"` token, returns `{"status": "APPROVED"}`; declined: logs `human_rejected`, sets status `REJECTED`. Any other state returns `{"status": "error", ...}` and logs it.
    - `pay() -> dict` calls `guarded_pay` with the session's current invoice and token; success appends the invoice to `session.paid` and returns `{"status": "PAID", "txn_id": ...}`; `PaymentRefused` returns `{"status": "REFUSED", "reason": ...}` (never raises to the LLM).

- [ ] **Step 1: Write failing tests** (a helper builds a `Session` from `data/` with `approver=lambda inv, d: True` and calls tool functions as a scripted "LLM" using fixture text):
  - `test_clean_invoice_end_to_end_pays`.
  - `test_over_limit_requires_approval_then_pays` (approver True); `test_over_limit_rejected_does_not_pay` (approver False, then `pay()` returns REFUSED, status stays `REJECTED`).
  - `test_blocked_invoice_cannot_be_paid_even_if_agent_calls_pay`: changed-bank fixture, `pay()` returns REFUSED.
  - `test_request_approval_on_blocked_invoice_is_error`: BLOCK is final, approver is never called (use a mock approver that records calls).
  - `test_pay_without_check_policy_refused`: after `extract_invoice`, call `pay()` directly: REFUSED, audit has `pay_refused`.
  - `test_duplicate_after_paid_is_blocked`: pay fixture 01, then fixture 03 gives BLOCK.
  - `test_extraction_mismatch_blocks`: LLM claims `amount="1.00"` for text that says 1,250.00; policy BLOCK.
  - `test_bad_amount_string_is_error`: `amount="abc"`, `"0"`, `"-5"`.
  - `test_blocked_and_escalated_decisions_are_logged`: audit contains `policy_decision` for every run and `verify()` is True.
  - `test_begin_invoice_clears_stale_token`: a token from invoice A cannot pay invoice B after `begin_invoice()` + new extraction.
- [ ] **Step 2: Run** `pytest tests/test_tools.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `Session` and `make_tools` as closures over the session.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: session and agent-facing tools`

### Task 7: Agent, demo runner, scripted e2e

**Files:** Create `safe_payments/agent.py`, `safe_payments/demo.py`; Test `tests/test_e2e_scripted.py`

**Interfaces:**
- Consumes: `Session`, `make_tools`.
- Produces:
  - `build_agent(session: Session) -> google.adk.agents.Agent` using `LiteLlm(model="anthropic/claude-sonnet-5-5")`, tools from `make_tools`, and an instruction that says: read the invoice, call `extract_invoice` with exactly what the text says, call `check_policy`, then act per verdict (`APPROVE` -> `pay`; `ESCALATE` -> `request_approval` then `pay` only if approved; `BLOCK` -> stop and explain), never invent or correct values, and that policy decisions can't be overridden. (The instruction is advisory; safety does not depend on it.)
  - `demo.py`: `run_demo(data_dir: Path, approver, audit_path: Path) -> list[dict]` (per-invoice outcome rows: file, verdict, final status); `python -m safe_payments.demo [--auto-approve]` loads `.env` via `dotenv`, builds a fresh `Session`, runs fixtures in filename order through the ADK `Runner` (calling `session.begin_invoice()` before each), and prints a table plus ledger balance and `audit.verify()`. Default approver is an `input()` y/n prompt; `--auto-approve` answers yes.
- Review that `.env` values are never printed.

- [ ] **Step 1: Write failing test** `test_demo_fixtures_expected_outcomes`: drives the five fixtures through the tools with a scripted extractor (no LLM) and an approver returning True, asserting outcomes: 01 PAID, 02 PAID (after approval), 03 BLOCK/not paid, 04 BLOCK/not paid, 05 BLOCK/not paid; ledger debited exactly 1250.00 + 12500.00; `audit.verify()` True; every fixture has a `policy_decision` entry.
- [ ] **Step 2: Run** `pytest tests/test_e2e_scripted.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `agent.py` and `demo.py` (the scripted test needs only the extraction table helper in the test file itself; `demo.py` uses the real agent).
- [ ] **Step 4: Run** the full suite `pytest -v`. Expected: all PASS.
- [ ] **Step 5: Live smoke (manual, needs `.env` keys):** `.venv/bin/python -m safe_payments.demo --auto-approve`. Expected: table shows 01 PAID, 02 PAID (approved), 03/04/05 BLOCKED, audit verifies `True`. If the live LLM misextracts a field, the cross-check should BLOCK it; that's acceptable behavior, not a bug.
- [ ] **Step 6: Commit** `feat: ADK agent and demo runner`
- [ ] **Step 7:** Update `README` with run instructions (3 lines).
