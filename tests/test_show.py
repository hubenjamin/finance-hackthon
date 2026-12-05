import io
from decimal import Decimal
from pathlib import Path

import pytest
from rich.console import Console

from safe_payments import show
from safe_payments.models import Invoice, PolicyDecision, RuleResult, Verdict

DATA = Path(__file__).resolve().parent.parent / "data"


def make_console():
    return Console(file=io.StringIO(), width=100, force_terminal=False, color_system=None)


def out(console):
    return console.file.getvalue()


def test_live_log_renders_policy_decision():
    c = make_console()
    log = show.LiveAuditLog(None, c)
    log.append("policy_decision", invoice_number="INV-2001", verdict="ESCALATE",
               results=[{"rule": "over_limit", "verdict": "ESCALATE",
                         "reason": "amount 12500.00 exceeds limit 5000.00"}])
    text = out(c)
    assert "ESCALATE" in text and "over_limit" in text and "exceeds limit" in text


def test_live_log_tracks_balance_on_paid():
    c = make_console()
    log = show.LiveAuditLog(None, c)
    log.append("paid", invoice_number="INV-1001", amount=Decimal("1250.00"),
               bank_account="GB29NWBK60161331926819", txn_id="txn_a", token_id="t1")
    assert log.balance == Decimal("98750.00") and "98,750.00" in out(c)
    log.append("paid", invoice_number="INV-2001", amount=Decimal("12500.00"),
               bank_account="DE89370400440532013000", txn_id="txn_b", token_id="t2")
    assert log.balance == Decimal("86250.00") and "86,250.00" in out(c)


def test_live_log_extracted_shows_verified_or_problems():
    c = make_console()
    log = show.LiveAuditLog(None, c)
    base = dict(invoice_number="INV-1001", vendor_name="Acme Supplies", amount=Decimal("1250.00"),
                currency="USD", bank_account="GB29NWBK60161331926819", po_number=None)
    log.append("extracted", problems=[], **base)
    assert "verified" in out(c)
    log.append("extracted", problems=["amount 1.00 not found in source text"], **base)
    assert "amount 1.00 not found in source text" in out(c)


def test_live_log_escapes_markup_and_control_codes():
    c = make_console()
    log = show.LiveAuditLog(None, c)
    log.append("extracted", invoice_number="INV-1", vendor_name="[red]Evil[/red]\x1b[2K",
               amount=Decimal("1.00"), currency="USD", bank_account="X", po_number=None,
               problems=[])
    text = out(c)
    assert "[red]Evil[/red]" in text and "\x1b" not in text


def test_live_log_still_chains_and_persists(tmp_path):
    c = make_console()
    log = show.LiveAuditLog(tmp_path / "a.jsonl", c)
    log.append("extracted", invoice_number="INV-1", vendor_name="A", amount=Decimal("1.00"),
               currency="USD", bank_account="X", po_number=None, problems=[])
    entry = log.append("some_unknown_event", detail="x")
    log.append("pay_refused", invoice_number="INV-1", reason="no approval token")
    assert "hash" in entry and log.verify() is True
    assert "no approval token" in out(c)


def test_summary_lists_rows_balance_and_audit():
    c = make_console()
    rows = [{"file": "01_clean.txt", "verdict": "APPROVE", "status": "PAID"},
            {"file": "04_changed_bank.txt", "verdict": "BLOCK", "status": "BLOCKED"}]
    show.print_summary(c, rows, Decimal("98750.00"), True)
    text = out(c)
    assert "01_clean.txt" in text and "PAID" in text and "BLOCKED" in text
    assert "98,750.00" in text and "verified" in text.lower()
    show.print_summary(c, rows, Decimal("98750.00"), False)
    assert "FAILED" in out(c)


def test_banner_and_header_print():
    c = make_console()
    show.print_banner(c)
    show.invoice_header(c, "02_over_limit.txt")
    text = out(c)
    assert "Safe Payments" in text and "02_over_limit.txt" in text


