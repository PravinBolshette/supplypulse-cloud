"""Fetch public observations outside the scoring transaction. Publish only as knowledge becomes eligible."""

import hashlib
import io
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from threading import Lock
from xml.etree import ElementTree

import pandas as pd
import requests
from sqlalchemy import text

from supplypulse.ingestion.indicators_loader import parse_gscpi
from supplypulse.ingestion.portwatch_loader import add_activity_columns
from supplypulse.ingestion.weather_api import parse_daily_payload

ARCGIS = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
FED = "https://www.newyorkfed.org/medialibrary/research/interactives/gscpi/downloads/gscpi_data.xlsx"
PINK = "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx"
LIMITS = {
    "Weather": 3,
    "PortWatch ports": 14,
    "PortWatch chokepoints": 14,
    "World Bank LPI": 1826,
    "NY Fed GSCPI": 65,
    "Commodity prices": 65,
    "News": 7,
}


def fetch(url, **params):
    try:
        token = os.getenv("PORTWATCH_TOKEN") if url.startswith(ARCGIS) else None
        options = {"headers": {"X-Esri-Authorization": "Bearer " + token}, "allow_redirects": False} if token else {}
        response = requests.get(url, params=params, timeout=(5, 22), **options)
    except requests.ReadTimeout:
        # The LPI query can take longer when World Bank builds a fresh result.
        if not url.startswith("https://api.worldbank.org/"):
            raise
        response = requests.get(url, params=params, timeout=(5, 60))
    response.raise_for_status()
    if len(response.content) > 12_000_000:
        raise ValueError("Oversized public response")
    return response


def weather(locations, today, days=30):
    rows = []
    for start in range(0, len(locations), 20):
        group = locations[start : start + 20]
        payload = fetch(
            "https://api.open-meteo.com/v1/forecast",
            latitude=",".join(str(round(r.lat, 2)) for r in group),
            longitude=",".join(str(round(r.lon, 2)) for r in group),
            daily="temperature_2m_mean,precipitation_sum,wind_speed_10m_max",
            past_days=days,
            forecast_days=1,
        ).json()
        for r, item in zip(group, payload if isinstance(payload, list) else [payload], strict=True):
            daily = item["daily"]
            df = parse_daily_payload(item, "WX-" + r.kind + "-" + r.id)
            for i, row in df.iterrows():
                if row.record_date >= today or any(
                    daily[k][i] is None for k in ("temperature_2m_mean", "precipitation_sum", "wind_speed_10m_max")
                ):
                    continue
                rows.append(
                    dict(
                        day=str(row.record_date),
                        location=row.location_id,
                        kind=r.kind,
                        id=r.id,
                        rain=float(row.precip_mm),
                        wind=float(row.wind_kmh),
                        temp=float(row.temp_c),
                        severe=bool(row.severe_weather_flag),
                    )
                )
    return rows


class PortWatchAccessRequired(ValueError):
    """The provider now requires authorization for this layer."""


class PortWatchRateLimit(ValueError):
    """ArcGIS may return a quota error in an HTTP 200 response."""

    def __init__(self, message="PortWatch quota exceeded", wait=65):
        super().__init__(message)
        self.wait = wait


