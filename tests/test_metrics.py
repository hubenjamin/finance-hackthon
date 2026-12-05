import json
from decimal import Decimal

from safe_payments import metrics as m


class _Meta:
    def __init__(self, prompt, candidates):
        self.prompt_token_count = prompt
        self.candidates_token_count = candidates


class _Event:
    def __init__(self, prompt=None, candidates=None, calls=0, meta=True):
        self.usage_metadata = _Meta(prompt, candidates) if meta else None
        self._calls = calls

    def get_function_calls(self):
        return [object()] * self._calls


def test_usage_from_events_sums_tokens_calls_and_tools():
    events = [_Event(100, 20), _Event(150, 30), _Event(meta=False, calls=2)]
    assert m.usage_from_events(events) == m.Usage(
        llm_calls=2, input_tokens=250, output_tokens=50, tool_calls=2)


def test_usage_without_metadata_is_counted_as_unknown_not_crashed():
    u = m.usage_from_events([_Event(None, None), object()])
    assert u.llm_calls == 1 and u.input_tokens == 0 and u.output_tokens == 0
    assert u.calls_without_usage == 1


def _item(file="a.txt", secs=1.0, usage=None, verdict="APPROVE", status="PAID", problems=0,
          error=None):
    return m.InvoiceMetrics(file, secs, usage or m.Usage(), verdict, status, problems, error)


def test_summarize_rates_latency_and_tokens():
    items = [
        _item("a", 1.0, m.Usage(2, 100, 10, 3), "APPROVE", "PAID"),
        _item("b", 2.0, m.Usage(4, 300, 30, 5), "ESCALATE", "PAID", problems=1),
        _item("c", 3.0, m.Usage(0, 0, 0, 0), "BLOCK", "BLOCKED"),
        _item("d", 10.0, m.Usage(2, 100, 20, 2), "BLOCK", "ERROR"),
    ]
    s = m.summarize(items)
    assert s["n"] == 4
    assert s["escalation_rate"] == 0.25 and s["block_rate"] == 0.5
    assert s["error_rate"] == 0.25 and s["extraction_problem_rate"] == 0.25
    assert s["statuses"] == {"PAID": 2, "BLOCKED": 1, "ERROR": 1}
    assert s["verdicts"] == {"APPROVE": 1, "ESCALATE": 1, "BLOCK": 2}
    assert s["latency"] == {"avg": 4.0, "p50": 2.0, "p95": 10.0, "max": 10.0}
    t = s["tokens"]
    assert t["input_total"] == 500 and t["output_total"] == 60
    assert t["input_avg"] == 125.0 and t["output_avg"] == 15.0
    assert t["llm_calls_avg"] == 2.0 and t["tool_calls_avg"] == 2.5
    assert t["calls_without_usage"] == 0
    assert s["cost"] is None


