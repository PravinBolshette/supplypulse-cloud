from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from dash import no_update

from supplypulse.api import benchmarks
from supplypulse.dashboard import app


def test_preview_is_fast_and_raw_cache_tracks_inputs(tmp_path, monkeypatch):
    source = tmp_path / "daily.csv"
    source.write_text("old")
    monkeypatch.setattr(benchmarks, "find_file", lambda *_: source)
    report = benchmarks.HistoricalReport((("portwatch", "daily.csv"),))
    calls = []

    def calculate():
        calls.append(1)
        return {"value": source.read_text()}

    def saved():
        return {"recorded_at": "2026-01-01"}

    assert report.read(calculate, saved, preview=True) == {**saved(), "refresh_pending": True}
    assert not calls
    assert report.read(calculate, saved) == {"value": "old"}
    assert report.read(calculate, saved, preview=True) == {"value": "old"}
    assert len(calls) == 1
    source.write_text("new data")
    assert report.read(calculate, saved, preview=True)["refresh_pending"]
    assert report.read(calculate, saved) == {"value": "new data"}
    assert len(calls) == 2
    source.unlink()
    assert report.read(calculate, saved, preview=True) == {**saved(), "refresh_pending": False}
    assert report.read(calculate, saved) == saved()


def test_two_sessions_share_calculation_but_preview_never_waits(monkeypatch):
    monkeypatch.setattr(benchmarks, "file_version", lambda _: (123,))
    report = benchmarks.HistoricalReport(benchmarks.OLIST)
    started, release = Event(), Event()
    calls = []

    def calculate():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return {"count": 12}

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(report.read, calculate, dict)
        assert started.wait(5)
        second = pool.submit(report.read, calculate, dict)
        assert report.read(calculate, dict, preview=True) == {"refresh_pending": True}
        release.set()
        assert first.result() == second.result() == {"count": 12}
    assert len(calls) == 1


@pytest.mark.parametrize("role", ["viewer", "planner", "manager", "admin"])
def test_live_overview_preserves_scope_and_open_detail(monkeypatch, role):
    from supplypulse.auth import get_permissions_for_role

    profile = {"user": role, "permissions": get_permissions_for_role(role)}
    monkeypatch.setattr(app, "_get_session_user", lambda: profile)
    scope = {"warehouse_id": "W08", "as_of": "2026-10-31"}
    requests = []
    totals = dict(as_of_date=scope["as_of"], high_risk_stockpoints=1, stockpoints_with_open_alerts=1,
                  warehouses=[{"warehouse_id": "W08", "warehouse_name": "Test"}])

    def api(path):
        requests.append(path)
        if path.startswith("/v1/overview/stockpoints"):
            return {"items": [], "threshold": 65}
        if path.startswith("/v1/overview"):
            return totals
        return {"alerts": []} if path.startswith("/v1/alerts") else {}

    monkeypatch.setattr(app, "api", api)
    previous = app.overview_version(app.overview_inputs("W08"))
    assert app.refresh_overview(1, scope, 1, previous)[1] is no_update
    totals["stockpoints_with_open_alerts"] = 0
    title, metrics, detail, queue, secondary, version, status, panel = app.refresh_overview(2, scope, 1, previous)
    assert "High and critical stockpoints" in str(panel)
    assert "/v1/overview/stockpoints?warehouse_id=W08&as_of=2026-10-31" in requests
    assert detail == scope and version != previous
    assert metrics[-1]["stockpoint-count"].n_clicks == 1
    assert metrics[-1].children[0].children[1].children == 0
    assert "warehouse_id=W08" in str(queue)
    assert "/v1/overview?warehouse_id=W08&refresh=true" in requests
    assert "/v1/alerts?status=open&limit=5&warehouse_id=W08&current_as_of=2026-10-31" in requests
    requests.clear()
    monkeypatch.setattr(app, "api", lambda path: requests.append(path) or {"_error": "connection failed"})
    response = app.refresh_overview(3, scope, 1, version)
    assert requests == ["/v1/overview?warehouse_id=W08&refresh=true"]
    assert all(value is no_update for value in response[:-2]) and response[-1] is no_update
    assert "retrying" in response[-2]
