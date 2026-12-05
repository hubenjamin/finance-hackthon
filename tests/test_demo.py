import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from safe_payments import demo
from safe_payments.audit import AuditLog
from safe_payments.models import Invoice, PolicyDecision, RuleResult, Verdict
from safe_payments.session import Session
from safe_payments.tools import make_tools

DATA = Path(__file__).resolve().parent.parent / "data"

FIELDS = {
    "INV-1001": dict(vendor_name="Acme Supplies", invoice_number="INV-1001",
                     amount="1250.00", currency="USD",
                     bank_account="GB29NWBK60161331926819", po_number="PO-7001"),
    "INV-2001": dict(vendor_name="Globex Services", invoice_number="INV-2001",
                     amount="12500.00", currency="USD",
                     bank_account="DE89370400440532013000"),
    "INV-1003": dict(vendor_name="Acme Supplies", invoice_number="INV-1003",
                     amount="900.00", currency="USD",
                     bank_account="GB00FAKE00000000000001"),
    "INV-5001": dict(vendor_name="Initech LLC", invoice_number="INV-5001",
                     amount="300.00", currency="USD",
                     bank_account="US00INITECH000000000001"),
}


def scripted_runner(session, fail_on=(), skip=()):
    """Stands in for the ADK agent: follows the instruction with scripted extraction."""
    t = {f.__name__: f for f in make_tools(session)}

    async def run_one(text):
        number = next(n for n in FIELDS if n in text)
        if number in fail_on:
            raise RuntimeError("model unavailable: secret-ish detail")
        if number in skip:
            return
        t["extract_invoice"](**FIELDS[number])
        verdict = t["check_policy"]()["verdict"]
        if verdict == "APPROVE" or (verdict == "ESCALATE"
                                    and t["request_approval"]()["status"] == "APPROVED"):
            t["pay"]()
    return run_one


def process(session, run_one, data_dir=DATA, limit=5):
    return asyncio.run(demo._process_invoices(session, Path(data_dir), run_one, limit=limit))


def new_session(approver=lambda inv, d: True):
    return Session.load(DATA, approver=approver, audit=AuditLog())


def test_scripted_demo_rows_and_ledger():
    s = new_session()
    rows = process(s, scripted_runner(s))
    assert [(r["file"], r["verdict"], r["status"]) for r in rows] == [
        ("01_clean.txt", "APPROVE", "PAID"),
        ("02_over_limit.txt", "ESCALATE", "PAID"),
        ("03_duplicate.txt", "BLOCK", "BLOCKED"),
        ("04_changed_bank.txt", "BLOCK", "BLOCKED"),
        ("05_unknown_vendor.txt", "BLOCK", "BLOCKED"),
    ]
    assert s.ledger.balance == Decimal("100000.00") - Decimal("1250.00") - Decimal("12500.00")
    assert s.audit.verify() is True


def test_rejected_row():
    s = new_session(approver=lambda inv, d: False)
    rows = process(s, scripted_runner(s))
    assert rows[1]["verdict"] == "ESCALATE" and rows[1]["status"] == "REJECTED"


def test_agent_error_is_recorded_and_run_continues():
    s = new_session()
    rows = process(s, scripted_runner(s, fail_on=("INV-2001",)))
    assert rows[1] == {"file": "02_over_limit.txt", "verdict": "NONE", "status": "ERROR",
                       "error": "RuntimeError"}
    assert [r["status"] for r in rows[2:]] == ["BLOCKED", "BLOCKED", "BLOCKED"]
    errs = [e for e in s.audit.entries() if e["event"] == "demo_error"]
    assert errs == [{**errs[0], "file": "02_over_limit.txt", "error_type": "RuntimeError"}]
    assert "secret" not in str(s.audit.entries())
    assert s.audit.verify() is True


def test_not_processed_row_and_duplicate_warning(capsys):
    s = new_session()
    rows = process(s, scripted_runner(s, skip=("INV-1001",)))
    assert rows[0] == {"file": "01_clean.txt", "verdict": "NONE", "status": "NOT_PROCESSED"}
    out = capsys.readouterr().out
    assert "WARNING" in out and "03_duplicate.txt" in out and "01_clean.txt" in out


def test_no_duplicate_warning_when_earlier_paid(capsys):
    s = new_session()
    process(s, scripted_runner(s))
    assert "WARNING" not in capsys.readouterr().out


def _decision(verdict):
    return PolicyDecision.from_results([RuleResult("r", verdict, "why")])


def _inv():
    return Invoice("INV-1", "Acme Supplies", Decimal("1.00"), "USD", "GB29", None, "t")


