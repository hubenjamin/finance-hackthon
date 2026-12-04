"""Agent-facing tools. These are the trust boundary: the LLM only supplies
extracted invoice values; policy, approval and payment act on session state."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Callable

from safe_payments.extraction import find_extraction_problems
from safe_payments.models import Invoice, PaymentRefused, Verdict
from safe_payments.policy import check_policy as run_policy
from safe_payments.session import Session, guarded_pay


def _parse_amount(amount: str) -> Decimal:
    try:
        value = Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"amount {amount!r} is not a number") from None
    if not value.is_finite() or value <= 0:
        raise ValueError(f"amount {amount!r} must be a finite positive number")
    return value


_CODE = re.compile(r"[A-Za-z0-9._/#-]{1,64}")
_ACCOUNT = re.compile(r"(?=.*[A-Za-z0-9])[A-Za-z0-9 -]{1,64}")


def _field_problem(vendor_name: str, invoice_number: str, currency: str,
                   po_number: str, bank_account: str) -> str | None:
    """Shape limits so values cannot carry extra lines or terminal control codes."""
    if not isinstance(bank_account, str) or _ACCOUNT.fullmatch(bank_account) is None:
        return ("bank_account must be 1-64 characters from A-Z a-z 0-9 space - "
                "on a single line")
    for name, value in (("invoice_number", invoice_number), ("currency", currency),
                        ("po_number", po_number)):
        if name == "po_number" and value == "":
            continue
        if not isinstance(value, str) or _CODE.fullmatch(value) is None:
            return (f"{name} must be 1-64 characters from A-Z a-z 0-9 . _ / # - "
                    f"on a single line")
    if (not isinstance(vendor_name, str) or len(vendor_name) > 120
            or any(unicodedata.category(c) in ("Cc", "Cf") for c in vendor_name)):
        return "vendor_name must be a single line of at most 120 characters " \
               "without control characters"
    return None


def make_tools(session: Session) -> list[Callable]:
    def _error(message: str) -> dict:
        inv = session.invoice
        session.audit.append("error", message=message,
                             invoice_number=inv.invoice_number if inv else None)
        return {"status": "error", "message": message}

    def _refuse(reason: str) -> dict:
        inv = session.invoice
        session.audit.append("pay_refused", reason=reason,
                             invoice_number=inv.invoice_number if inv else None)
        return {"status": "REFUSED", "reason": reason}

    def extract_invoice(
        vendor_name: str,
        invoice_number: str,
        amount: str,
        currency: str,
        bank_account: str,
        po_number: str = "",
    ) -> dict:
        """Record the fields extracted from the current invoice as the current invoice.

        The invoice text itself is supplied by the host; values are cross-checked
        against it. Once check_policy has decided, the document is locked and
        cannot be re-extracted.

        Args:
            vendor_name: Vendor name exactly as written on the invoice.
            invoice_number: Invoice number exactly as written.
            amount: Total amount due as a plain decimal string, e.g. "1250.00".
            currency: Currency code, e.g. "USD".
            bank_account: Bank account / IBAN exactly as written on the invoice.
            po_number: Purchase order number, or an empty string if none.

        Returns:
            A dict with status "extracted" and a list of extraction problems
            found by cross-checking against the text, or status "error".
        """
        raw_text = session.raw_text
        if not raw_text:
            return _error("no invoice text from the host; cannot extract")
        if session.decision is not None:  # locked until the host begins a new document
            return _error("this invoice already has a policy decision; "
                          "it cannot be re-extracted")
        # Re-extraction before any decision replaces the prior extraction state.
        session.invoice, session.problems = None, []
        session.token, session.status = None, None
        bad = _field_problem(vendor_name, invoice_number, currency, po_number, bank_account)
        if bad:
            session.audit.append("error", tool="extract_invoice", message=bad)
            return {"status": "error", "message": bad}
        try:
            value = _parse_amount(amount)
        except ValueError as e:
            session.audit.append("error", tool="extract_invoice", message=str(e),
                                 invoice_number=invoice_number)
            return {"status": "error", "message": str(e)}
        invoice = Invoice(
            invoice_number=invoice_number, vendor_name=vendor_name, amount=value,
            currency=currency, bank_account=bank_account,
            po_number=po_number if po_number else None, raw_text=raw_text,
        )
        session.invoice = invoice
        session.problems = list(find_extraction_problems(invoice))
        session.audit.append(
            "extracted", invoice_number=invoice_number, vendor_name=vendor_name,
            amount=value, currency=currency, bank_account=bank_account,
            po_number=invoice.po_number, problems=session.problems,
            raw_sha256=hashlib.sha256(raw_text.encode()).hexdigest())
        return {"status": "extracted", "problems": list(session.problems)}

    def check_policy() -> dict:
        """Run the deterministic payment policy on the current invoice.

        Takes no arguments. Returns verdict APPROVE, ESCALATE (needs human
        approval via request_approval) or BLOCK (final, cannot be paid), and
        the reasons.
        """
        invoice = session.invoice
        if invoice is None:
            return _error("no current invoice; call extract_invoice first")
        if session.decision is not None:  # idempotent: never re-decide or re-issue
            return {"verdict": session.decision.verdict.name,
                    "reasons": [r.reason for r in session.decision.results]}
        decision = run_policy(invoice, session.vendors, session.purchase_orders,
                              session.paid, session.problems, session.limit)
        session.decision = decision
        session.audit.append(
            "policy_decision", invoice_number=invoice.invoice_number,
            verdict=decision.verdict.name,
            results=[{"rule": r.rule, "verdict": r.verdict.name, "reason": r.reason}
                     for r in decision.results])
        if decision.verdict == Verdict.APPROVE:
            session.token = session.store.issue(invoice, "policy")
        return {"verdict": decision.verdict.name,
                "reasons": [r.reason for r in decision.results]}

    def request_approval() -> dict:
        """Ask a human to approve the current invoice after an ESCALATE verdict.

        Takes no arguments. Only valid when check_policy returned ESCALATE;
        BLOCK is final. Returns status APPROVED or REJECTED, or an error.
        """
        invoice, decision = session.invoice, session.decision
        if invoice is None or decision is None:
            return _error("no policy decision; call check_policy first")
        if decision.verdict != Verdict.ESCALATE:
            return _error(f"approval not available for verdict {decision.verdict.name}")
        if session.status is not None or session.token is not None:
            return _error("approval already decided for this invoice")
        try:
            approved = session.approver(invoice, decision) is True
        except Exception as e:  # fail closed
            session.token = None
            session.status = "REJECTED"
            session.audit.append("error", tool="request_approval",
                                 invoice_number=invoice.invoice_number,
                                 message=f"approver failed: {e}")
            return {"status": "REJECTED", "message": "approval could not be obtained"}
        if approved:
            session.token = session.store.issue(invoice, "human")
            session.status = "APPROVED"
            session.audit.append("human_approved", invoice_number=invoice.invoice_number)
            return {"status": "APPROVED"}
        session.token = None
        session.status = "REJECTED"
        session.audit.append("human_rejected", invoice_number=invoice.invoice_number)
        return {"status": "REJECTED"}

    def pay() -> dict:
        """Pay the current invoice. Takes no arguments.

        Succeeds only with a valid approval token for exactly this invoice.
        Returns status PAID with txn_id, or REFUSED with a reason.
        """
        invoice = session.invoice
        if invoice is None:
            return _refuse("no current invoice")
        if session.status == "PAID":  # at most one payment per document
            return _refuse("this invoice was already paid")
        before = len(session.ledger.payments)
        try:
            txn = guarded_pay(invoice, session.token, session.store,
                              session.ledger, session.audit)
        except PaymentRefused as e:
            return {"status": "REFUSED", "reason": str(e)}
        except Exception as e:  # never raise to the LLM
            session.token = None  # never allow a retry with this token
            moved = any(p["invoice_number"] == invoice.invoice_number
                        for p in session.ledger.payments[before:])
            if moved:
                session.paid.append(invoice)
                session.status = "PAID"
                try:
                    session.audit.append("pay_inconsistent",
                                         invoice_number=invoice.invoice_number,
                                         error=str(e))
                except Exception:
                    pass
                return {"status": "ERROR_AFTER_TRANSFER",
                        "reason": "transfer succeeded but bookkeeping failed; do not retry"}
            try:
                session.audit.append("pay_refused", invoice_number=invoice.invoice_number,
                                     reason=f"unexpected error: {e}")
            except Exception:
                pass
            return {"status": "REFUSED", "reason": "unexpected error"}
        session.paid.append(invoice)
        session.token = None
        session.status = "PAID"
        return {"status": "PAID", "txn_id": txn}

    return [extract_invoice, check_policy, request_approval, pay]
