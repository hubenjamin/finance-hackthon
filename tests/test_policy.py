from dataclasses import replace
from decimal import Decimal

from safe_payments.models import Invoice, Vendor, Verdict
from safe_payments.policy import check_policy

ACCT = "GB29NWBK60161331926819"
VENDORS = {"acme supplies": Vendor(name="Acme Supplies", bank_account=ACCT)}
POS = {"PO-7001": Decimal("1250.00")}
INV = Invoice("INV-1001", "Acme Supplies", Decimal("1250.00"), "USD", ACCT, "PO-7001", "raw")


def _check(inv=INV, paid=(), problems=(), vendors=VENDORS, pos=POS, **kw):
    return check_policy(inv, vendors, pos, paid, problems, **kw)


def _rules(d):
    return {r.rule for r in d.results}


def test_clean_invoice_approves():
    d = _check()
    assert d.verdict == Verdict.APPROVE and d.results == ()


def test_over_limit_escalates():
    inv = replace(INV, amount=Decimal("12500.00"), po_number=None)
    d = _check(inv)
    assert d.verdict == Verdict.ESCALATE and "over_limit" in _rules(d)


def test_unknown_vendor_blocks():
    d = _check(replace(INV, vendor_name="Evil Corp"))
    assert d.verdict == Verdict.BLOCK and "unknown_vendor" in _rules(d)


def test_changed_bank_details_block():
    d = _check(replace(INV, bank_account="GB00EVIL0000000000"))
    assert d.verdict == Verdict.BLOCK and "bank_details" in _rules(d)


def test_exact_duplicate_blocks():
    d = _check(paid=[INV])
    assert d.verdict == Verdict.BLOCK and "duplicate" in _rules(d)


def test_same_number_different_amount_blocks():
    d = _check(paid=[replace(INV, amount=Decimal("999.00"))])
    assert d.verdict == Verdict.BLOCK and "amount_conflict" in _rules(d)


def test_same_amount_different_number_escalates():
    d = _check(paid=[replace(INV, invoice_number="INV-0999")])
    assert d.verdict == Verdict.ESCALATE and "similar_amount" in _rules(d)


def test_po_mismatch_escalates():
    d = _check(pos={"PO-7001": Decimal("1000.00")})
    assert d.verdict == Verdict.ESCALATE and "po_mismatch" in _rules(d)


def test_unknown_po_escalates():
    d = _check(pos={})
    assert d.verdict == Verdict.ESCALATE and "po_mismatch" in _rules(d)


def test_extraction_problems_block():
    d = _check(problems=["amount not found in text"])
    assert d.verdict == Verdict.BLOCK and "extraction" in _rules(d)


def test_most_severe_wins():
    d = _check(replace(INV, amount=Decimal("12500.00"), bank_account="GB00EVIL", po_number=None))
    assert d.verdict == Verdict.BLOCK
    assert {"over_limit", "bank_details"} <= _rules(d)


def test_vendor_name_matching_ignores_case_and_whitespace():
    assert _check(replace(INV, vendor_name="  ACME   supplies ")).verdict == Verdict.APPROVE


def test_duplicate_vendor_name_normalized():
    d = _check(paid=[replace(INV, vendor_name="ACME  SUPPLIES")])
    assert d.verdict == Verdict.BLOCK and "duplicate" in _rules(d)


def test_bank_compare_ignores_spaces_and_case():
    inv = replace(INV, bank_account="gb29 nwbk 6016 1331 9268 19")
    assert _check(inv).verdict == Verdict.APPROVE


def test_decimal_scale_ignored_for_duplicate():
    d = _check(paid=[replace(INV, amount=Decimal("1250.0"))])
    assert "duplicate" in _rules(d)


def test_unknown_vendor_does_not_crash_and_duplicates_still_run():
    inv = replace(INV, vendor_name="Evil Corp")
    d = _check(inv, paid=[inv])
    assert {"unknown_vendor", "duplicate"} <= _rules(d)
    assert "bank_details" not in _rules(d)


def test_amount_exactly_at_limit_approves():
    inv = replace(INV, amount=Decimal("5000.00"), po_number=None)
    assert _check(inv).verdict == Verdict.APPROVE
