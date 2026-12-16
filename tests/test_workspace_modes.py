from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from supplypulse.auth import create_access_token, verify_access_token
from supplypulse.streaming import calendar_day, workspaces


@pytest.mark.parametrize("mode,expected", [
    ("real", workspaces.LIVE), ("history", workspaces.HISTORY), ("simulation", workspaces.ORIGINAL)
])
def test_workspace_selection(mode, expected):
    cursor = SimpleNamespace(execute=lambda _: None, fetchone=lambda: (mode, workspaces.ORIGINAL, 3, 60))
    assert workspaces.read(cursor) == (mode, expected, 3, 60)


@pytest.mark.parametrize("day,advance", [(14, True), (15, False), (16, False)])
def test_no_future_days(monkeypatch, day, advance):
    from contextlib import nullcontext

    calls = []
    monkeypatch.setattr(calendar_day, "today", lambda: date(2026, 12, 15))
    monkeypatch.setattr(calendar_day, "next_day", lambda *args: SimpleNamespace(snapshot=date(2026, 12, day)))
    monkeypatch.setattr(calendar_day, "process", lambda *args: calls.append(args) or "processed")
    assert calendar_day.tick(SimpleNamespace(connect=nullcontext)) == advance
    assert len(calls) == int(advance)


def test_mode_token_expires_on_switch(monkeypatch):
    monkeypatch.setenv("MODE_EPOCH", "17")
    from secrets import token_hex

    signing_key = token_hex(32)
    token = create_access_token("example", "planner", secret=signing_key)
    assert verify_access_token(token, secret=signing_key).role == "planner"
    monkeypatch.setenv("MODE_EPOCH", "18")
    with pytest.raises(HTTPException) as error:
        verify_access_token(token, secret=signing_key)
    assert error.value.status_code == 401


def test_no_production_switching(monkeypatch):
    monkeypatch.setenv("WORKSPACE_MODES", "true")
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError):
        workspaces.setup()