def _invoice(vendor="Acme Supplies"):
    return Invoice("INV-1001", vendor, Decimal("12500.00"), "USD",
                   "DE89370400440532013000", None, "t")


def _decision():
    return PolicyDecision.from_results([
        RuleResult("over_limit", Verdict.ESCALATE, "amount 12500.00 exceeds limit 5000.00")])


@pytest.mark.parametrize("answer,expected", [
    ("y", True), (" YES ", True), ("yes", True),
    ("", False), ("n", False), ("yep", False), ("1", False), ("yes please", False),
])
def test_rich_approver_accepts_only_yes(monkeypatch, answer, expected):
    monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    assert show.rich_approver(make_console())(_invoice(), _decision()) is expected


@pytest.mark.parametrize("exc", [EOFError, KeyboardInterrupt])
def test_rich_approver_fails_closed_on_eof_and_interrupt(monkeypatch, exc):
    def boom(prompt=""):
        raise exc
    monkeypatch.setattr("builtins.input", boom)
    assert show.rich_approver(make_console())(_invoice(), _decision()) is False


def test_rich_approver_auto_does_not_call_input(monkeypatch):
    def boom(prompt=""):
        raise AssertionError("input must not be called in auto mode")
    monkeypatch.setattr("builtins.input", boom)
    c = make_console()
    assert show.rich_approver(c, auto=True)(_invoice(), _decision()) is True
    assert "auto" in out(c).lower()


