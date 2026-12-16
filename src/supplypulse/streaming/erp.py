"""Finite, single-sheet uploads and daily stockpoint updates for the isolated practice workspace."""

import base64
import csv
import hashlib
import io
import logging
import os
import time
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import requests
from sqlalchemy import text

from supplypulse.streaming.control import factory_mode


def active():
    return factory_mode() and os.getenv("CONTINUOUS_ENABLED") == "true"


def spreadsheet(raw):
    from openpyxl import load_workbook

    if len(raw) > 2_000_000:
        raise ValueError("Upload a file smaller than 2 MB.")
    if not raw.startswith(b"PK"):
        return raw.decode("utf-8-sig")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(i.file_size for i in z.infolist()) > 16_000_000 or len(z.infolist()) > 150:
            raise ValueError("Workbook exceeds the import limits.")
        for name in z.namelist():
            if name.endswith(".xml") and b"<!DOCTYPE" in z.read(name).upper():
                raise ValueError("Unsupported workbook.")
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) != 1:
            raise ValueError("Use one worksheet per file.")
        sheet = book.worksheets[0]
        if (sheet.max_column or 0) > 80 or (sheet.max_row or 0) > 5001:
            raise ValueError("Use at most 5,000 rows and 80 columns.")
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        for i, cells in enumerate(sheet.rows):
            if i > 5000 or len(cells) > 80 or any(c.data_type in ("f", "e") for c in cells):
                raise ValueError("Use plain values in a single worksheet.")
            writer.writerow(
                [
                    c.value.date().isoformat()
                    if isinstance(c.value, datetime) and not c.value.time().isoformat().strip("0:")
                    else c.value
                    for c in cells
                ]
            )
        return output.getvalue()
    finally:
        book.close()


def from_upload(data):
    try:
        return spreadsheet(base64.b64decode(data.split(",", 1)[1], validate=True))
    except Exception as exc:
        raise ValueError("Use a UTF-8 CSV or a single worksheet with plain values.") from exc


def rescore(conn, day):
    from supplypulse.risk.case_updates import watch
    from supplypulse.streaming.briefing import refresh_briefing
    from supplypulse.streaming.factory import _rescore_day
    from supplypulse.streaming.processing import models

    watch(conn, day, initialize=True)
    for table in (
        "features.supplier_daily",
        "features.stockpoint_daily",
        "serving.risk_scores_stockpoint",
        "serving.risk_scores_component",
        "serving.risk_scores_supplier",
        "serving.risk_scores_shipment",
    ):
        conn.execute(text(f"DELETE FROM {table} WHERE as_of_date=:day"), dict(day=day))
    conn.execute(text("DELETE FROM serving.anomalies WHERE as_of_date=:day AND entity_type='supplier'"), dict(day=day))
    conn.execute(text("DELETE FROM serving.forecasts WHERE generated_on=:day"), dict(day=day))
    results = _rescore_day(conn, day, models(), uuid4().hex)
    if results["stockpoints"] != conn.scalar(
        text("SELECT count(*) FROM dwh.fact_inventory_daily WHERE date=:day"), dict(day=day)
    ):
        raise ValueError("Incomplete same-day stockpoint scores")
    refresh_briefing(conn.engine, transaction=conn)
    return results


def checked_day(tx, kind, clean):
    from fastapi import HTTPException

    tx.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
    day = tx.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
    if kind in ("inventory", "demand"):
        if any(str(d)[:10] != str(day) for d in clean.date):
            raise HTTPException(409, "Use the current simulated date. The factory advances all warehouses together.")
        points = set(
            tx.execute(text("SELECT component_id, warehouse_id FROM dwh.fact_inventory_daily WHERE date=:d"), dict(d=day)).all()
        )
        if any((r.component_id, r.warehouse_id) not in points for r in clean.itertuples()):
            raise HTTPException(422, "Choose a stockpoint in this portfolio.")
        if kind == "inventory" and (clean.avg_daily_usage <= 0).any():
            raise HTTPException(422, "Daily usage must be positive.")
    if kind in ("orders", "shipments"):
        for field in ("ship_date", "po_date", "actual_arrival", "source_updated_at", "state_date"):
            if field in clean and any(str(d)[:10] > str(day) for d in clean[field].dropna()):
                raise HTTPException(409, "Future events cannot be applied to the current date.")
    return day


