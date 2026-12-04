# Safe Payments Agent — Design

Date: 2026-12-04

## Intent and why

Build a finance agent that pays invoices on its own but acts safely and earns trust. The hackathon theme is "finance agents that can act safely and earn trust" (markets, payments, compliance/fraud, finance ops). The product is the trust mechanism: the LLM reasons and proposes, deterministic code decides, humans approve risky actions, and every decision is logged.

Demo goal: show the agent auto-paying a clean invoice, escalating a risky one, and blocking a fraudulent one (duplicate, changed bank details, unknown vendor), each with a clear reason and an audit trail.

## Goals

- Agent reads an invoice, checks it against vendor records and payment policy, and ends in exactly one of: `APPROVE` (auto-pay), `ESCALATE` (human approval), `BLOCK`.
- The LLM can never move money without a policy `APPROVE` (or a recorded human approval) for that exact invoice.
- Every decision, with reasons, is written to an append-only audit log.
- Runs end to end against mock payment rails with synthetic data.
- Policy engine and the "no pay without approval" guarantee are unit-tested.

## Non-goals

- Real payment rails, real banking, real money.
- Trading, market data, general compliance/AML case management, ledger reconciliation.
- Production auth, multi-tenancy, scale.
- OCR of scanned documents (invoices are provided as text/JSON/PDF-text fixtures).

## Anti-goals (failure even if it "works")

- Any path where the LLM output alone triggers a payment.
- Policy rules living in the prompt instead of code.
- Audit log that can be edited or that omits blocked/escalated decisions.

## Constraints

- Python (>=3.9 per `pyproject.toml`; builder may raise the floor if ADK requires it).
- Google ADK as the agent framework, with `LiteLlm` for the model (per commented usage in `.env`).
- Model: Claude Sonnet 5.5 (`claude-sonnet-5-5`) via `ANTHROPIC_API_KEY` / `ANTHROPIC_API_BASE` in `.env`. `.env` is gitignored; never commit or print its values.
- Mock payment rails only.

## Approaches considered

1. **ADK agent + plain-Python policy engine (chosen).** Tools: `extract_invoice`, `check_policy`, `request_approval`, `pay`. `pay` refuses unless it receives a valid approval token from the policy engine (or recorded human approval) bound to that invoice. Trade-off: depends on ADK; best fit with the prepared `.env` and best demo.
2. Hand-rolled loop on the Anthropic SDK. Same trust logic, fewer dependencies, more control, but loses ADK scaffolding and ignores existing setup.
3. Multi-agent pipeline (extractor / fraud analyst / approver). More impressive-looking, more moving parts, and it weakens the clear "LLM cannot override policy" guarantee.

User picked approach 1 (decided).

## Design (decided parts)

**Flow:** invoice in -> `extract_invoice` (LLM-assisted structured extraction) -> `check_policy` (deterministic) -> decision:
- `APPROVE`: policy engine issues an approval token (bound to invoice id, amount, payee, bank account); agent calls `pay`.
- `ESCALATE`: agent calls `request_approval`; a human approves/rejects (CLI prompt is sufficient); an approval records a token the same way.
- `BLOCK`: no payment; reason logged.

**Policy engine (plain Python, no LLM):** rules such as per-payment limit, vendor allowlist, duplicate invoice detection (same vendor/number/amount), changed bank details versus vendor record, amount mismatch versus purchase order if provided. Each rule returns a verdict and reason; the overall decision is the most severe verdict (BLOCK > ESCALATE > APPROVE).

**`pay` guard:** verifies token validity, that it matches the exact payment being made, and that it is unused. Otherwise refuses and logs the refusal.

**Mock rails:** in-memory/file-backed ledger that records payments and balances.

**Audit log:** append-only (JSONL), one entry per tool call/decision with timestamp, invoice id, inputs, verdict, reasons. Hash-chaining entries is encouraged so tampering is detectable.

**Demo data:** synthetic vendors and invoices covering: clean invoice, over-limit invoice, duplicate, changed bank details, unknown vendor.

## Rule verdicts (my call)

| Condition | Verdict |
|---|---|
| Amount over per-payment limit | ESCALATE |
| Vendor not in allowlist / unknown | BLOCK |
| Bank details differ from vendor record | BLOCK |
| Exact duplicate (same vendor, number, amount) | BLOCK |
| Same vendor + number, different amount | BLOCK |
| Same vendor + amount, different number | ESCALATE |
| Amount mismatch vs purchase order | ESCALATE |
| Extracted fields not found verbatim in source | BLOCK |

Overall decision = most severe verdict. Each fixture's expected outcome follows from this table and is asserted in tests.

## Trust-boundary and runtime calls (my call)

- **BLOCK is final.** Humans can approve or reject ESCALATE only. A rejected ESCALATE ends as `REJECTED` (no payment). No override flow for BLOCK.
- **Extraction is cross-checked deterministically.** After `extract_invoice`, code verifies that amount, payee, and bank account appear verbatim in the raw invoice text; mismatch means BLOCK. The policy engine never trusts LLM output unchecked.
- **Vendor master is a static fixture.** A legitimate bank-detail change is out of scope; it is BLOCKed.
- **Approval runs in one process.** `request_approval` blocks on a CLI prompt; after approval the agent may call `pay` in the same run.
- **Demo state resets each run** (ledger, used tokens, paid-invoice history) so the demo is repeatable. Persistence is optional.

## Left to the builder

- Package/layout, exact ADK wiring, invoice input format, rule thresholds and vendor-record schema, token format, how to present the demo (CLI vs small UI), test structure.

## Open calls I made (check these)

- Escalation approval is a CLI prompt, not a UI.
- Invoices are text/JSON fixtures, no OCR.
- Audit log is JSONL with hash-chaining as a nice-to-have.
