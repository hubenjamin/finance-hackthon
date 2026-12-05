import importlib.util
import json
import re
from decimal import Decimal
from pathlib import Path

from safe_payments.audit import AuditLog
from safe_payments.session import Session
from safe_payments.tools import make_tools

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
LEDGER = Decimal("100000.00")


def _load_generator():
    spec = importlib.util.spec_from_file_location(
        "generate_mock_data", ROOT / "scripts" / "generate_mock_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_generator()
MANIFEST = json.loads((DATA / "expected_outcomes.json").read_text())


def test_generator_output_matches_committed_data():
    files = GEN.build()
    assert files == GEN.build()  # deterministic
    for rel, content in files.items():
        assert (DATA / rel).read_text() == content, rel
    assert not any(re.match(r"invoices/0[1-5]_", rel) for rel in files)


def test_data_counts():
    names = sorted(p.name for p in (DATA / "invoices").glob("*.txt"))
    assert len(names) == 50
    assert [e["file"] for e in MANIFEST] == names
    assert len(json.loads((DATA / "vendors.json").read_text())) == 10
    assert 10 <= len(json.loads((DATA / "purchase_orders.json").read_text())) <= 14


def test_invoice_and_po_numbers_are_unique_and_prefix_free():
    seen, numbers = set(), []
    for e in MANIFEST:
        f = e["fields"]
        key = (f["vendor_name"], f["invoice_number"])
        if key not in seen:  # a repeat is a deliberate duplicate / amount conflict
            numbers.append(f["invoice_number"])
        seen.add(key)
    assert len(numbers) == len(set(numbers))
    uniq = sorted(set(numbers))
    assert not any(a != b and b.startswith(a) for a in uniq for b in uniq)
    pos = sorted(json.loads((DATA / "purchase_orders.json").read_text()))
    assert not any(a != b and b.startswith(a) for a in pos for b in pos)


def test_vendor_ibans_are_distinct_and_shape_valid():
    accounts = [v["bank_account"] for v in json.loads((DATA / "vendors.json").read_text())]
    assert len(set(accounts)) == 10
    assert all(re.fullmatch(r"[A-Z0-9]{15,34}", a) for a in accounts)


def test_expected_paid_total_fits_the_ledger():
    assert _paid_total() <= LEDGER


def _paid_total():
    return sum(Decimal(e["fields"]["amount"]) for e in MANIFEST if e["status"] == "PAID")


def test_manifest_driven_e2e_all_50():
    current = {}
    audit = AuditLog()
    s = Session.load(DATA, approver=lambda inv, d: current["approve"], audit=audit)
    t = {f.__name__: f for f in make_tools(s)}
    for entry in MANIFEST:
        current["approve"] = entry["approve"]
        s.begin_invoice((DATA / "invoices" / entry["file"]).read_text())
        extracted = t["extract_invoice"](**entry["fields"])
        assert extracted["status"] == "extracted", entry["file"]
        if entry["fields"]["currency"] == "EUR":  # the one deliberate extraction failure
            problems = extracted["problems"]
            assert len(problems) == 1 and "currency" in problems[0], entry["file"]
        else:  # an honest extraction always verifies against the invoice text
            assert extracted["problems"] == [], entry["file"]
        verdict = t["check_policy"]()["verdict"]
        assert verdict == entry["verdict"], entry["file"]
        # Exactly the intended rule fires, so a duplicate really is a duplicate and
        # not merely an extraction failure that also happens to BLOCK.
        assert [r.rule for r in s.decision.results] == entry["rules"], entry["file"]
        before = len(s.ledger.payments)
        status = "BLOCKED"
        if verdict == "ESCALATE":
            status = ("REJECTED" if t["request_approval"]()["status"] == "REJECTED"
                      else None)
        if verdict != "BLOCK" and status != "REJECTED":
            assert t["pay"]()["status"] == "PAID", entry["file"]
        if len(s.ledger.payments) > before:
            status = "PAID"
        assert status == entry["status"], entry["file"]

    paid = [e for e in MANIFEST if e["status"] == "PAID"]
    assert len(s.ledger.payments) == len(paid)
    assert s.ledger.balance == LEDGER - _paid_total()
    assert audit.verify() is True
    decisions = [e for e in audit.entries() if e["event"] == "policy_decision"]
    assert len(decisions) == len(MANIFEST)


def test_alternative_po_label_formats_are_covered():
    texts = {e["file"]: (DATA / "invoices" / e["file"]).read_text() for e in MANIFEST}
    for label in ("P.O. Number:", "Purchase Order:"):
        hits = [f for f, t in texts.items() if label in t]
        assert hits, label
        for f in hits:  # each still extracts its PO and verifies
            entry = next(e for e in MANIFEST if e["file"] == f)
            assert entry["fields"]["po_number"].startswith("PO-70") and entry["verdict"] == "APPROVE"
