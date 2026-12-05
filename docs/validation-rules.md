# Validation rules and constraints

Everything the safe payments agent enforces in code. The LLM only proposes
extracted values; these rules decide. They live in `safe_payments/tools.py`,
`extraction.py`, `policy.py`, `tokens.py` and `session.py`.

## 1. Field limits on `extract_invoice` (LLM-supplied values)

A violation returns `{"status": "error", ...}`, is written to the audit log, and
leaves no current invoice (so nothing can be policy-checked or paid).

| Field | Rule |
|---|---|
| `vendor_name` | At most 120 characters; no control or format characters (Unicode categories `Cc`, `Cf`), so no newlines, ANSI escapes or bidi overrides. |
| `invoice_number` | 1–64 characters from `A-Z a-z 0-9 . _ / # -`, single line. |
| `po_number` | Empty string (no PO), or 1–64 characters from `A-Z a-z 0-9 . _ / # -`, single line. |
| `currency` | 1–64 characters from `A-Z a-z 0-9 . _ / # -`, single line. In practice it must be `USD` (see section 2). |
| `bank_account` | 1–64 characters from `A-Z a-z 0-9`, space and `-`, single line, with at least one letter or digit. Spaced IBANs such as `GB29 NWBK 6016 1331 9268 19` are allowed. |
| `amount` | A decimal string, finite and greater than zero. Non-numeric, `NaN`/`inf`, zero and negative values are rejected. |

The invoice text is **not** an LLM parameter. The host supplies it with
`Session.begin_invoice(raw_text)` and every check below runs against that text.

## 2. Cross-check against the host's invoice text

Each extracted value must be verifiable in the raw text. Any problem is reported
by `find_extraction_problems` and the policy engine turns it into **BLOCK**.

- **Invoice number.** If the text has a labelled line (`Invoice Number:`,
  `Invoice No:`, `Invoice #:`, `Invoice:`; any case), the extracted value must
  equal it, ignoring case and extra whitespace. Several labelled numbers is
  ambiguous and blocks. With no labelled line, the value must appear as a
  standalone token (`INV-100` does not match inside `INV-1001`).
- **Vendor name.** Appears in the text, case-insensitive.
- **Bank account.** Appears in the text, case-insensitive, allowing a single
  space between characters, and not as part of a longer alphanumeric run
  (a real account that is a prefix of a longer one does not match).
- **Amount.** Appears as a standalone positive number: `$1,250.00`, `1250` and
  `1,250.00 USD` verify `1250.00`. Digits inside other identifiers (`PO-7001`,
  `INV-1001`, dates, IBANs), negative or parenthesized amounts, malformed
  grouping (`1,2,5,0`) and `12,500.00` for `1250.00` do not. Formats such as
  `1250USD` (no space) and European `1.250,00` fail closed.
- **Currency.** The text must show exactly one currency (`$` or `USD`, or an
  ISO code or symbol such as EUR, GBP, `€`, `£`). The extracted currency must
  match it, and **only USD is supported**: undetermined, mixed or non-USD
  currencies block.
- **Purchase order.** If the text mentions `PO`, `P.O.` or `Purchase Order`
  (any case, anywhere in a line, `PO Box` excluded), `po_number` is required.
  A given `po_number` must appear in the text and be one of its PO references
  (`PO-7001`, `PO#7001`, `P.O. Number: 7001`, `Purchase Order 7001`, ...). If the
  text has no PO mention, `po_number` may be empty.

## 3. Policy decision

`check_policy` returns the most severe verdict (BLOCK > ESCALATE > APPROVE).

| Rule | Condition | Verdict |
|---|---|---|
| `extraction` | Any problem from section 2 | BLOCK |
| `invalid_amount` | Amount is zero or negative | BLOCK |
| `unknown_vendor` | Vendor not in `data/vendors.json` (name matched ignoring case and whitespace) | BLOCK |
| `bank_details` | Bank account differs from the vendor record (ignoring spaces and case) | BLOCK |
| `duplicate` | Same vendor, invoice number and amount as a paid invoice | BLOCK |
| `amount_conflict` | Same vendor and invoice number as a paid invoice, different amount | BLOCK |
| `similar_amount` | Same vendor and amount as a paid invoice, different invoice number | ESCALATE |
| `over_limit` | Amount greater than 5000.00 (a payment of exactly 5000.00 passes) | ESCALATE |
| `po_mismatch` | Given PO is unknown or its amount differs from the invoice amount | ESCALATE |

Invoice numbers are compared after trimming, collapsing whitespace and
case-folding. Amounts are `Decimal`, never float.

## 4. Workflow constraints

- **One decision per document.** After `check_policy` records a decision, the
  document is locked: `extract_invoice` is refused until the host calls
  `begin_invoice(raw_text)` again. Re-extracting before a decision is allowed.
- **One payment per document.** After PAID, `pay()` is refused.
- **BLOCK is final.** `request_approval` on a BLOCK, or on any state other than
  ESCALATE, returns an error and never calls the approver.
- **REJECTED is final** for that document, and `check_policy` is idempotent: a
  repeat call returns the same decision and issues no new token.
- **Approval.** Only an approver that returns exactly `True` approves. An
  exception or any other return value is a rejection.
- **Tokens.** `pay()` needs an unused token issued by this session's store, bound
  to the invoice number, vendor, bank account and amount. A refused attempt or a
  failed transfer does not burn a valid token; a successful payment does.
- **Tools take no money-moving arguments.** `check_policy`, `request_approval`
  and `pay` act only on session state.
- **Audit.** Every extraction, decision (with all rule results), approval,
  refusal and error is appended to a hash-chained log. `AuditLog.append` rejects
  the reserved field names `event`, `ts`, `prev_hash` and `hash`.

## 5. Human approval prompt (demo)

The interactive approver shows vendor, invoice number, amount, currency, the full
bank account and every policy reason, with each value escaped so the invoice
cannot inject extra lines or terminal codes. It returns `True` only for an
explicit `y` or `yes`; `--auto-approve` answers yes.

## 7. Mock data

`data/` holds 50 invoices, 10 vendors and 12 purchase orders. Invoices `01`-`05`
are hand-written (the demo story); `06`-`50` are generated, covering clean
payments, PO-backed invoices, an invoice exactly at the 5,000.00 limit,
alternative PO label formats (`P.O. Number:`, `Purchase Order:`), over-limit escalations (approved and rejected), duplicates, an amount conflict,
similar-amount and PO-mismatch escalations, changed bank details, unknown
vendors and EUR invoices.

- `data/expected_outcomes.json` records, for every invoice, the fields an honest
  extraction produces, the expected verdict, the scripted approver's answer, the
  final status and the exact policy rules that fire (so a duplicate is proven to be
  a duplicate, not just an extraction failure). `tests/test_mock_data.py` runs all 50 through the real tools
  and checks each one, the final ledger balance (100,000.00 minus the 76,093.53
  of expected payments) and the audit chain.
- Regenerate with `python3 scripts/generate_mock_data.py` (seeded, so the output
  is reproducible). A test fails if the committed files drift from the generator.
- `python3 -m safe_payments.demo` runs the first 5 invoices; add `--all` to run
  all 50 (about ten times as many LLM calls).

## 6. Known limits

- The audit log detects edits and deletions in the middle, not truncation of the
  final entries.
- Mock rails only, USD only, single process (state lives in memory).
- The PO check cannot tell a real PO reference from an unrelated standalone
  "PO" in the text (it fails closed), and an invoice naming several POs accepts
  any one of them (the amount must still match the PO record or it escalates).
