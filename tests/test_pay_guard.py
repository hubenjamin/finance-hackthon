import dataclasses
from decimal import Decimal

import pytest

from safe_payments.audit import AuditLog
from safe_payments.models import ApprovalToken, Invoice, PaymentRefused
from safe_payments.rails import MockLedger
from safe_payments.session import guarded_pay
from safe_payments.tokens import TokenStore


def inv(**kw):
    base = dict(invoice_number="INV-1", vendor_name="Acme Corp", amount=Decimal("100.00"),
                currency="USD", bank_account="GB29NWBK60161331926819",
                po_number=None, raw_text="")
    base.update(kw)
    return Invoice(**base)


@pytest.fixture
def env():
    return TokenStore(), MockLedger(Decimal("1000.00")), AuditLog()


def events(a):
    return [e["event"] for e in a.entries()]


def test_valid_token_pays_once(env):
    s, l, a = env
    i = inv()
    txn = guarded_pay(i, s.issue(i, "policy"), s, l, a)
    assert txn and l.balance == Decimal("900.00") and "paid" in events(a)
    assert len(l.payments) == 1


def test_token_cannot_be_replayed(env):
    s, l, a = env
    i = inv()
    t = s.issue(i, "policy")
    guarded_pay(i, t, s, l, a)
    with pytest.raises(PaymentRefused):
        guarded_pay(i, t, s, l, a)
    assert l.balance == Decimal("900.00") and "pay_refused" in events(a)


@pytest.mark.parametrize("change", [
    dict(amount=Decimal("99.00")), dict(bank_account="GB00EVIL"), dict(vendor_name="Evil Inc"),
])
def test_token_bound(env, change):
    s, l, a = env
    i = inv()
    t = s.issue(i, "policy")
    with pytest.raises(PaymentRefused):
        guarded_pay(dataclasses.replace(i, **change), t, s, l, a)
    assert l.balance == Decimal("1000.00")
    guarded_pay(i, t, s, l, a)  # valid token not burned
    assert l.balance == Decimal("900.00")


def test_forged_token_refused(env):
    s, l, a = env
    i = inv()
    forged = ApprovalToken("f" * 32, i.invoice_number, i.vendor_name, i.bank_account, i.amount, "human")
    with pytest.raises(PaymentRefused):
        guarded_pay(i, forged, s, l, a)
    assert l.balance == Decimal("1000.00")


def test_none_token_refused(env):
    s, l, a = env
    with pytest.raises(PaymentRefused):
        guarded_pay(inv(), None, s, l, a)
    assert l.balance == Decimal("1000.00")
    e = [x for x in a.entries() if x["event"] == "pay_refused"]
    assert e and e[0]["reason"]


def test_insufficient_balance_refused_and_token_not_burned(env):
    s, _, a = env
    l = MockLedger(Decimal("50.00"))
    i = inv()
    t = s.issue(i, "policy")
    with pytest.raises(PaymentRefused):
        guarded_pay(i, t, s, l, a)
    assert l.balance == Decimal("50.00") and "pay_refused" in events(a)
    l2 = MockLedger(Decimal("500.00"))
    guarded_pay(i, t, s, l2, a)  # token still usable
    assert l2.balance == Decimal("400.00")


def test_non_positive_amount_refused():
    l = MockLedger()
    for amt in (Decimal("0"), Decimal("-5")):
        with pytest.raises(PaymentRefused):
            l.transfer("X", amt, "INV-1")
    assert l.balance == Decimal("100000.00")
