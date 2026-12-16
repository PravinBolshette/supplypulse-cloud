"""Contract checks for the continuous worker and its read-only history."""

import io
from datetime import date
from unittest.mock import MagicMock

import pandas as pd
import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from pydantic import ValidationError

from supplypulse.api.continuous import Sales
from supplypulse.streaming import erp, public
from supplypulse.streaming.continuous import MONITORED_FEATURES, train_stockout


def test_file_formats_and_invalid_formulas():
    book = Workbook()
    sheet = book.active
    sheet.append(["date", "warehouse_id", "demand_qty"])
    sheet.append([date(2026, 11, 1), "W02", 15])

    def read():
        raw = io.BytesIO()
        book.save(raw)
        return erp.spreadsheet(raw.getvalue())

    result = read()
    assert "2026-11-01,W02,15" in result and erp.spreadsheet(result.encode()) == result
    sheet["C2"] = "=1+2"
    with pytest.raises(ValueError):
        read()
    book.create_sheet()
    with pytest.raises(ValueError):
        read()


def test_duplicate_sale_and_invalid_quantity():
    item = dict(component_id="C167", warehouse_id="W02", units=1)
    body = Sales(date="2026-11-01", reference="ERP-1", items=[item])
    tx = MagicMock()
    tx.scalar.return_value = "arbitrary"
    with pytest.raises(HTTPException) as error:
        erp.sale(tx, body, "service")
    assert error.value.status_code == 409
    tx.scalar.return_value = erp.hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    assert erp.sale(tx, body, "service") == {"status": "duplicate"}
    with pytest.raises(ValidationError):
        Sales(date="2026-11-01", reference="ERP-1", items=[dict(item, units=-1)])


def test_reserved_service_reference_requires_pending_factory_day():
    item = dict(component_id="C167", warehouse_id="W02", units=2)
    body = Sales(date="2026-11-01", reference="sales-2026-11-01", items=[item])
    tx = MagicMock()
    with pytest.raises(HTTPException) as error:
        erp.sale(tx, body, "planner")
    assert error.value.status_code == 403
    tx.execute.assert_not_called()
    tx.scalar.side_effect = [None, body.date, False]
    with pytest.raises(HTTPException) as error:
        erp.sale(tx, body, "service")
    assert error.value.status_code == 409


def test_inventory_checks_operating_day_and_location():
    tx = MagicMock()
    tx.scalar.return_value = date(2026, 11, 1)
    tx.execute.return_value.all.return_value = [("C167", "W02")]
    data = pd.DataFrame([dict(date="2026-11-01", component_id="C167", warehouse_id="W02", avg_daily_usage=4)])
    assert erp.checked_day(tx, "inventory", data) == tx.scalar.return_value
    for field, value in (("date", "2026-10-31"), ("warehouse_id", "W03"), ("avg_daily_usage", 0)):
        with pytest.raises(HTTPException):
            erp.checked_day(tx, "inventory", data.assign(**{field: value}))


def test_portwatch_errors_and_trailing_baseline(monkeypatch):
    result = MagicMock()
    monkeypatch.setattr(public, "fetch", lambda *a, **kw: result)
    result.json.return_value = {"error": {"code": 400}}
    with pytest.raises(ValueError):
        public.ports(["port123"], False)
    result.json.return_value = {
        "features": [
            dict(attributes=dict(date=str(day.date()), portid="port123", portcalls=5 if i >= 105 else 10))
            for i, day in enumerate(pd.date_range("2025-01-01", periods=112))
        ]
    }
    assert public.ports(["port123"], False)[0]["pct"] == -50


def test_time_separated_candidate():
    dates = pd.date_range("2026-01-01", periods=80).repeat(15)
    data = pd.DataFrame(dict(as_of_date=dates, actual=[0, 1] * 600, probability=0.5))
    for key in MONITORED_FEATURES:
        data[key] = data.index % 7
    assert train_stockout(data.head(200)) is None
    assert train_stockout(data.assign(actual=0)) is None
    candidate = train_stockout(data)
    assert not candidate["promoted"] and candidate["test_rows"] == 210 and candidate["current_brier"] == 0.25
    assert (date.fromisoformat(candidate["test_from"]) - date.fromisoformat(candidate["trained_through"])).days > 14