def files(engine):
    from supplypulse.api.warehouse_files import CsvFile, import_batch

    for path in sorted(Path(os.getenv("LIVE_DROP", "/app/data/erp/live")).glob("*")):
        if path.is_symlink() or path.suffix.lower() not in {".csv", ".xlsx"} or not path.is_file():
            continue
        kind = path.stem.split("_")[0].lower()
        info = path.stat()
        if time.time() - info.st_mtime < 3:
            continue
        with path.open("rb") as f:
            raw = f.read(2_000_001)
        digest = hashlib.sha256(kind.encode() + b"\n" + raw).hexdigest()
        with engine.connect() as c:
            if c.scalar(text("SELECT 1 FROM serving.live_imports WHERE digest=:d"), dict(d=digest)):
                continue
        try:
            if kind not in {"suppliers", "orders", "shipments", "inventory", "demand"}:
                raise ValueError("Start filename with record type followed by an underscore.")
            result = import_batch(
                kind, "save", CsvFile(name=path.name, content=spreadsheet(raw)), SimpleNamespace(user="file_worker"), lambda: None
            )
            status = result["status"]
            note = " ".join(map(str, result["errors"]))[:200] or result.get("batch_id")
        except Exception as exc:
            status = "rejected"
            note = str(getattr(exc, "detail", type(exc).__name__))[:190]
        with engine.begin() as c:
            c.execute(
                text("""INSERT INTO serving.live_imports(digest,filename,kind,status,note)
                VALUES (:d,:f,:k,:s,:n) ON CONFLICT DO NOTHING"""),
                dict(d=digest, f=path.name, k=kind, s=status, n=note),
            )


def send_sales():
    """Standalone ERP process uses the authenticated API only. It has no database credentials."""
    url = os.environ["ERP_API_URL"] + "/v1"
    secret = os.environ["API_TOKEN"]
    if not secret:
        raise RuntimeError("Configure the service token")
    session = requests.Session()
    while True:
        try:
            if not session.headers.get("Authorization"):
                r = session.post(url + "/auth/login", json=dict(username="service", password=secret), timeout=20)
                r.raise_for_status()
                session.headers["Authorization"] = "Bearer " + r.json()["access_token"]
            r = session.get(url + "/continuous/sales-plan", timeout=15)
            if r.status_code == 401:
                session.headers.pop("Authorization", None)
            r.raise_for_status()
            plan = r.json()
            if plan["running"]:
                day = plan["date"]
                sales = [
                    dict(
                        component_id=p["component_id"],
                        warehouse_id=p["warehouse_id"],
                        units=1
                        + int(hashlib.sha256(f"{day}-{p['component_id']}-{p['warehouse_id']}".encode()).hexdigest()[:3], 16) % 3,
                    )
                    for p in plan["items"]
                ]
                if sales:
                    r = session.post(
                        url + "/continuous/sales", json=dict(reference="sales-" + day, date=day, items=sales), timeout=45
                    )
                    r.raise_for_status()
                    logging.info("ERP batch %s %s", day, r.json()["status"])
        except (requests.RequestException, ValueError, KeyError) as exc:
            logging.warning("ERP retry on next poll (%s)", type(exc).__name__)
        time.sleep(5)


def sale(tx, body, user):
    from fastapi import HTTPException

    from supplypulse.streaming.control import sales_pending

    automatic = body.reference.startswith("sales-")
    if automatic and user != "service":
        raise HTTPException(403, "The sales- prefix is reserved for the synthetic ERP service.")
    tx.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
    digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    existing = tx.scalar(
        text("SELECT digest FROM serving.live_imports WHERE filename=:r AND kind='sale'"), dict(r=body.reference)
    )
    if existing:
        if existing != digest:
            raise HTTPException(409, "This reference already has different sales.")
        return {"status": "duplicate"}
    if body.date != tx.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily")):
        raise HTTPException(409, "Refresh the operating date.")
    if automatic and (body.reference != f"sales-{body.date}" or not sales_pending(tx, body.date)):
        raise HTTPException(409, "No matching ERP sales batch is expected.")
    if len({(i.component_id, i.warehouse_id) for i in body.items}) != len(body.items):
        raise HTTPException(422, "Only one line per stockpoint is allowed.")
    shortage = 0
    for item in body.items:
        p = dict(item.model_dump(), day=body.date)
        where = "WHERE date=:day AND component_id=:component_id AND warehouse_id=:warehouse_id"
        opening = tx.scalar(text("SELECT on_hand FROM dwh.fact_inventory_daily " + where), p)
        if opening is None:
            raise HTTPException(422, "Unknown stockpoint")
        shortage += max(0, item.units - opening)
        tx.execute(text("UPDATE dwh.fact_inventory_daily SET on_hand=greatest(0,on_hand-:units) " + where), p)
        tx.execute(
            text("""INSERT INTO dwh.fact_demand_daily(date,warehouse_id,component_id,demand_qty,promo_flag,source)
            VALUES (:day,:warehouse_id,:component_id,:units,false,'synthetic_sales')
            ON CONFLICT(date,warehouse_id,component_id) DO UPDATE SET demand_qty=dwh.fact_demand_daily.demand_qty+:units"""),
            p,
        )
    tx.execute(
        text("""INSERT INTO serving.live_imports(digest,filename,kind,status,note)
        VALUES (:d,:r,'sale','imported',:note)"""),
        dict(
            d=digest,
            r=body.reference,
            note=f"{user} · {len(body.items)} lines · {sum(i.units for i in body.items)} requested · {shortage} units short",
        ),
    )
    # Mark the sales batch complete before computing the briefing in this transaction.
    scores = rescore(tx, body.date)
    return dict(status="imported", shortage=shortage, scores=scores)