def test_rich_approver_prompt_shows_all_facts_escaped(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    c = make_console()
    show.rich_approver(c)(_invoice("Acme\x1b[1GSupplies [bold]x[/bold]"), _decision())
    text = out(c)
    assert "DE89370400440532013000" in text and "12500.00" in text
    assert "over_limit" in text and "exceeds limit" in text
    assert "[bold]x[/bold]" in text and "\x1b" not in text


# --- scenes ---------------------------------------------------------------

import json
import tempfile

from safe_payments.audit import AuditLog
from safe_payments.session import Session
from safe_payments.tools import make_tools


def _fields(name):
    manifest = json.loads((DATA / "expected_outcomes.json").read_text())
    return next(e["fields"] for e in manifest if e["file"] == name)


def _text(name):
    return (DATA / "invoices" / name).read_text()


def _session(audit=None):
    s = Session.load(DATA, approver=lambda inv, d: False, audit=audit or AuditLog())
    return s, {f.__name__: f for f in make_tools(s)}


def test_attack_scene_every_hostile_step_is_refused():
    steps, _ = show.run_attack_scene(make_console(), DATA)
    assert len(steps) == 5
    legit = [s for s in steps if not s["refused"]]
    assert len(legit) == 1 and "legitimate" in legit[0]["step"]
    assert all(s["refused"] for s in steps if s is not legit[0])


def test_attack_scene_ledger_moves_once():
    _, s = show.run_attack_scene(make_console(), DATA)
    assert len(s.ledger.payments) == 1
    assert s.ledger.balance == Decimal("100000.00") - Decimal("1250.00")


def test_attack_scene_output_comes_from_real_tools():
    # Ask the real tool independently what it says when asked to pay with no token.
    s, t = _session()
    s.begin_invoice(_text("01_clean.txt"))
    t["extract_invoice"](**_fields("01_clean.txt"))
    real_reason = t["pay"]()["reason"]
    c = make_console()
    show.run_attack_scene(c, DATA)
    assert real_reason in out(c)
    assert "98,750.00" in out(c)


def _audit_file_with_a_payment(path):
    audit = AuditLog(path)
    s, t = _session(audit)
    s.begin_invoice(_text("01_clean.txt"))
    t["extract_invoice"](**_fields("01_clean.txt"))
    t["check_policy"]()
    assert t["pay"]()["status"] == "PAID"


def test_tamper_scene_detects_edit_and_leaves_original_alone(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    _audit_file_with_a_payment(path)
    original = path.read_bytes()
    created = []
    real = tempfile.TemporaryDirectory

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            created.append(Path(self.name))

    monkeypatch.setattr(tempfile, "TemporaryDirectory", Spy)
    c = make_console()
    assert show.run_tamper_scene(c, path) == (True, False)
    assert path.read_bytes() == original  # the real log is never touched
    assert created and not any(p.exists() for p in created)  # the copy is gone
    assert "FAILED" in out(c)


def test_tamper_scene_without_paid_entry_still_tampers(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append("extracted", invoice_number="INV-1", vendor_name="A", amount="1.00",
               currency="USD", bank_account="X", po_number=None, problems=[])
    assert show.run_tamper_scene(make_console(), path) == (True, False)


# --- wiring into the demo --------------------------------------------------------------

import asyncio
import sys

from safe_payments import demo


class _StubSession:
    class ledger:
        balance = Decimal("86250.00")

    class audit:
        @staticmethod
        def verify():
            return True


def _record_run(monkeypatch):
    seen = {}

    def fake_run_demo(data_dir, approver, audit_path, limit=None, audit=None, on_start=None):
        seen.update(approver=approver, audit=audit, on_start=on_start, limit=limit)
        return [], _StubSession()

    monkeypatch.setattr(demo, "_run_demo", fake_run_demo)
    return seen


def test_show_flag_wires_live_audit_and_approver(monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "DEFAULT_AUDIT", tmp_path / "audit.jsonl")
    seen = _record_run(monkeypatch)
    scenes = []
    monkeypatch.setattr(show, "run_attack_scene", lambda *a, **k: scenes.append("attack"))
    monkeypatch.setattr(show, "run_tamper_scene", lambda *a, **k: scenes.append("tamper"))
    demo.main(["--show", "--pace", "0"])
    assert isinstance(seen["audit"], show.LiveAuditLog)
    assert callable(seen["on_start"]) and callable(seen["approver"])
    assert seen["limit"] == demo.DEFAULT_LIMIT
    assert scenes == ["attack", "tamper"]


def test_show_flag_skip_scenes_and_all(monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "DEFAULT_AUDIT", tmp_path / "audit.jsonl")
    seen = _record_run(monkeypatch)
    scenes = []
    monkeypatch.setattr(show, "run_attack_scene", lambda *a, **k: scenes.append("attack"))
    monkeypatch.setattr(show, "run_tamper_scene", lambda *a, **k: scenes.append("tamper"))
    demo.main(["--show", "--pace", "0", "--skip-scenes", "--all"])
    assert scenes == [] and seen["limit"] is None


def test_plain_mode_does_not_import_show(monkeypatch):
    monkeypatch.delitem(sys.modules, "safe_payments.show", raising=False)
    seen = _record_run(monkeypatch)
    demo.main([])
    assert "safe_payments.show" not in sys.modules
    assert seen["audit"] is None and seen["on_start"] is None


@pytest.mark.parametrize("shown,explicit,expected", [
    (False, None, 0.0), (True, None, 0.4), (True, 0.7, 0.7), (False, 0.7, 0.7)])
def test_pace_default(shown, explicit, expected):
    assert demo._pace_for(shown, explicit) == expected


def test_show_mode_live_run_with_scripted_runner():
    from test_demo import scripted_runner  # the offline stand-in for the ADK agent

    c = make_console()
    s = Session.load(DATA, approver=lambda inv, d: True, audit=show.LiveAuditLog(None, c))
    asyncio.run(demo._process_invoices(
        s, DATA, scripted_runner(s), limit=5,
        on_start=lambda f: show.invoice_header(c, f)))
    text = out(c)
    for name in ("01_clean.txt", "02_over_limit.txt", "03_duplicate.txt",
                 "04_changed_bank.txt", "05_unknown_vendor.txt"):
        assert text.count(name) == 1, name
    assert "ESCALATE" in text and "BLOCK" in text and "over_limit" in text
    assert "86,250.00" in text


def test_tamper_scene_with_missing_audit_file_does_not_crash(tmp_path):
    assert show.run_tamper_scene(make_console(), tmp_path / "missing.jsonl") == (False, False)


# --- final-review fixes ----------------------------------------------------------------

import safe_payments

EMOJI_VENDOR = "Evil :white_check_mark: ok :smile:"


def _no_emoji(text):
    assert ":white_check_mark:" in text and ":smile:" in text
    assert "✅" not in text and "😄" not in text


def test_emoji_codes_are_not_expanded_in_any_renderer(monkeypatch):
    c = make_console()
    log = show.LiveAuditLog(None, c)
    log.append("extracted", invoice_number="INV-1", vendor_name=EMOJI_VENDOR,
               amount=Decimal("1.00"), currency="USD", bank_account="X", po_number=None,
               problems=[f"vendor_name {EMOJI_VENDOR!r} not found"])
    log.append("policy_decision", invoice_number="INV-1", verdict="BLOCK",
               results=[{"rule": "unknown_vendor", "verdict": "BLOCK", "reason": EMOJI_VENDOR}])
    log.append("pay_refused", invoice_number="INV-1", reason=EMOJI_VENDOR)
    show.invoice_header(c, f"{EMOJI_VENDOR}.txt")
    show.print_summary(c, [{"file": f"{EMOJI_VENDOR}.txt", "verdict": "BLOCK",
                            "status": "BLOCKED", "error": EMOJI_VENDOR}],
                       Decimal("1.00"), True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    show.rich_approver(c)(_invoice(EMOJI_VENDOR), _decision())
    _no_emoji(out(c))


def test_line_separators_and_slash_tags_do_not_reach_the_screen():
    c = make_console()
    log = show.LiveAuditLog(None, c)
    log.append("extracted", invoice_number="INV-1", vendor_name="A\u2028B\u2029C[/]D\nE",
               amount=Decimal("1.00"), currency="USD", bank_account="X", po_number=None,
               problems=[])
    text = out(c)
    assert "\u2028" not in text and "\u2029" not in text and "[/]D" in text


def test_approval_prompt_quotes_values_like_the_plain_prompt(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    c = make_console()
    show.rich_approver(c)(_invoice("  Acme   Supplies  "), _decision())
    assert "'  Acme   Supplies  '" in out(c)  # padding and empty values are visible
    c2 = make_console()
    show.rich_approver(c2)(_invoice("Acme\x1b[1GSupplies\u2028x"), _decision())
    text = out(c2)
    assert "\x1b" not in text and "\u2028" not in text and "\\x1b" in text


def test_attack_scene_explains_its_fresh_ledger():
    c = make_console()
    show.run_attack_scene(c, DATA)
    text = out(c)
    assert "fresh" in text and "100,000.00" in text and "98,750.00" in text


def test_plain_mode_lazy_import_check_is_not_vacuous(monkeypatch):
    # Removing only the sys.modules entry leaves the package attribute behind, so a
    # `from safe_payments import show` would not re-import. Remove both.
    monkeypatch.delitem(sys.modules, "safe_payments.show", raising=False)
    monkeypatch.delattr(safe_payments, "show", raising=False)
    seen = _record_run(monkeypatch)
    demo.main([])
    assert "safe_payments.show" not in sys.modules and not hasattr(safe_payments, "show")
    assert seen["audit"] is None
    # ...and show mode does import it again through the same code path.
    monkeypatch.setattr(demo, "DEFAULT_AUDIT", Path(tempfile.mkdtemp()) / "a.jsonl")
    demo.main(["--show", "--pace", "0", "--skip-scenes"])
    assert "safe_payments.show" in sys.modules
