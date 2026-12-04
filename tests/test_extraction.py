from decimal import Decimal
from pathlib import Path

import pytest

from safe_payments.extraction import find_extraction_problems
from safe_payments.models import Invoice

FIXTURE = Path(__file__).parent.parent / "data" / "invoices" / "01_clean.txt"


def _inv(raw_text, **kw):
    base = dict(
        invoice_number="INV-1001",
        vendor_name="Acme Supplies",
        amount=Decimal("1250.00"),
        currency="USD",
        bank_account="GB29NWBK60161331926819",
        po_number="PO-7001",
        raw_text=raw_text,
    )
    base.update(kw)
    return Invoice(**base)


def test_verified_invoice_has_no_problems():
    assert find_extraction_problems(_inv(FIXTURE.read_text())) == []


@pytest.mark.parametrize("amt", ["$1,250.00", "1250", "1,250.00 USD"])
def test_amount_formats_verify(amt):
    text = f"Acme Supplies INV-1001 GB29NWBK60161331926819 Total {amt}"
    assert find_extraction_problems(_inv(text)) == []


def test_amount_not_in_text_is_a_problem():
    problems = find_extraction_problems(_inv(FIXTURE.read_text(), amount=Decimal("9999.00")))
    assert len(problems) == 1 and "amount" in problems[0]


def test_amount_is_not_substring_matched():
    text = FIXTURE.read_text().replace("$1,250.00", "$12,500.00")
    problems = find_extraction_problems(_inv(text))
    assert any("amount" in p for p in problems)


def test_bank_account_not_in_text_is_a_problem():
    problems = find_extraction_problems(_inv(FIXTURE.read_text(), bank_account="GB00EVIL00000000000000"))
    assert len(problems) == 1 and "bank_account" in problems[0]


def test_invoice_number_not_in_text_is_a_problem():
    problems = find_extraction_problems(_inv(FIXTURE.read_text(), invoice_number="INV-9999"))
    assert len(problems) == 1 and "invoice_number" in problems[0]


def test_vendor_not_in_text_is_a_problem():
    problems = find_extraction_problems(_inv(FIXTURE.read_text(), vendor_name="Evil Corp"))
    assert len(problems) == 1 and "vendor" in problems[0]


def test_vendor_match_is_case_insensitive():
    assert find_extraction_problems(_inv(FIXTURE.read_text(), vendor_name="ACME supplies")) == []


def test_bank_account_with_spaces_in_source_verifies():
    text = "Acme Supplies INV-1001 $1,250.00 Bank: GB29 NWBK 6016 1331 9268 19"
    assert find_extraction_problems(_inv(text)) == []


def test_empty_fields_are_problems():
    problems = find_extraction_problems(
        _inv("anything 1250", invoice_number="", vendor_name="", bank_account="")
    )
    assert len(problems) == 3
