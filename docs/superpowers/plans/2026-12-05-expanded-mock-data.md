# Expanded Mock Data Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grow the mock data to 50 invoices / 10 vendors / ~12 POs, keep the 5-invoice live demo as the default, and add a `--all` flag for all 50.

**Architecture:** A seeded generator script writes `data/vendors.json`, `data/purchase_orders.json`, `data/invoices/06..50_*.txt` and `data/expected_outcomes.json` (the manifest). Tests drive the real tools with a scripted "honest LLM" built from the manifest and assert every verdict, status, the ledger balance and the audit chain. The demo gets a `limit` (default 5 from the CLI, none with `--all`).

**Tech Stack:** Python 3.14 system `python3`, pytest, existing `safe_payments` package (no policy/extraction changes).

**Spec:** `docs/superpowers/specs/2026-12-05-expanded-mock-data-design.md`

## Global Constraints

- `01`-`05` invoice files, the two existing vendors (Acme Supplies `GB29NWBK60161331926819`, Globex Services `DE89370400440532013000`) and `PO-7001` = `1250.00` stay byte-for-byte unchanged; new vendors/POs are appended after them.
- No changes to `policy.py`, `extraction.py`, `tools.py`, `tokens.py`, `session.py`, `rails.py`. The data fits the rules, not the reverse.
- Ledger opening balance stays `Decimal("100000.00")`; total of all expected payments (including `01`-`05`'s 13,750.00) must be at most 100,000.00 and the generator asserts it.
- Per-payment limit is 5000.00, inclusive (spec). Money is `Decimal`.
- Invoice files use the existing template (`INVOICE` / `Vendor:` / `Invoice Number:` / `Amount Due: $N,NNN.NN` / `Bank Account:` / optional `PO Number:`), one labelled invoice number per file, USD `$` unless a case is deliberately EUR.
- Invoice numbers are unique across files except deliberate duplicates, and none is a prefix of another (e.g. never both `INV-1004` and `INV-10040`).
- Output is deterministic (seed `2026`); committed generated files equal a fresh run.
- Commit messages end with: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`
- Run tests with `python3 -m pytest` (system Python 3.14); no network or LLM calls in tests.

## Review Focus

1. Unintended rule collisions: a random amount that equals another paid invoice's amount for the same vendor triggers `similar_amount` ESCALATE. Test: the real policy verdict equals the manifest for all 50 invoices. (Task 2)
2. Substring collisions in the scripted runner and extraction (invoice number inside another, `PO-7001` inside `PO-70010`). Test: invoice numbers and PO numbers are unique and none is a prefix of another. (Task 2)
3. Paid total exceeding the 100,000.00 balance would make a payment refuse mid-run. Test: exact final ledger balance equals 100,000.00 minus the manifest's expected paid total, and the generator asserts the sum fits. (Task 2)
4. Generator drift or clobbering `01`-`05`. Test: a fresh `build()` equals the committed files and manifest; `01`-`05` are never in the generator's output set. (Task 2)
5. `--all` / default semantics: default is 5 not 50; `--all` is no limit; a limit above the file count works; a data dir with fewer files than the limit works. (Task 1)

---

## File Structure

```
safe_payments/demo.py                  (modify) limit param, DEFAULT_LIMIT, --all flag
tests/test_demo.py                     (modify) limit=5 in the existing runs; new limit/--all tests
scripts/generate_mock_data.py          (create) seeded generator: build() and main()
data/vendors.json                      (modify) 10 vendors (2 existing first)
data/purchase_orders.json              (modify) ~12 POs (PO-7001 first)
data/invoices/06_*.txt .. 50_*.txt     (create) 45 invoices
data/expected_outcomes.json            (create) manifest for all 50
tests/test_mock_data.py                (create) generator drift, uniqueness, manifest-driven e2e
tests/test_e2e_scripted.py             (modify) keep the focused 5-invoice test, limited to 01-05
README, docs/validation-rules.md       (modify) Mock data section and --all
```

---

### Task 1: Demo limit and `--all`

**Files:**
- Modify: `safe_payments/demo.py` (`_process_invoices`, `_run_demo_async`, `_run_demo`, `run_demo`, `main`)
- Modify: `tests/test_demo.py`

**Interfaces:**
- Produces: `DEFAULT_LIMIT = 5`; `_process_invoices(session, data_dir, run_one, limit: int | None = None) -> list[dict]` (processes the first `limit` invoice files by sorted filename, all if `None`); `_run_demo(data_dir, approver, audit_path, limit: int | None = None)` and `run_demo(data_dir, approver, audit_path, limit: int | None = None)` pass it through; CLI `main(argv)` calls `_run_demo(..., limit=None if args.all else DEFAULT_LIMIT)`.

- [ ] **Step 1: Write failing tests** in `tests/test_demo.py`:
  - `test_limit_processes_only_first_n_files`: `process(s, scripted_runner(s), limit=3)` returns 3 rows (`01`..`03`); `limit=None` returns all files in the data dir; `limit=100` returns all (no error).
  - `test_cli_default_limit_is_five_and_all_flag_removes_it`: monkeypatch `demo._run_demo` to a recorder returning `([], session_stub)`-compatible values (rows `[]`, and a stub with `ledger.balance` and `audit.verify()`), call `demo.main([])` and `demo.main(["--all"])`; assert the recorded `limit` is `5` then `None`.
  - Change the helper `process(session, run_one, data_dir=DATA)` to accept `limit=5` by default and pass it through, so the existing assertions keep describing `01`-`05` once more invoices exist.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_demo.py -v`. Expected: new tests FAIL (unexpected keyword `limit` / `AttributeError`).
- [ ] **Step 3: Implement** the signatures above in `safe_payments/demo.py`: slice the sorted file list with `[:limit]`; add `parser.add_argument("--all", action="store_true", help="run every invoice in data/invoices (default: first 5)")`; update the CLI epilog/help accordingly.
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all pass (201 + new).
- [ ] **Step 5: Commit** `feat: demo limit and --all flag`

### Task 2: Generator, 50-invoice mock data, manifest-driven e2e, docs

**Files:**
- Create: `scripts/generate_mock_data.py`, `data/expected_outcomes.json`, `data/invoices/06_*.txt` .. `50_*.txt`
- Modify: `data/vendors.json`, `data/purchase_orders.json`, `tests/test_e2e_scripted.py`, `README`, `docs/validation-rules.md`
- Test: `tests/test_mock_data.py`

**Interfaces:**
- Consumes: the existing tools (`Session.load`, `make_tools`) and the manifest.
- Produces:
  - `build() -> dict[str, str]` in `scripts/generate_mock_data.py`: relative path under `data/` -> file content, covering `vendors.json`, `purchase_orders.json`, `expected_outcomes.json` and `invoices/06..50_*.txt` only (never `01`-`05`). Deterministic (`random.Random(2026)`). Asserts internally that unique-number and total-fits constraints hold.
  - `main() -> None` writes `build()` into `data/` (creating `data/invoices`), and is the `__main__` entry.
  - Manifest `data/expected_outcomes.json`: a JSON list ordered by filename, one object per invoice file `01`..`50`, `{"file": str, "fields": {vendor_name, invoice_number, amount (str), currency, bank_account, po_number (str, "" if none)}, "verdict": "APPROVE"|"ESCALATE"|"BLOCK", "approve": bool (what the scripted approver answers; always true unless the verdict is ESCALATE), "status": "PAID"|"BLOCKED"|"REJECTED"}`. The first five objects reproduce the five existing fixtures' expected outcomes (`01` APPROVE/PAID, `02` ESCALATE/approve/PAID, `03`-`05` BLOCK/BLOCKED) with the same extraction fields as `tests/test_e2e_scripted.py` `EXTRACTIONS`.

**Data mix for `06`-`50` (45 invoices; builder picks vendors/amounts/numbers):**
- 12 clean, no PO, amounts 300.00-1,500.00 -> APPROVE / PAID
- 8 clean with a matching PO (PO amount equals invoice amount, 400.00-2,000.00) -> APPROVE / PAID
- 1 clean at exactly 5000.00 (limit boundary) -> APPROVE / PAID
- 5 over-limit (5,500.00-9,000.00) approved -> ESCALATE / PAID; 3 over-limit rejected -> ESCALATE / `approve: false` / REJECTED
- 3 exact duplicates of earlier paid invoices (same vendor, number, amount) -> BLOCK / BLOCKED; 1 same vendor+number, different amount -> BLOCK / BLOCKED
- 2 similar-amount (same vendor and amount as an earlier paid invoice, new number): 1 approved -> ESCALATE / PAID, 1 rejected -> ESCALATE / REJECTED
- 3 changed bank details (known vendor, other account) -> BLOCK; 3 unknown vendors -> BLOCK
- 2 PO mismatch (invoice cites a known PO whose amount differs): 1 approved -> ESCALATE / PAID, 1 rejected -> ESCALATE / REJECTED
- 2 EUR invoices (`EUR` amount line; fields `currency: "EUR"`) -> BLOCK / BLOCKED
- Duplicate-type invoices sort after the invoice they repeat. Amounts for paid invoices are chosen so no unintended `(vendor, amount)` repeats occur; a new vendor/PO must never share a number or IBAN with another.
- Vendors: the 2 existing plus 8 new fictional companies, each with a distinct plausible IBAN (keep to `A-Z0-9` only, shape-valid); POs `PO-7001` plus about 11 new `PO-70NN`-style numbers (all four-digit suffixes, none a prefix of another).

- [ ] **Step 1: Write failing tests** in `tests/test_mock_data.py`:
  - `test_generator_output_matches_committed_data`: for every `(rel, content)` in `build()`, `(DATA / rel).read_text() == content`; and `build()` called twice returns equal dicts; no key starts with `invoices/01`..`invoices/05`.
  - `test_data_counts`: 50 files in `data/invoices`, 10 vendors, between 10 and 14 POs, manifest has 50 entries ordered by filename and matching the sorted file names.
  - `test_invoice_and_po_numbers_are_unique_and_prefix_free`: labelled invoice numbers are unique except for entries whose manifest `verdict` is BLOCK for duplication (the duplicate/amount-conflict files, identified as: same `(vendor_name, invoice_number)` appears earlier); no invoice number is a prefix of a different one; no PO number is a prefix of a different one.
  - `test_vendor_ibans_are_distinct_and_shape_valid`: 10 distinct accounts, each fullmatching `[A-Z0-9]{15,34}`.
  - `test_manifest_driven_e2e_all_50`: one `Session.load(DATA, approver=<answers manifest approve for the invoice currently under test>, audit=AuditLog())`; for each manifest entry in order: `begin_invoice(file text)`, `extract_invoice(**fields)`, `check_policy`, if ESCALATE `request_approval` (the approver looks up `approve` for `fields["invoice_number"]` of the current entry), then `pay` when allowed; assert per entry `verdict` equals the manifest and final status (PAID if the ledger gained a payment, REJECTED if `request_approval` returned REJECTED, else BLOCKED) equals the manifest; finally assert `ledger.balance == Decimal("100000.00") - sum(amounts of PAID entries)`, `ledger.payments` count equals the PAID count, `audit.verify()` is True, and one `policy_decision` audit event exists per entry.
  - `test_expected_paid_total_fits_the_ledger`: sum of PAID amounts in the manifest is at most `Decimal("100000.00")`.
  - Rewrite `tests/test_e2e_scripted.py::test_demo_fixtures_expected_outcomes` to iterate only the files named in `EXTRACTIONS` (`01`-`05`) via `sorted((DATA / "invoices").glob("0[1-5]_*.txt"))` so it stays a focused 5-invoice test.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_mock_data.py tests/test_e2e_scripted.py -v`. Expected: FAIL (`scripts.generate_mock_data` missing / counts wrong). Create `scripts/__init__.py` only if the import needs it; otherwise load the script in the test with `importlib` by path.
- [ ] **Step 3: Implement** `scripts/generate_mock_data.py` (`build()`, `main()`, `__main__` guard). The generator must keep `vendors.json` / `purchase_orders.json` formats identical to the existing files (list of `{"name","bank_account"}`; object `{PO: "amount-string"}`) with existing entries first.
- [ ] **Step 4: Run** `python3 scripts/generate_mock_data.py`, confirm `git status` shows only `data/` additions/modifications (no change to `01`-`05`), then `python3 -m pytest -q`. Expected: all pass. If the real policy disagrees with a manifest verdict, fix the data/manifest (not the policy) and regenerate.
- [ ] **Step 5: Docs.** Add a short "Mock data" section to `docs/validation-rules.md` and `README`: counts (50 invoices / 10 vendors / ~12 POs), how to regenerate (`python3 scripts/generate_mock_data.py`), the manifest's purpose, and `python3 -m safe_payments.demo` (first 5) versus `--all` (all 50).
- [ ] **Step 6: Commit** `feat: expand mock data to 50 invoices, 10 vendors, with generator and manifest`