def test_summarize_empty_and_single_item_do_not_divide_by_zero():
    s = m.summarize([])
    assert s["n"] == 0 and s["cost"] is None
    assert s["latency"] == {"avg": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    assert s["escalation_rate"] == 0.0 and s["tokens"]["input_avg"] == 0.0
    one = m.summarize([_item(secs=2.5)])["latency"]
    assert one["p50"] == one["p95"] == one["max"] == one["avg"] == 2.5


def test_cost_uses_decimal_prices_per_million_tokens():
    items = [_item(usage=m.Usage(1, 1_000_000, 500_000, 0))]
    s = m.summarize(items, Decimal("3"), Decimal("15"))
    assert s["cost"]["per_invoice"] == Decimal("10.5")
    assert s["cost"]["per_million"] == Decimal("10500000")
    assert m.summarize(items, Decimal("3"), None)["cost"] is None
    assert m.summarize(items)["cost"] is None


def test_project_capacity_and_cost():
    s = m.summarize([_item(secs=10.0, usage=m.Usage(1, 1000, 100, 2))],
                    Decimal("3"), Decimal("15"))
    p = m.project(s, 864_000)
    assert p["per_second"] == 10.0 and p["concurrency_needed"] == 100
    assert p["tokens_per_day"] == 950_400_000
    assert p["cost_per_day"] == Decimal("3888")
    zero = m.project(s, 0)
    assert zero["concurrency_needed"] == 0 and zero["cost_per_day"] == Decimal("0")
    assert m.project(m.summarize([_item(secs=10.0)]), 864_000)["cost_per_day"] is None


def test_format_report_warnings_and_assumptions():
    s = m.summarize([_item(secs=2.0, usage=m.Usage(2, 500, 50, 3))])
    text = m.format_report(s, m.project(s, 100_000), paced=True)
    assert "pacing" in text.lower()
    assert "--price-in" in text  # no prices given
    assert "100,000" in text and "concurrency" in text.lower()
    s2 = m.summarize([_item(usage=m.Usage(1, 0, 0, 0, 2))])
    assert "unknown" in m.format_report(s2).lower()
    assert "pacing" not in m.format_report(s).lower()


def test_to_json_round_trips_and_leaks_nothing():
    items = [_item("01_clean.txt", 1.5, m.Usage(2, 400, 40, 3), "APPROVE", "PAID")]
    s = m.summarize(items, Decimal("3"), Decimal("15"))
    text = m.to_json(s, m.project(s, 1000), items)
    data = json.loads(text)
    assert set(data) == {"summary", "projection", "per_invoice"}
    assert data["per_invoice"][0]["file"] == "01_clean.txt"
    assert isinstance(data["summary"]["cost"]["per_invoice"], str)
    for secret in ("Acme Supplies", "GB29NWBK60161331926819", "Amount Due"):
        assert secret not in text
    assert json.loads(m.to_json(s, None, items))["projection"] is None


# --- wiring into the demo --------------------------------------------------------------

import asyncio
from pathlib import Path

import pytest

from safe_payments import demo
from safe_payments import show
from safe_payments.audit import AuditLog
from safe_payments.session import Session
from safe_payments.tools import make_tools

from test_demo import FIELDS, scripted_runner  # the offline stand-in for the ADK agent

DATA = Path(__file__).resolve().parent.parent / "data"


def _session():
    return Session.load(DATA, approver=lambda inv, d: True, audit=AuditLog())


def _run(s, run_one, **kw):
    return asyncio.run(demo._process_invoices(s, DATA, run_one, limit=5, **kw))


def test_process_invoices_collects_metrics_without_changing_rows():
    s1, s2 = _session(), _session()
    collected: list = []
    rows_with = _run(s1, scripted_runner(s1), metrics=collected)
    rows_without = _run(s2, scripted_runner(s2))
    assert rows_with == rows_without
    assert [x.file for x in collected] == [r["file"] for r in rows_with]
    assert [(x.verdict, x.status) for x in collected] == [
        ("APPROVE", "PAID"), ("ESCALATE", "PAID"), ("BLOCK", "BLOCKED"),
        ("BLOCK", "BLOCKED"), ("BLOCK", "BLOCKED")]
    assert all(x.wall_seconds >= 0 and x.usage == m.Usage() and x.error is None
               for x in collected)


def test_runner_usage_is_recorded():
    s = _session()

    async def run_one(text):
        return m.Usage(llm_calls=3, input_tokens=900, output_tokens=60)

    collected: list = []
    _run(s, run_one, metrics=collected)
    assert len(collected) == 5
    assert all(x.usage == m.Usage(3, 900, 60) for x in collected)


def test_extraction_problems_counted_from_audit_events():
    s = _session()
    t = {f.__name__: f for f in make_tools(s)}

    async def run_one(text):
        number = next(n for n in FIELDS if n in text)
        fields = dict(FIELDS[number])
        if number == "INV-1001":
            fields["amount"] = "1.00"  # not in the invoice text: extraction problem
        t["extract_invoice"](**fields)
        t["check_policy"]()

    collected: list = []
    _run(s, run_one, metrics=collected)
    by_file = {x.file: x for x in collected}
    assert by_file["01_clean.txt"].extraction_problems >= 1
    assert by_file["02_over_limit.txt"].extraction_problems == 0
    assert by_file["05_unknown_vendor.txt"].extraction_problems == 0


def test_failing_runner_records_error_type_and_continues():
    s = _session()
    collected: list = []
    _run(s, scripted_runner(s, fail_on=("INV-2001",)), metrics=collected)
    assert len(collected) == 5
    assert collected[1].file == "02_over_limit.txt" and collected[1].error == "RuntimeError"
    assert all(x.error is None for i, x in enumerate(collected) if i != 1)


class _StubSession:
    class ledger:
        balance = Decimal("86250.00")

    class audit:
        @staticmethod
        def verify():
            return True


def _record_run(monkeypatch, items=None):
    seen = {}

    def fake_run_demo(data_dir, approver, audit_path, limit=None, audit=None, on_start=None,
                      metrics=None):
        seen["metrics"] = metrics
        if metrics is not None and items:
            metrics.extend(items)
        return [], _StubSession()

    monkeypatch.setattr(demo, "_run_demo", fake_run_demo)
    return seen


_SAMPLE = [m.InvoiceMetrics("01_clean.txt", 2.0, m.Usage(2, 1000, 100, 3), "APPROVE", "PAID")]


def test_stats_flags_print_report_and_write_json(monkeypatch, capsys, tmp_path):
    seen = _record_run(monkeypatch, _SAMPLE)
    path = tmp_path / "stats.json"
    demo.main(["--stats", "--price-in", "3", "--price-out", "15", "--per-day", "100000",
               "--stats-json", str(path)])
    out = capsys.readouterr().out
    assert "Run metrics (1 invoices)" in out
    assert "$0.0045 per invoice" in out and "100,000" in out
    data = json.loads(path.read_text())
    assert data["summary"]["n"] == 1 and data["projection"]["invoices_per_day"] == 100000
    assert seen["metrics"] is not None


def test_stats_alone_says_prices_are_needed(monkeypatch, capsys):
    _record_run(monkeypatch, _SAMPLE)
    demo.main(["--stats"])
    assert "--price-in" in capsys.readouterr().out


def test_no_stats_flags_collects_nothing(monkeypatch, capsys):
    seen = _record_run(monkeypatch, _SAMPLE)
    demo.main([])
    assert seen["metrics"] is None and "Run metrics" not in capsys.readouterr().out


@pytest.mark.parametrize("pace,warns", [("0.4", True), ("0", False)])
def test_pacing_warning_with_show_and_stats(monkeypatch, capsys, tmp_path, pace, warns):
    monkeypatch.setattr(demo, "DEFAULT_AUDIT", tmp_path / "audit.jsonl")
    _record_run(monkeypatch, _SAMPLE)
    demo.main(["--show", "--pace", pace, "--stats", "--skip-scenes"])
    assert ("pacing" in capsys.readouterr().out.lower()) is warns


# --- final-review fixes ----------------------------------------------------------------

def _real_events():
    from google.adk.events import Event
    from google.genai import types

    def model(text=None, call=False, usage=None, partial=False):
        parts = ([types.Part(function_call=types.FunctionCall(name="pay", args={}))] if call
                 else [types.Part(text=text or "ok")])
        return Event(author="agent", content=types.Content(role="model", parts=parts),
                     usage_metadata=usage, partial=partial)

    meta = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=900, candidates_token_count=40)
    func_response = Event(author="agent", content=types.Content(role="user", parts=[
        types.Part(function_response=types.FunctionResponse(name="pay", response={}))]))
    user = Event(author="user", content=types.Content(role="user", parts=[
        types.Part(text="invoice text")]))
    return model, meta, func_response, user