def ports(ids, choke, days=1):
    field = "n_total" if choke else "portcalls"
    layer = "Daily_Chokepoints_Data" if choke else "Daily_Ports_Data"
    ids = [i for i in ids if re.fullmatch(("chokepoint" if choke else "port") + r"\d+", i)]
    if not ids:
        return []
    url = ARCGIS + layer + "/FeatureServer/0/query"
    result = []
    # Bound the server scan as well as the response. Sorting the full port history
    # can exhaust the ArcGIS request budget even for a small result set.
    # Allow a month of publication lag on top of the shifted baseline window.
    # The service has one row per location and day, capped at 1,000 per page.
    per_id = days + 102 + 30
    size = min(6, max(1, 1000 // per_id))
    today = datetime.now(timezone.utc).date()
    since = today - timedelta(days=per_id - 1)
    for start in range(0, len(ids), size):
        group = ids[start : start + size]
        clause = "portid IN (" + ",".join("'" + p + "'" for p in group) + f") AND date BETWEEN '{since}' AND '{today}'"
        try:
            data = fetch(
                url,
                where=clause,
                outFields="portid,date," + field,
                resultRecordCount=len(group) * per_id,
                returnGeometry="false",
                f="json",
            ).json()
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                delay = exc.response.headers.get("Retry-After", "")
                raise PortWatchRateLimit(wait=max(65, int(delay)) if delay.isdigit() else 65) from exc
            raise
        if data.get("error"):
            if isinstance(data["error"], dict) and data["error"].get("code") == 429:
                raise PortWatchRateLimit("PortWatch quota exceeded")
            if isinstance(data["error"], dict) and data["error"].get("code") in (498,499):
                raise PortWatchAccessRequired("PortWatch requires a valid access token")
            raise ValueError("PortWatch query rejected")
        if data.get("exceededTransferLimit"):
            raise ValueError("Incomplete PortWatch page")
        records = [
            dict(pid=r["portid"], record_date=str(r["date"])[:10], calls=int(r[field]))
            for r in (x["attributes"] for x in data["features"])
            if r.get(field) is not None and r["portid"] in group
        ]
        if not records:
            continue
        frame = add_activity_columns(pd.DataFrame(records), "pid", "calls")
        for r in frame.groupby("pid").tail(days).itertuples():
            if pd.notna(r.pct_vs_baseline):
                result.append(dict(day=r.record_date, id=r.pid, calls=r.calls, pct=float(r.pct_vs_baseline)))
    return result


def indicators(countries):
    countries = ";".join(c for c in countries if re.fullmatch("[A-Z]{3}", c))
    if not countries:
        return []
    data = fetch(
        "https://api.worldbank.org/v2/country/" + countries + "/indicator/LP.LPI.OVRL.XQ", format="json", mrnev=10, per_page=1000
    ).json()[1]
    return [
        dict(day=r["date"] + "-12-31", country=r["countryiso3code"], code="LP.LPI.OVRL.XQ", value=float(r["value"]))
        for r in data
        if r["value"] is not None and r["countryiso3code"] in countries.split(";")
    ]


_excel_lock = Lock()


def _read_workbook(url, **options):
    content = fetch(url).content
    # Fetch in parallel, but initialize and run the shared Excel reader serially.
    with _excel_lock:
        return pd.read_excel(io.BytesIO(content), **options)


def pressure(months=24):
    frame = parse_gscpi(_read_workbook(FED, sheet_name="GSCPI Monthly Data", header=None))
    return [
        dict(day=str(row.record_date), country="WLD", code="GSCPI", value=float(row.value))
        for row in frame.sort_values("record_date").tail(months).itertuples()
    ]


def commodities(months=24):
    page = fetch("https://www.worldbank.org/en/research/commodity-markets").text
    found = re.search(r"https://thedocs\.worldbank\.org/en/doc/[a-zA-Z0-9-]+/related/CMO-Historical-Data-Monthly\.xlsx", page)
    df = _read_workbook(found.group() if found else PINK, sheet_name="Monthly Prices", header=4)
    rows = []
    for name, code, category in [
        ("Copper", "COMM_COPPER", "Metals"),
        ("Aluminum", "COMM_ALUMINUM", "Metals"),
        ("Crude oil, Brent", "COMM_CRUDE_OIL", "Plastics and Chemicals"),
    ]:
        series = pd.to_numeric(df[name], errors="coerce").dropna()
        for i in range(max(1, len(series) - months), len(series)):
            stamp = datetime.strptime(str(df.iloc[series.index[i], 0]), "%YM%m")
            rows.append(
                dict(
                    day=str((stamp + pd.offsets.MonthEnd()).date()),
                    id=code,
                    name=name,
                    category=category,
                    price=float(series.iloc[i]),
                    change=float(100 * (series.iloc[i] / series.iloc[i - 1] - 1)),
                )
            )
    return rows


def headlines():
    body = fetch(
        "https://news.google.com/rss/search",
        q='"port strike" OR "port closure" OR "shipping disruption" when:7d',
        hl="en-US",
        gl="US",
        ceid="US:en",
    ).content
    if b"<!DOCTYPE" in body.upper():
        raise ValueError("Unsupported feed")
    rows = []
    for item in ElementTree.fromstring(body).findall("./channel/item")[:12]:
        title = item.findtext("title", "").strip()[:220]
        if title:
            rows.append(
                dict(
                    day=str(parsedate_to_datetime(item.findtext("pubDate")).date()),
                    title=title,
                    id=hashlib.sha256(title.encode()).hexdigest(),
                    url=item.findtext("link", ""),
                )
            )
    return rows


def latest(rows):
    # Only the most recent observation per entity enters the live feed.
    values = {}
    for row in rows:
        key = tuple(row.get(k) for k in ("kind", "id", "country", "code"))
        if key not in values or row["day"] > values[key]["day"]:
            values[key] = row
    return list(values.values())


def refresh(engine, force=False, *, archive_only=False, names=None):
    """Archive an extended window on request without publishing it to the live feed."""
    days, months = (90, 120) if archive_only else (30, 24)
    today = datetime.now(timezone.utc).date()
    with engine.connect() as conn:
        # Public lookups only use the coordinates of this synthetic workspace.
        locations = conn.execute(
            text("""SELECT 'warehouse' kind, warehouse_id id,lat,lon FROM dwh.dim_warehouse
            WHERE lat IS NOT NULL AND lon IS NOT NULL
            UNION ALL SELECT 'supplier',supplier_id,lat,lon FROM dwh.dim_supplier WHERE lat IS NOT NULL AND lon IS NOT NULL
            AND (source IS NULL OR source='synthetic_case')
            ORDER BY kind,id""")
        ).all()
        ids = conn.scalars(text("SELECT port_or_chokepoint_id FROM dwh.dim_port_chokepoint ORDER BY 1")).all()
        countries = conn.scalars(
            text("""SELECT DISTINCT country_iso3 FROM dwh.dim_supplier WHERE country_iso3 IS NOT NULL
                    AND (source IS NULL OR source='synthetic_case') ORDER BY 1""")
        ).all()
        recent = set(
            conn.scalars(
                text("""SELECT name FROM serving.live_sources WHERE attempted_at>
            now()-CASE WHEN status='error' THEN interval '30 minutes' ELSE interval '6 hours' END""")
            )
        )
    tasks = {
        "Weather": lambda: weather(locations, today, days),
        "PortWatch ports": lambda: ports(ids, False, days),
        "PortWatch chokepoints": lambda: ports(ids, True, days),
        "World Bank LPI": lambda: indicators(countries),
        "NY Fed GSCPI": lambda: pressure(months),
        "Commodity prices": lambda: commodities(months),
        "News": headlines,
    }

    if archive_only:
        # LPI already returns the available survey rounds. News is a recent RSS feed.
        for name in ("News", "World Bank LPI"):
            del tasks[name]

    def update(name):
        try:
            try:
                history = tasks[name]()
            except PortWatchRateLimit as error:
                # Allow one quota window to pass. Persistent failures stay visible.
                if error.wait > 120:
                    raise
                time.sleep(error.wait)
                history = tasks[name]()
            rows = latest(history)
            observed = max(date.fromisoformat(r["day"]) for r in rows)
            if observed > today:
                raise ValueError("Future observation")
            status = "stale" if (today - observed).days > LIMITS[name] else "ready"
            payload = json.dumps(rows, allow_nan=False)
            with engine.begin() as c:
                inserted = c.execute(
                    text("""INSERT INTO serving.public_history(name,observed,first_seen,item)
                    SELECT :name,(r->>'day')::date,now(),r FROM jsonb_array_elements(CAST(:records AS jsonb)) r
                    ON CONFLICT DO NOTHING"""),
                    dict(name=name, records=json.dumps(history, allow_nan=False)),
                )
                if archive_only:
                    if inserted.rowcount:
                        c.execute(text("INSERT INTO serving.live_changes DEFAULT VALUES ON CONFLICT DO NOTHING"))
                    return name, "archived", inserted.rowcount
                c.execute(
                    text("""INSERT INTO serving.live_sources(name,succeeded_at,observed,eligible,status,records)
                    VALUES (:name,now(),:observed,:today,:status,CAST(:data AS jsonb))
                    ON CONFLICT(name) DO UPDATE SET attempted_at=now(),succeeded_at=now(),
                    observed=excluded.observed,status=excluded.status,reason=NULL,
                    eligible=CASE WHEN live_sources.records=excluded.records THEN live_sources.eligible ELSE excluded.eligible END,
                    applied=CASE WHEN live_sources.records=excluded.records THEN live_sources.applied END,
                    applied_count=CASE WHEN live_sources.records=excluded.records THEN live_sources.applied_count ELSE 0 END,
                    records=excluded.records"""),
                    dict(name=name, observed=observed, today=today, status=status, data=payload),
                )
            return name, status, len(rows)
        except Exception as exc:
            reason = type(exc).__name__ + (
                " " + str(exc.response.status_code) if getattr(exc, "response", None) is not None else ""
            )
            if isinstance(exc, PortWatchAccessRequired):
                reason = "PortWatch requires an access token"
            elif reason == "HTTPError 429":
                reason = "Provider rate limit (429)"
            if archive_only:
                return name, reason, 0
            with engine.begin() as c:
                c.execute(
                    text("""INSERT INTO serving.live_sources(name,status,reason) VALUES (:n,'error',:r)
                    ON CONFLICT(name) DO UPDATE SET attempted_at=now(),status='error',reason=excluded.reason"""),
                    dict(n=name, r=reason),
                )
            return name, reason, 0

    due = [n for n in tasks if (names is None or n in names) and (archive_only or force or n not in recent)]
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(update, due))


def apply_available(conn, day):
    """Apply eligible observations once. Headlines are context only, never automatic risk evidence."""
    sources = (
        conn.execute(
            text("""SELECT * FROM serving.live_sources
        WHERE eligible<=:day AND applied IS NULL AND status='ready' AND name<>'News' FOR UPDATE"""),
            dict(day=day),
        )
        .mappings()
        .all()
    )
    total = 0
    for src in sources:
        written = 0
        for row in src.records:
            if not 0 <= (day - date.fromisoformat(row["day"])).days <= LIMITS[src.name]:
                continue
            p = dict(row, known=src.eligible, name=src.name)
            if src.name == "Weather":
                # Coordinates are already available inside the synthetic master data.
                table, key = ("dim_warehouse", "warehouse_id") if row["kind"] == "warehouse" else ("dim_supplier", "supplier_id")
                conn.execute(
                    text(f"""INSERT INTO dwh.dim_weather_location(location_id,label,lat,lon)
                    SELECT :location,:id,lat,lon FROM dwh.{table} WHERE {key}=:id ON CONFLICT DO NOTHING"""),
                    p,
                )
                conn.execute(
                    text("""INSERT INTO dwh.dim_location_link(entity_type,entity_id,weather_location_id,distance_km)
                    VALUES (:kind,:id,:location,0) ON CONFLICT DO NOTHING"""),
                    p,
                )
                sql = """INSERT INTO dwh.fact_weather_daily(record_date,available_date,location_id,precip_mm,wind_kmh,
                    temp_c,severe_weather_flag,source,fetched_at) VALUES (:day,:known,:location,:rain,:wind,:temp,
                    :severe,'Open-Meteo Live API',:fetched)"""
            elif src.name.startswith("PortWatch"):
                sql = """INSERT INTO dwh.fact_port_activity(record_date,available_date,port_or_chokepoint_id,transit_calls,
                    pct_vs_baseline,source,fetched_at) VALUES (:day,:known,:id,:calls,:pct,'IMF PortWatch',:fetched)"""
            elif src.name == "Commodity prices":
                sql = """INSERT INTO dwh.fact_commodity_prices(commodity_id,commodity_name,category,record_date,
                    available_date,price_usd,price_change_30d_pct,source) VALUES (:id,:name,:category,:day,:known,:price,:change,'World Bank Pink Sheet')"""
                p["name"] = row["name"]
            else:
                sql = """INSERT INTO dwh.fact_indicators(country_iso3,indicator_code,record_date,available_date,value,source)
                    VALUES (:country,:code,:day,:known,:value,:name)"""
            # Correct a revised measurement on the day it became known. Never
            # rewrite earlier days' inputs with a later publication.
            conflict = " ON CONFLICT DO NOTHING"
            if src.name == "Weather":
                conflict = """ ON CONFLICT (record_date,location_id) DO UPDATE SET
                    precip_mm=excluded.precip_mm,wind_kmh=excluded.wind_kmh,temp_c=excluded.temp_c,
                    severe_weather_flag=excluded.severe_weather_flag, fetched_at=excluded.fetched_at
                    WHERE fact_weather_daily.available_date=excluded.available_date
                      AND fact_weather_daily.source=excluded.source
                      AND (fact_weather_daily.precip_mm,fact_weather_daily.wind_kmh,fact_weather_daily.temp_c,
                           fact_weather_daily.severe_weather_flag) IS DISTINCT FROM
                          (excluded.precip_mm,excluded.wind_kmh,excluded.temp_c,excluded.severe_weather_flag)"""
            elif src.name.startswith("PortWatch"):
                conflict = """ ON CONFLICT (record_date,port_or_chokepoint_id) DO UPDATE SET
                    transit_calls=excluded.transit_calls,pct_vs_baseline=excluded.pct_vs_baseline,
                    fetched_at=excluded.fetched_at
                    WHERE fact_port_activity.available_date=excluded.available_date
                      AND fact_port_activity.source=excluded.source
                      AND (fact_port_activity.transit_calls,fact_port_activity.pct_vs_baseline)
                          IS DISTINCT FROM (excluded.transit_calls,excluded.pct_vs_baseline)"""
            written += conn.execute(text(sql + conflict), dict(p, fetched=src.succeeded_at)).rowcount
        total += written
        conn.execute(
            text("UPDATE serving.live_sources SET applied=:day,applied_count=:n WHERE name=:name"),
            dict(day=day, n=written, name=src.name),
        )
    return total


def apply_ready(engine):
    """Drain committed publications even when the simulator is paused or a fetch failed."""
    from supplypulse.streaming.erp import active, rescore

    if not active():
        return
    with engine.begin() as conn:
        if not conn.scalar(text("""SELECT EXISTS(SELECT 1 FROM serving.live_sources
            WHERE applied IS NULL AND status='ready' AND name<>'News'
            AND eligible <= (SELECT max(date) FROM dwh.fact_inventory_daily))""")):
            return
        conn.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
        day = conn.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        if day and apply_available(conn, day):
            return rescore(conn, day)
