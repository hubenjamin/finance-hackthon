from pathlib import Path

import pytest

from safe_payments.audit import AuditLog
from safe_payments.session import Session
from safe_payments.tools import make_tools

DATA = Path(__file__).resolve().parent.parent / "data"


def build(approver=lambda inv, d: True):
    s = Session.load(DATA, approver=approver, audit=AuditLog())
    t = {f.__name__: f for f in make_tools(s)}
    return s, t


def text(n):
    return next((DATA / "invoices").glob(f"{n:02d}_*.txt")).read_text()


FIX = {
    1: dict(vendor_name="Acme Supplies", invoice_number="INV-1001", amount="1250.00",
            currency="USD", bank_account="GB29NWBK60161331926819", po_number="PO-7001"),
    2: dict(vendor_name="Globex Services", invoice_number="INV-2001", amount="12500.00",
            currency="USD", bank_account="DE89370400440532013000"),
    3: dict(vendor_name="Acme Supplies", invoice_number="INV-1001", amount="1250.00",
            currency="USD", bank_account="GB29NWBK60161331926819", po_number="PO-7001"),
    4: dict(vendor_name="Acme Supplies", invoice_number="INV-1003", amount="900.00",
            currency="USD", bank_account="GB00FAKE00000000000001"),
}


def extract(t, n, **over):
    kw = {**FIX[n], **over}
    return t["extract_invoice"](invoice_text=text(n), **kw)


def events(s):
    return [e["event"] for e in s.audit.entries()]


def test_clean_invoice_end_to_end_pays():
    s, t = build()
    assert extract(t, 1) == {"status": "extracted", "problems": []}
    assert t["check_policy"]()["verdict"] == "APPROVE"
    r = t["pay"]()
    assert r["status"] == "PAID" and r["txn_id"].startswith("txn_")
    assert len(s.paid) == 1


def test_over_limit_requires_approval_then_pays():
    s, t = build()
    extract(t, 2)
    assert t["check_policy"]()["verdict"] == "ESCALATE"
    assert t["request_approval"]() == {"status": "APPROVED"}
    assert t["pay"]()["status"] == "PAID"
    assert "human_approved" in events(s)


def test_over_limit_rejected_does_not_pay():
    s, t = build(approver=lambda inv, d: False)
    extract(t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "REJECTED"
    assert t["pay"]()["status"] == "REFUSED"
    assert s.status == "REJECTED"
    assert "human_rejected" in events(s) and s.paid == []


def test_blocked_invoice_cannot_be_paid_even_if_agent_calls_pay():
    s, t = build()
    extract(t, 4)
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"
    assert s.ledger.payments == []


def test_request_approval_on_blocked_invoice_is_error():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or True)
    extract(t, 4)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "error"
    assert calls == []
    assert t["pay"]()["status"] == "REFUSED"


def test_request_approval_without_verdict_is_error():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or True)
    extract(t, 2)
    assert t["request_approval"]()["status"] == "error"
    assert calls == []


def test_check_policy_without_invoice_is_error():
    s, t = build()
    assert t["check_policy"]()["status"] == "error"


def test_pay_without_check_policy_refused():
    s, t = build()
    extract(t, 1)
    assert t["pay"]()["status"] == "REFUSED"
    assert "pay_refused" in events(s)


def test_duplicate_after_paid_is_blocked():
    s, t = build()
    extract(t, 1)
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"
    extract(t, 3)
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"


def test_extraction_mismatch_blocks():
    s, t = build()
    r = extract(t, 1, amount="1.00")
    assert r["problems"]
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"


@pytest.mark.parametrize("amt", ["abc", "0", "-5", "NaN", "Infinity", ""])
def test_bad_amount_string_is_error(amt):
    s, t = build()
    extract(t, 1)  # previous state must be cleared
    r = extract(t, 1, amount=amt)
    assert r["status"] == "error"
    assert s.invoice is None
    assert t["check_policy"]()["status"] == "error"
    assert t["pay"]()["status"] == "REFUSED"
    assert "error" in events(s)


def test_blocked_and_escalated_decisions_are_logged():
    s, t = build()
    for n in (1, 2, 4):
        s.begin_invoice()
        extract(t, n)
        t["check_policy"]()
    decisions = [e for e in s.audit.entries() if e["event"] == "policy_decision"]
    assert [d["verdict"] for d in decisions] == ["APPROVE", "ESCALATE", "BLOCK"]
    assert decisions[2]["results"][0].keys() >= {"rule", "verdict", "reason"}
    assert s.audit.verify()


def test_begin_invoice_clears_stale_token():
    s, t = build()
    extract(t, 1)
    t["check_policy"]()
    assert s.token is not None
    s.begin_invoice()
    assert s.token is None and s.invoice is None and s.decision is None
    extract(t, 2)
    assert t["pay"]()["status"] == "REFUSED"


def test_extract_clears_stale_token_without_begin():
    s, t = build()
    extract(t, 1)
    t["check_policy"]()
    extract(t, 2)
    assert s.token is None and s.decision is None
    assert t["pay"]()["status"] == "REFUSED"