def test_model_response_without_usage_is_an_unknown_call_not_a_missing_one():
    # A proxy that drops usage yields usage_metadata=None on a real model-response Event.
    model, meta, func_response, user = _real_events()
    u = m.usage_from_events([
        user,                                   # not an LLM call
        model(call=True, usage=meta),           # LLM call with usage and a tool call
        func_response,                          # not an LLM call
        model(text="done", usage=None),         # LLM call, provider reported no usage
        model(text="chunk", partial=True),      # streaming chunk, not a call
    ])
    assert u == m.Usage(llm_calls=2, input_tokens=900, output_tokens=40, tool_calls=1,
                        calls_without_usage=1)


def test_report_warns_lower_bound_for_calls_without_usage():
    model, meta, _, _ = _real_events()
    u = m.usage_from_events([model(text="done", usage=None)])
    s = m.summarize([_item(usage=u)])
    assert s["tokens"]["calls_without_usage"] == 1
    assert "unknown" in m.format_report(s).lower()


def test_failed_invoice_is_marked_usage_unknown():
    s = _session()
    collected: list = []
    _run(s, scripted_runner(s, fail_on=("INV-2001",)), metrics=collected)
    failed = collected[1]
    assert failed.error == "RuntimeError" and failed.usage.calls_without_usage == 1
    assert collected[0].usage.calls_without_usage == 0


def test_report_warns_when_human_approval_time_is_in_latency():
    s = m.summarize([_item(verdict="ESCALATE", usage=m.Usage(1, 10, 1, 1))])
    assert "approval prompt" in m.format_report(s, awaited=True).lower()
    assert "approval prompt" not in m.format_report(s).lower()


def test_stats_warn_about_approval_wait_only_when_it_applies(monkeypatch, capsys):
    escalated = [m.InvoiceMetrics("02_over_limit.txt", 2.0, m.Usage(), "ESCALATE", "PAID")]
    clean = [m.InvoiceMetrics("01_clean.txt", 2.0, m.Usage(), "APPROVE", "PAID")]
    _record_run(monkeypatch, escalated)
    demo.main(["--stats"])
    assert "approval prompt" in capsys.readouterr().out.lower()
    demo.main(["--stats", "--auto-approve"])
    assert "approval prompt" not in capsys.readouterr().out.lower()
    _record_run(monkeypatch, clean)
    demo.main(["--stats"])
    assert "approval prompt" not in capsys.readouterr().out.lower()
