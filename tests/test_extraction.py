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
        # The PO must be extracted iff the text references it.
        po_number="PO-7001" if "PO-7001" in raw_text else None,
        raw_text=raw_text,
    )
    base.update(kw)
    return Invoice(**base)


def test_verified_invoice_has_no_problems():
    assert find_extraction_problems(_inv(FIXTURE.read_text())) == []


@pytest.mark.parametrize("amt", ["$1,250.00", "1250", "1,250.00 USD"])
def test_amount_formats_verify(amt):
    text = f"Acme Supplies INV-1001 GB29NWBK60161331926819 Total {amt}\nCurrency: USD"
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
        _inv("anything $1250", invoice_number="", vendor_name="", bank_account="")
    )
    assert len(problems) == 3


def _problems(text, **kw):
    return find_extraction_problems(_inv(text, **kw))


def test_invoice_number_prefix_of_longer_id_is_a_problem():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819"
    assert any("invoice_number" in p for p in _problems(text, invoice_number="INV-100"))


def test_amount_not_verified_from_po_number():
    text = "Acme Supplies INV-1001 PO-7001 $1,250.00 GB29NWBK60161331926819"
    assert any("amount" in p for p in _problems(text, amount=Decimal("7001")))


def test_amount_not_verified_from_invoice_number():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819"
    assert any("amount" in p for p in _problems(text, amount=Decimal("1001")))


def test_amount_not_verified_from_date():
    text = "Acme Supplies INV-1001 2026-12-04 $1,250.00 GB29NWBK60161331926819"
    for amt in ("2026", "12", "4"):
        assert any("amount" in p for p in _problems(text, amount=Decimal(amt)))


def test_account_prefix_of_longer_account_is_a_problem():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK601613319268199"
    assert any("bank_account" in p for p in _problems(text))


def test_account_embedded_in_longer_run_is_a_problem():
    text = "Acme Supplies INV-1001 $1,250.00 XGB29NWBK60161331926819"
    assert any("bank_account" in p for p in _problems(text))


def test_account_case_insensitive():
    text = "Acme Supplies INV-1001 $1,250.00 gb29nwbk60161331926819"
    assert _problems(text) == []


def test_invoice_number_whitespace_stripped():
    assert _problems(FIXTURE.read_text(), invoice_number="  INV-1001 ") == []


@pytest.mark.parametrize("bad", ["1,2,5,0", "1,25,0", "-1250.00", "(1250.00)", "-$1,250.00"])
def test_malformed_or_negative_amount_does_not_verify(bad):
    text = f"Acme Supplies INV-1001 GB29NWBK60161331926819 Total {bad}"
    assert any("amount" in p for p in _problems(text))


# --- C2: PO references and labelled invoice numbers anchor the extraction ---

def test_po_in_text_but_po_number_omitted_is_a_problem():
    problems = _problems(FIXTURE.read_text(), po_number=None)
    assert len(problems) == 1 and "po_number" in problems[0]


def test_po_number_not_among_text_references_is_a_problem():
    problems = _problems(FIXTURE.read_text(), po_number="PO-7002")
    assert any("po_number" in p for p in problems)


def test_po_number_absent_from_text_is_a_problem():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819"
    assert any("po_number" in p for p in _problems(text, po_number="PO-7001"))


def test_no_po_in_text_and_no_po_number_is_fine():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819"
    assert _problems(text, po_number=None) == []


@pytest.mark.parametrize("line", ["Purchase Order: 4471", "PO Number: 4471"])
def test_labelled_po_line_is_a_reference(line):
    text = f"Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819\n{line}\n"
    assert any("po_number" in p for p in _problems(text, po_number=None))
    assert _problems(text, po_number="4471") == []


def test_po_box_is_not_a_po_reference():
    text = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819\nPO Box 12, Springfield"
    assert _problems(text, po_number=None) == []


_BASE_LINE = "Acme Supplies INV-1001 $1,250.00 GB29NWBK60161331926819"


@pytest.mark.parametrize("line,po", [
    ("ref po-7001", "po-7001"),               # lowercase, not at line start
    ("Ref PO#7001", "PO#7001"),               # '#' form mid-line
    ("P.O. Number: 7001", "7001"),            # dotted abbreviation
    ("Purchase Order 7001", "7001"),          # no colon
    ("see purchase order: 7001 above", "7001"),  # mid-line, lowercase
])
def test_po_reference_formats_must_be_extracted(line, po):
    text = f"{_BASE_LINE}\n{line}\n"
    assert any("po_number" in p for p in _problems(text, po_number=None))
    assert _problems(text, po_number=po) == []


@pytest.mark.parametrize("line", ["PO Box 12, Springfield", "P.O. Box 12", "p.o. box 9"])
def test_po_box_variants_are_not_po_references(line):
    assert _problems(f"{_BASE_LINE}\n{line}\n", po_number=None) == []


@pytest.mark.parametrize("label", ["Invoice Number:", "Invoice No:", "invoice #:", "INVOICE:"])
def test_labelled_invoice_number_anchors(label):
    text = f"{label} INV-1001\nAcme Supplies $1,250.00 GB29NWBK60161331926819 Bank ref"
    assert _problems(text, po_number=None) == []
    assert any("invoice_number" in p for p in _problems(text, po_number=None,
                                                        invoice_number="Bank"))


def test_labelled_invoice_number_normalized():
    assert _problems(FIXTURE.read_text(), invoice_number="inv-1001") == []


@pytest.mark.parametrize("number", ["Bank", "PO-7001", "Acme"])
def test_other_token_is_not_the_labelled_invoice_number(number):
    assert any("invoice_number" in p for p in _problems(FIXTURE.read_text(),
                                                        invoice_number=number))


# --- I1: only USD, and the currency must be determined from the text ---

BASE = "Acme Supplies INV-1001 GB29NWBK60161331926819 Total "


@pytest.mark.parametrize("text,currency", [
    (BASE + "1,250.00 EUR", "USD"),      # EUR text, USD claimed
    (BASE + "€1,250.00", "USD"),    # euro sign, USD claimed
    (BASE + "£1,250.00", "GBP"),    # consistent but not USD
    (BASE + "1,250.00 EUR", "EUR"),      # consistent but not USD
    (BASE + "1250.00", "USD"),           # undetermined
    (BASE + "$1,250.00 or 1,250.00 EUR", "USD"),  # mixed
    (BASE + "$1,250.00", "EUR"),         # USD text, EUR claimed
])
def test_currency_problems(text, currency):
    problems = _problems(text, currency=currency)
    assert len(problems) == 1 and "currency" in problems[0]


@pytest.mark.parametrize("text", [BASE + "$1,250.00", BASE + "1,250.00 USD"])
def test_usd_verifies_case_insensitively(text):
    assert _problems(text, currency="usd") == []


def test_all_fixtures_detect_their_manifest_currency():
    import json
    from safe_payments.extraction import detect_currency
    manifest = json.loads((FIXTURE.parent.parent / "expected_outcomes.json").read_text())
    for entry in manifest:
        text = (FIXTURE.parent / entry["file"]).read_text()
        assert detect_currency(text) == entry["fields"]["currency"], entry["file"]
