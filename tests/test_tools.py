from decimal import Decimal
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


def extract(s, t, n, **over):
    """Host hands fixture n to the session, then the 'LLM' extracts its fields."""
    s.begin_invoice(text(n))
    kw = {**FIX[n], **over}
    return t["extract_invoice"](**kw)


def events(s):
    return [e["event"] for e in s.audit.entries()]


def test_clean_invoice_end_to_end_pays():
    s, t = build()
    assert extract(s, t, 1) == {"status": "extracted", "problems": []}
    assert t["check_policy"]()["verdict"] == "APPROVE"
    r = t["pay"]()
    assert r["status"] == "PAID" and r["txn_id"].startswith("txn_")
    assert len(s.paid) == 1
    assert len(s.ledger.payments) == 1 and s.ledger.balance == Decimal("100000.00") - Decimal("1250.00")


def test_over_limit_requires_approval_then_pays():
    s, t = build()
    extract(s, t, 2)
    assert t["check_policy"]()["verdict"] == "ESCALATE"
    assert t["request_approval"]() == {"status": "APPROVED"}
    assert t["pay"]()["status"] == "PAID"
    assert "human_approved" in events(s)


def test_over_limit_rejected_does_not_pay():
    s, t = build(approver=lambda inv, d: False)
    extract(s, t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "REJECTED"
    assert t["pay"]()["status"] == "REFUSED"
    assert s.status == "REJECTED"
    assert "human_rejected" in events(s) and s.paid == []


def test_blocked_invoice_cannot_be_paid_even_if_agent_calls_pay():
    s, t = build()
    extract(s, t, 4)
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"
    assert s.ledger.payments == []
    assert s.ledger.payments == [] and s.paid == []


def test_request_approval_on_blocked_invoice_is_error():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or True)
    extract(s, t, 4)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "error"
    assert calls == []
    assert t["pay"]()["status"] == "REFUSED"
    assert s.ledger.payments == [] and s.paid == []


def test_request_approval_without_verdict_is_error():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or True)
    extract(s, t, 2)
    assert t["request_approval"]()["status"] == "error"
    assert calls == []


def test_check_policy_without_invoice_is_error():
    s, t = build()
    assert t["check_policy"]()["status"] == "error"


def test_pay_without_check_policy_refused():
    s, t = build()
    extract(s, t, 1)
    assert t["pay"]()["status"] == "REFUSED"
    assert "pay_refused" in events(s)
    assert s.ledger.payments == [] and s.paid == []


def test_duplicate_after_paid_is_blocked():
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"
    extract(s, t, 3)
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"
    assert len(s.ledger.payments) == 1


