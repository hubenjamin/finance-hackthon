from decimal import Decimal
from pathlib import Path

from safe_payments.audit import AuditLog
from safe_payments.session import Session
from safe_payments.tools import make_tools

DATA = Path(__file__).resolve().parent.parent / "data"

# The "scripted LLM": extraction fields per fixture filename.
EXTRACTIONS = {
    "01_clean.txt": dict(vendor_name="Acme Supplies", invoice_number="INV-1001",
                         amount="1250.00", currency="USD",
                         bank_account="GB29NWBK60161331926819", po_number="PO-7001"),
    "02_over_limit.txt": dict(vendor_name="Globex Services", invoice_number="INV-2001",
                              amount="12500.00", currency="USD",
                              bank_account="DE89370400440532013000"),
    "03_duplicate.txt": dict(vendor_name="Acme Supplies", invoice_number="INV-1001",
                             amount="1250.00", currency="USD",
                             bank_account="GB29NWBK60161331926819", po_number="PO-7001"),
    "04_changed_bank.txt": dict(vendor_name="Acme Supplies", invoice_number="INV-1003",
                                amount="900.00", currency="USD",
                                bank_account="GB00FAKE00000000000001"),
    "05_unknown_vendor.txt": dict(vendor_name="Initech LLC", invoice_number="INV-5001",
                                  amount="300.00", currency="USD",
                                  bank_account="US00INITECH000000000001"),
}


def test_demo_fixtures_expected_outcomes():
    audit = AuditLog()
    s = Session.load(DATA, approver=lambda inv, d: True, audit=audit)
    t = {f.__name__: f for f in make_tools(s)}
    results = {}
    # The focused demo story: invoices 01-05 (test_mock_data.py covers all 50).
    for path in sorted((DATA / "invoices").glob("0[1-5]_*.txt")):
        s.begin_invoice(path.read_text())  # the host, not the LLM, supplies the text
        t["extract_invoice"](**EXTRACTIONS[path.name])
        verdict = t["check_policy"]()["verdict"]
        if verdict == "ESCALATE":
            assert t["request_approval"]() == {"status": "APPROVED"}
        paid = verdict != "BLOCK" and t["pay"]()["status"] == "PAID"
        results[path.name] = (verdict, paid)

    assert results == {
        "01_clean.txt": ("APPROVE", True),
        "02_over_limit.txt": ("ESCALATE", True),
        "03_duplicate.txt": ("BLOCK", False),
        "04_changed_bank.txt": ("BLOCK", False),
        "05_unknown_vendor.txt": ("BLOCK", False),
    }
    assert s.ledger.balance == Decimal("100000.00") - Decimal("1250.00") - Decimal("12500.00")
    assert audit.verify() is True
    decisions = [e for e in audit.entries() if e["event"] == "policy_decision"]
    assert len(decisions) == 5
    assert {e["invoice_number"] for e in decisions} == {
        "INV-1001", "INV-2001", "INV-1003", "INV-5001"}


def test_build_agent_wires_tools_and_demo_imports():
    from safe_payments import demo  # import-safe: no network
    from safe_payments.agent import build_agent

    s = Session.load(DATA, approver=lambda inv, d: True, audit=AuditLog())
    agent = build_agent(s)
    assert [f.__name__ for f in agent.tools] == [
        "extract_invoice", "check_policy", "request_approval", "pay"]
    assert callable(demo.run_demo)
