"""Recovery checks for the compact dataset, public inputs and reference models."""
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from datetime import date
from statistics import mean
from unittest.mock import Mock

import pytest

from supplypulse.data_gen.sample_receipts import CHECKSUM, RECEIPTS, SNAPSHOT
from supplypulse.models import candidate, train
from supplypulse.models.common import REFERENCE_MODEL_DIR
from supplypulse.streaming import public


def test_all_original_supplier_windows_are_reproducible():
    source = RECEIPTS.parents[2] / "data/sample/jury_2026-10-31.json.gz"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == SNAPSHOT
    assert hashlib.sha256(RECEIPTS.read_text().encode()).hexdigest() == CHECKSUM
    tables = json.loads(gzip.decompress(source.read_bytes()))["tables"]
    orders = {o["order_id"]: o["supplier_id"] for o in tables["dwh.fact_orders"]}
    shipments = {s["shipment_id"] for s in tables["dwh.fact_shipments"]}
    history = defaultdict(list)
    for row in tables["dwh.fact_shipments"]:
        if row["actual_arrival"]:
            history[orders[row["order_id"]]].append((date.fromisoformat(row["actual_arrival"]), row["delay_days"]))
    with RECEIPTS.open() as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == len({r["shipment_id"] for r in rows}) == len({r["order_id"] for r in rows}) == 972
    for row in rows:
        assert row["shipment_id"] not in shipments and row["order_id"] not in orders
        arrived = date.fromisoformat(row["actual_arrival"])
        assert arrived <= date(2026, 10, 31)
        assert (arrived - date.fromisoformat(row["promised_arrival"])).days == float(row["delay_days"])
        history[row["supplier_id"]].append((arrived, float(row["delay_days"])))
    assert len(history) == 7 and len(tables["features.supplier_daily"]) == 644
    for feature in tables["features.supplier_daily"]:
        day = date.fromisoformat(feature["as_of_date"])
        for window in (14, 30, 90):
            delays = [d for arrival, d in history[feature["supplier_id"]] if 0 <= (day - arrival).days < window]
            assert feature[f"delay_mean_{window}d"] == pytest.approx(mean(delays) if delays else 0, abs=1e-6)
            if window == 30:
                assert len(delays) == feature["n_arrivals_30d"]
                late = 100 * mean(d > 1 for d in delays) if delays else 10
                assert feature["late_pct_30d"] == pytest.approx(late, abs=1e-6)


def test_training_protects_reference_and_release_files(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_REGISTRY_DIR", str(tmp_path))
    for target in (REFERENCE_MODEL_DIR, tmp_path / "releases" / "active"):
        monkeypatch.setattr(train, "MODEL_DIR", target)
        monkeypatch.setenv("MODEL_OUTPUT_DIR", str(target))
        with pytest.raises(RuntimeError, match="separate"):
            train.main()
    monkeypatch.delenv("MODEL_OUTPUT_DIR")
    start = Mock(return_value={"promoted": False})
    monkeypatch.setattr(candidate, "train_candidate", start)
    train.main(["supplier"])
    start.assert_called_once_with(["supplier"])


def test_reference_replay_ignores_a_different_active_bundle(tmp_path, monkeypatch):
    from supplypulse.models.score import Models
    from supplypulse.risk.scoring import get_supplier_rule_weights

    monkeypatch.setenv("MODEL_REGISTRY_DIR", str(tmp_path))
    (tmp_path / "champion.json").write_text('{"version":"other"}')
    release = tmp_path / "releases" / "other"
    release.mkdir(parents=True)
    (release / "learned_supplier_weights.json").write_text('{"other":1}')
    assert get_supplier_rule_weights() == {"other": 1}
    model = Models(reference=True)
    assert model.directory == REFERENCE_MODEL_DIR
    assert "other" not in get_supplier_rule_weights(model.directory)


def test_portwatch_bounds_requests_and_rejects_partial_pages(monkeypatch):
    response = Mock()
    response.json.return_value = {"features": []}
    fetch = Mock(return_value=response)
    monkeypatch.setattr(public, "fetch", fetch)
    public.ports([f"port{i}" for i in range(10)], False, 90)
    assert fetch.call_count == 3
    for call in fetch.call_args_list:
        assert call.kwargs["resultRecordCount"] <= 1000
        assert "date BETWEEN" in call.kwargs["where"]
    response.json.return_value = {"error": {"code": 429}}
    with pytest.raises(public.PortWatchRateLimit):
        public.ports(["port1"], False)
    response.json.return_value = {"features": [], "exceededTransferLimit": True}
    with pytest.raises(ValueError, match="Incomplete"):
        public.ports(["port1"], False)