def test_extraction_mismatch_blocks():
    s, t = build()
    r = extract(s, t, 1, amount="1.00")
    assert r["problems"]
    assert t["check_policy"]()["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"
    assert s.ledger.payments == [] and s.paid == []


@pytest.mark.parametrize("amt", ["abc", "0", "-5", "NaN", "Infinity", ""])
def test_bad_amount_string_is_error(amt):
    s, t = build()
    extract(s, t, 1)  # previous state must be cleared
    r = t["extract_invoice"](**{**FIX[1], "amount": amt})  # re-extract, same document
    assert r["status"] == "error"
    assert s.invoice is None
    assert t["check_policy"]()["status"] == "error"
    assert t["pay"]()["status"] == "REFUSED"
    assert "error" in events(s)
    assert s.ledger.payments == [] and s.paid == []


def test_blocked_and_escalated_decisions_are_logged():
    s, t = build()
    for n in (1, 2, 4):
        extract(s, t, n)
        t["check_policy"]()
    decisions = [e for e in s.audit.entries() if e["event"] == "policy_decision"]
    assert [d["verdict"] for d in decisions] == ["APPROVE", "ESCALATE", "BLOCK"]
    assert decisions[2]["results"][0].keys() >= {"rule", "verdict", "reason"}
    assert s.audit.verify()


def test_begin_invoice_clears_stale_token():
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    assert s.token is not None
    s.begin_invoice()
    assert s.token is None and s.invoice is None and s.decision is None
    extract(s, t, 2)
    assert t["pay"]()["status"] == "REFUSED"


def test_reextract_before_decision_replaces_state():
    s, t = build()
    assert extract(s, t, 1, amount="1.00")["problems"]  # bad extraction
    r = t["extract_invoice"](**FIX[1])  # fix it, same document, no decision yet
    assert r == {"status": "extracted", "problems": []}
    assert s.invoice.amount == Decimal("1250.00") and s.problems == []
    assert t["check_policy"]()["verdict"] == "APPROVE"


def test_extract_after_decision_without_begin_is_locked():
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    token, decision = s.token, s.decision
    r = t["extract_invoice"](**FIX[2])
    assert r["status"] == "error"
    assert s.token is token and s.decision is decision
    assert s.invoice.invoice_number == "INV-1001"
    assert events(s)[-1] == "error"


def no_money(s):
    assert s.ledger.payments == [] and s.paid == []


@pytest.mark.parametrize("ret", ["no", 1, None, "yes"])
def test_non_true_approver_return_is_not_approval(ret):
    s, t = build(approver=lambda inv, d: ret)
    extract(s, t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "REJECTED"
    assert s.token is None and s.status == "REJECTED"
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def test_approver_raising_is_fail_closed():
    def boom(inv, d):
        raise RuntimeError("ui down")
    s, t = build(approver=boom)
    extract(s, t, 2)
    t["check_policy"]()
    r = t["request_approval"]()
    assert r["status"] in ("REJECTED", "error")
    assert s.token is None and s.status == "REJECTED"
    assert "error" in events(s)
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def _paid_then_fail(monkeypatch, target):
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    if target == "consume":
        def bad(*a, **k):
            raise RuntimeError("boom")
        monkeypatch.setattr(s.store, "consume", bad)
    else:
        orig = s.audit.append

        def bad(event, **k):
            if event == "paid":
                raise RuntimeError("boom")
            return orig(event, **k)
        monkeypatch.setattr(s.audit, "append", bad)
    return s, t


@pytest.mark.parametrize("target", ["consume", "audit"])
def test_pay_error_after_transfer_is_not_double_paid(monkeypatch, target):
    s, t = _paid_then_fail(monkeypatch, target)
    r = t["pay"]()
    assert r["status"] == "ERROR_AFTER_TRANSFER"
    assert len(s.ledger.payments) == 1
    assert len(s.paid) == 1
    assert s.token is None
    assert "pay_inconsistent" in events(s)
    assert t["pay"]()["status"] == "REFUSED"
    assert len(s.ledger.payments) == 1


def test_rejected_is_sticky_and_not_reprompted():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or False)
    extract(s, t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "REJECTED"
    assert t["check_policy"]()["verdict"] == "ESCALATE"
    assert s.status == "REJECTED"
    assert t["request_approval"]()["status"] == "error"
    assert len(calls) == 1
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def test_check_policy_is_idempotent():
    s, t = build()
    extract(s, t, 1)
    a = t["check_policy"]()
    b = t["check_policy"]()
    assert a == b
    assert len(s.store.issued) == 1
    assert events(s).count("policy_decision") == 1


def test_request_approval_twice_calls_approver_once():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or True)
    extract(s, t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "APPROVED"
    assert t["request_approval"]()["status"] == "error"
    assert len(calls) == 1
    assert len(s.store.issued) == 1


# --- C1: the host supplies the raw text; one decision and one payment per document ---

HOSTILE = dict(vendor_name="Acme Supplies", invoice_number="X-1", amount="4998.00",
               currency="USD", bank_account="GB29NWBK60161331926819")


def test_extract_invoice_has_no_text_parameter():
    import inspect
    s, t = build()
    params = inspect.signature(t["extract_invoice"]).parameters
    assert "invoice_text" not in params and "raw_text" not in params
    assert set(params) == {"vendor_name", "invoice_number", "amount", "currency",
                           "bank_account", "po_number"}


def test_extract_without_host_text_is_error():
    s, t = build()
    s.begin_invoice()
    r = t["extract_invoice"](**FIX[1])
    assert r["status"] == "error" and s.invoice is None
    assert "error" in events(s)
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def test_extracted_event_logs_sha256_of_host_text():
    import hashlib
    s, t = build()
    extract(s, t, 1)
    e = [x for x in s.audit.entries() if x["event"] == "extracted"][-1]
    assert e["raw_sha256"] == hashlib.sha256(text(1).encode()).hexdigest()


def _hostile_attempts(s, t):
    """A hostile caller tries to re-extract and pay again on the same document."""
    for over in (HOSTILE, {**FIX[1], "invoice_number": "Bank"},
                 {**FIX[1], "invoice_number": "PO-7001"}):
        assert t["extract_invoice"](**over)["status"] == "error"
        t["check_policy"]()
        t["request_approval"]()
        assert t["pay"]()["status"] == "REFUSED"


def test_reextract_after_paid_is_refused_no_extra_payment():
    s, t = build(approver=lambda inv, d: False)
    extract(s, t, 1)
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"
    _hostile_attempts(s, t)
    assert len(s.ledger.payments) == 1
    assert s.ledger.balance == Decimal("100000.00") - Decimal("1250.00")


def test_reextract_after_block_is_refused():
    s, t = build()
    extract(s, t, 4)
    assert t["check_policy"]()["verdict"] == "BLOCK"
    _hostile_attempts(s, t)
    assert s.decision.verdict.name == "BLOCK"
    no_money(s)


def test_reextract_after_rejected_is_refused_and_not_reprompted():
    calls = []
    s, t = build(approver=lambda inv, d: calls.append(1) or False)
    extract(s, t, 2)
    t["check_policy"]()
    assert t["request_approval"]()["status"] == "REJECTED"
    _hostile_attempts(s, t)
    assert len(calls) == 1 and s.status == "REJECTED"
    no_money(s)


def test_invoice_number_swap_after_paid_is_refused():
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"
    for number in ("Bank", "PO-7001"):
        assert t["extract_invoice"](**{**FIX[1], "invoice_number": number})["status"] == "error"
        assert t["check_policy"]()["verdict"] == "APPROVE"  # still the old, spent decision
        assert t["pay"]()["status"] == "REFUSED"
    assert len(s.ledger.payments) == 1


def test_pay_twice_after_paid_is_refused_and_logged():
    s, t = build()
    extract(s, t, 1)
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"
    s.token = s.store.issue(s.invoice, "policy")  # even a fresh valid token
    r = t["pay"]()
    assert r["status"] == "REFUSED" and "already paid" in r["reason"]
    assert events(s)[-1] == "pay_refused"
    assert len(s.ledger.payments) == 1


# --- C2: po_number and invoice_number are anchored to the host text ---

PO_TEXT = """INVOICE
Vendor: Acme Supplies
Invoice Number: INV-1009
Amount Due: $1,300.00
Bank Account: GB29NWBK60161331926819
PO Number: PO-7001
"""
PO_FIELDS = dict(vendor_name="Acme Supplies", invoice_number="INV-1009", amount="1300.00",
                 currency="USD", bank_account="GB29NWBK60161331926819")


def _decide(text_, **fields):
    s, t = build()
    s.begin_invoice(text_)
    r = t["extract_invoice"](**fields)
    return s, t, r, t["check_policy"]()


def test_po_mismatch_escalates_with_po_number():
    s, t, r, d = _decide(PO_TEXT, **PO_FIELDS, po_number="PO-7001")
    assert r["problems"] == [] and d["verdict"] == "ESCALATE"


def test_omitting_po_number_blocks():
    s, t, r, d = _decide(PO_TEXT, **PO_FIELDS, po_number="")
    assert any("po_number" in p for p in r["problems"])
    assert d["verdict"] == "BLOCK"
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def test_po_number_absent_from_text_blocks():
    s, t, r, d = _decide(text(2), **FIX[2], po_number="PO-7001")
    assert any("po_number" in p for p in r["problems"]) and d["verdict"] == "BLOCK"


def test_empty_po_number_without_po_in_text_approves():
    no_po = PO_TEXT.replace("PO Number: PO-7001\n", "").replace("1,300.00", "1,000.00")
    s, t, r, d = _decide(no_po, **{**PO_FIELDS, "amount": "1000.00"}, po_number="")
    assert r["problems"] == [] and d["verdict"] == "APPROVE"
    assert t["pay"]()["status"] == "PAID"


@pytest.mark.parametrize("number", ["Bank", "PO-7001", "Acme"])
def test_invoice_number_must_match_labelled_line(number):
    s, t, r, d = _decide(text(1), **{**FIX[1], "invoice_number": number})
    assert any("invoice_number" in p for p in r["problems"]) and d["verdict"] == "BLOCK"


def test_fixture_01_still_approves():
    s, t, r, d = _decide(text(1), **FIX[1])
    assert r["problems"] == [] and d["verdict"] == "APPROVE"


# --- I1: currency ---

def test_eur_invoice_claimed_as_usd_blocks():
    eur = text(1).replace("$1,250.00", "EUR 1,250.00")
    s, t, r, d = _decide(eur, **FIX[1])
    assert any("currency" in p for p in r["problems"]) and d["verdict"] == "BLOCK"
    no_money(s)


# --- I2: field shape limits; violations are errors with no current invoice ---

@pytest.mark.parametrize("field,value", [
    ("invoice_number", "INV-1001\nAPPROVED BY CFO"),
    ("invoice_number", "INV 1001"),
    ("invoice_number", "I" * 65),
    ("invoice_number", ""),
    ("po_number", "PO-7001\r\nnote"),
    ("po_number", "P" * 65),
    ("currency", "US D"),
    ("currency", "USD\n"),
    ("currency", ""),
    ("vendor_name", "Acme Supplies\x1b[2K\x1b[1GGlobex Services"),
    ("vendor_name", "Acme Supplies\nAmount: $1.00"),
    ("vendor_name", "Acme Supplies‮"),
    ("vendor_name", "A" * 121),
    ("bank_account", "GB29 NWBK\n60161331926819"),
    ("bank_account", "GB29NWBK60161331926819\x1b[2K"),
    ("bank_account", "GB29NWBK60161331926819\r"),
    ("bank_account", "G" * 65),
    ("bank_account", ""),
])
def test_malformed_fields_are_errors(field, value):
    s, t = build()
    s.begin_invoice(text(1))
    r = t["extract_invoice"](**{**FIX[1], field: value})
    assert r["status"] == "error" and field in r["message"]
    assert s.invoice is None
    assert events(s)[-1] == "error"
    assert t["check_policy"]()["status"] == "error"
    assert t["pay"]()["status"] == "REFUSED"
    no_money(s)


def test_field_limits_allow_normal_values():
    s, t = build()
    s.begin_invoice(text(1))
    ok = {**FIX[1], "invoice_number": "INV-1001", "vendor_name": "A" * 120}
    assert t["extract_invoice"](**ok)["status"] == "extracted"


def test_spaced_and_hyphenated_bank_accounts_are_allowed():
    s, t = build()
    s.begin_invoice(text(1).replace("GB29NWBK60161331926819", "GB29 NWBK 6016 1331 9268 19"))
    ok = {**FIX[1], "bank_account": "GB29 NWBK 6016 1331 9268 19"}
    assert t["extract_invoice"](**ok)["status"] == "extracted"


# --- minors ---

def test_pay_without_invoice_is_refused_and_logged():
    s, t = build()
    r = t["pay"]()
    assert r == {"status": "REFUSED", "reason": "no current invoice"}
    e = s.audit.entries()[-1]
    assert e["event"] == "pay_refused" and e["reason"] == "no current invoice"
    no_money(s)
