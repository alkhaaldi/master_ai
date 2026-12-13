"""Offline regression tests: exercise the live Telegram entry point with no network."""
import ast
import asyncio
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import calendar_reporting
import quick_query
import structured_memory
import tg_morning_report

ROOT = Path(__file__).resolve().parents[1]
PERSONAL = "موعد شخصي"


def _event(title):
    return {"summary": title, "start_ts": f"{date.today()} 09:00:00", "is_all_day": False}


@pytest.fixture
def fake_calendar(monkeypatch):
    import sys
    events = [_event(PERSONAL), _event("1st Morning")]
    calendar = SimpleNamespace(
        get_today_events=lambda: events,
        get_tomorrow_events=lambda: events,
        get_week_events=lambda: events,
        ensure_fresh_cache=AsyncMock(),
    )
    monkeypatch.setitem(sys.modules, "calendar_engine", calendar)
    return events


def _server_functions(*names, **namespace):
    tree = ast.parse((ROOT / "server.py").read_text())
    funcs = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in names]
    assert len(funcs) == len(names)
    for fn in funcs:
        fn.decorator_list = []
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "server.py", "exec"), namespace)
    return namespace


def test_reports_keep_personal_appointments(fake_calendar):
    for render in (calendar_reporting.render_today, calendar_reporting.render_tomorrow,
                   calendar_reporting.render_week, calendar_reporting.render_morning_calendar_section):
        out = render(fake_calendar)
        assert PERSONAL in out
        assert "1st Morning" not in out and "الشفت" not in out and "()" not in out
    assert "Morning" in calendar_reporting.render_today([_event("Morning")])


def test_telegram_dispatch_retires_shift_and_preserves_week(fake_calendar):
    cmd = _server_functions("tg_handle_command")["tg_handle_command"]
    async def run():
        assert "إيقاف" in await cmd(1, "/shift")
        for request in ("/week", "/weekcal", "/schedule", "/today", "/tomorrow"):
            out = await cmd(1, request)
            assert PERSONAL in out and "1st Morning" not in out, out
    asyncio.run(run())


def test_telegram_morning_dispatch(monkeypatch, fake_calendar):
    for key in ("_get_weather", "_get_ha_summary", "_get_stocks_summary", "_get_brain_summary"):
        monkeypatch.setattr(tg_morning_report, key, AsyncMock(return_value=key))
    send = AsyncMock()
    api = _server_functions("tg_handle_command", build_morning_report=tg_morning_report.build_morning_report, tg_send=send)
    assert asyncio.run(api["tg_handle_command"](1, "/morning")) == "__inline_sent__"
    report = send.call_args.args[1]
    assert PERSONAL in report and "حالة البيت" in report
    assert "الوردية" not in report and "1st Morning" not in report


def test_no_shift_scheduler_or_chat_tool():
    source = (ROOT / "server.py").read_text()
    assert "shift_alert_loop" not in source
    assert "from life_work import" not in source
    assert "from life_work import" not in (ROOT / "chat_v7.py").read_text()
    assert '"name": "get_shift"' not in (ROOT / "chat_v7.py").read_text()
    assert "شفتك" not in asyncio.run(quick_query.quick_answer("هلا"))


def test_old_work_seed_hidden_without_deleting_records(tmp_path, monkeypatch):
    monkeypatch.setattr(structured_memory, "DB_PATH", tmp_path / "memory.db")
    structured_memory.init_db()
    structured_memory.save_fact("old roster", "work", "shift", "work", .95, "seed")
    structured_memory.save_fact("personal fact", "family", "test", "family", .95, "seed")
    ctx = structured_memory.get_context_for_llm()
    assert "old roster" not in ctx and "personal fact" in ctx
    with structured_memory._get_db() as conn:
        assert conn.execute("SELECT count(*) FROM memories WHERE content='old roster'").fetchone()[0] == 1
