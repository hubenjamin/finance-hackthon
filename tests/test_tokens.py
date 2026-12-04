import dataclasses
from decimal import Decimal

import pytest

from safe_payments.models import ApprovalToken, Invoice, PaymentRefused
from safe_payments.tokens import TokenStore


def inv(**kw):
    base = dict(invoice_number="INV-1", vendor_name="Acme Corp", amount=Decimal("100.00"),
                currency="USD", bank_account="GB29 NWBK 6016 1331 9268 19",
                po_number=None, raw_text="")
    base.update(kw)
    return Invoice(**base)


def test_issue_and_consume():
    s = TokenStore()
    i = inv()
    t = s.issue(i, "policy")
    s.consume(t, i)
    with pytest.raises(PaymentRefused):
        s.consume(t, i)


def test_normalized_payee_and_account_ok():
    s = TokenStore()
    t = s.issue(inv(), "policy")
    s.consume(t, inv(vendor_name="  acme   CORP ", bank_account="gb29nwbk60161331926819"))


@pytest.mark.parametrize("change", [
    dict(amount=Decimal("100.01")), dict(vendor_name="Evil Inc"),
    dict(bank_account="GB00 0000"), dict(invoice_number="INV-2"),
])
def test_binding(change):
    s = TokenStore()
    t = s.issue(inv(), "policy")
    with pytest.raises(PaymentRefused):
        s.consume(t, dataclasses.replace(inv(), **change))
    s.consume(t, inv())  # refused attempt did not burn the token


def test_forged_and_altered_tokens():
    s = TokenStore()
    i = inv()
    t = s.issue(i, "policy")
    with pytest.raises(PaymentRefused):
        s.consume(ApprovalToken("x" * 32, "INV-1", "Acme Corp", i.bank_account, i.amount, "policy"), i)
    with pytest.raises(PaymentRefused):
        s.consume(dataclasses.replace(t, amount=Decimal("1")), dataclasses.replace(i, amount=Decimal("1")))
    with pytest.raises(PaymentRefused):
        s.consume(dataclasses.replace(t, source="human"), i)