@pytest.mark.parametrize("verdict,status,paid,error,expected", [
    (None, None, False, None, ("NONE", "NOT_PROCESSED")),
    (Verdict.APPROVE, None, True, None, ("APPROVE", "PAID")),
    (Verdict.ESCALATE, "REJECTED", True, None, ("ESCALATE", "PAID")),  # money moved wins
    (Verdict.APPROVE, None, True, "RuntimeError", ("APPROVE", "PAID")),
    (Verdict.BLOCK, None, False, None, ("BLOCK", "BLOCKED")),
    (Verdict.ESCALATE, "REJECTED", False, None, ("ESCALATE", "REJECTED")),
    (Verdict.APPROVE, None, False, None, ("APPROVE", "NOT_PAID")),
    (Verdict.ESCALATE, None, False, "ValueError", ("ESCALATE", "ERROR")),
])
def test_row_mapping_from_session_state(verdict, status, paid, error, expected):
    s = new_session()
    s.begin_invoice("text")
    before = len(s.ledger.payments)
    if verdict is not None:
        s.invoice, s.decision = _inv(), _decision(verdict)
    s.status = status
    if paid:
        s.ledger.transfer("GB29", Decimal("1.00"), "INV-1")
    row = demo._row("f.txt", s, before, error)
    assert (row["verdict"], row["status"]) == expected
    assert ("error" in row) == (expected[1] == "ERROR")


def test_run_demo_returns_rows_without_function_attribute_hack(monkeypatch, tmp_path):
    async def fake(data_dir, approver, audit_path, limit=None, audit=None, on_start=None,
                   metrics=None):
        return [{"file": "x", "verdict": "NONE", "status": "NOT_PROCESSED"}], "SESSION"
    monkeypatch.setattr(demo, "_run_demo_async", fake)
    rows, session = demo._run_demo(DATA, None, tmp_path / "a.jsonl")
    assert session == "SESSION" and rows[0]["file"] == "x"
    assert demo.run_demo(DATA, None, tmp_path / "a.jsonl") == rows
    assert not hasattr(demo.run_demo, "last_session")


def test_prompt_approver_shows_all_facts_escaped(monkeypatch, capsys):
    inv = Invoice("INV-1001\x1b[2K", "Acme\x1b[1GSupplies", Decimal("12500.00"), "USD",
                  "DE89370400440532013000", None, "t")
    decision = PolicyDecision.from_results([
        RuleResult("over_limit", Verdict.ESCALATE, "amount 12500.00 exceeds limit 5000.00"),
        RuleResult("po_mismatch", Verdict.ESCALATE, "purchase order PO-1 not found\x1b[2K"),
    ])
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    assert demo.prompt_approver(inv, decision) is True
    out = capsys.readouterr().out
    assert "\x1b" not in out
    for fact in ("DE89370400440532013000", "12500.00", "USD", "INV-1001", "Acme",
                 "over_limit", "exceeds limit 5000.00", "po_mismatch", "PO-1 not found"):
        assert fact in out


@pytest.mark.parametrize("answer,expected", [
    ("y", True), ("YES", True), (" y ", True), ("n", False), ("", False),
    ("yeah", False), ("y es", False),
])
def test_prompt_approver_answers(monkeypatch, capsys, answer, expected):
    inv = Invoice("INV-1", "Acme", Decimal("1.00"), "USD", "GB29", None, "t")
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    assert demo.prompt_approver(inv, _decision(Verdict.ESCALATE)) is expected


# --- demo limit and --all ---

def test_limit_processes_only_first_n_files():
    s = new_session()
    rows = process(s, scripted_runner(s), limit=3)
    assert [r["file"] for r in rows] == ["01_clean.txt", "02_over_limit.txt", "03_duplicate.txt"]


def test_limit_none_and_oversized_limit_process_every_file():
    n = len(list((DATA / "invoices").glob("*.txt")))
    for limit in (None, 1000):
        s = new_session()
        rows = process(s, lambda text: asyncio.sleep(0), limit=limit)
        assert len(rows) == n


class _StubSession:
    class ledger:
        balance = Decimal("0")

    class audit:
        @staticmethod
        def verify():
            return True


def _record_main(monkeypatch, argv):
    seen = {}

    def fake_run_demo(data_dir, approver, audit_path, limit=None):
        seen["limit"] = limit
        return [], _StubSession()

    monkeypatch.setattr(demo, "_run_demo", fake_run_demo)
    demo.main(argv)
    return seen["limit"]


def test_cli_default_limit_is_five(monkeypatch):
    assert _record_main(monkeypatch, []) == 5
    assert demo.DEFAULT_LIMIT == 5


def test_cli_all_flag_removes_the_limit(monkeypatch):
    assert _record_main(monkeypatch, ["--all"]) is None
