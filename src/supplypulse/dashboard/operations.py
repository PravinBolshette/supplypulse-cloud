"""Admin-only synthetic operations panel. Refresh the log independently of the form."""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from dash import Input, Output, State, callback_context, dcc, html, no_update

URL = "/v1/streaming/business"


def local(value):
    return (
        datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %H:%M:%S")
        if value
        else "Waiting"
    )


def panel(api):
    if os.environ["OPERATING_MODE"] == "history":
        return None
    data = api(URL)
    if "config" not in data:
        return html.P(data.get("_error", "Waiting for the event worker"))
    cfg = data["config"]

    def field(key, label, options=None):
        value = cfg[key]
        control = (
            dcc.Dropdown(id="ops-" + key, options=options, value=value, clearable=False)
            if options
            else dcc.Input(id="ops-" + key, type="number", min=0, max=100, step=1, value=value)
        )
        return html.Div([html.Strong(label), control])

    return html.Section(
        [
            html.H3("Synthetic operations · Kafka"),
            html.P(
                "Each interval checks for eligible operations at up to 1 (light), 3 (normal) or 5 (busy) distinct stockpoints. Orders and shipments take priority. Extra sales are limited to 25% of typical daily use per stockpoint, rounded up. Real-time mode spreads that allowance across the day (IST)."
            ),
            html.Div(
                [
                    field(
                        "warehouse",
                        "Warehouse",
                        [{"label": "All warehouses", "value": ""}] + [{"label": w, "value": w} for w in data["warehouses"]],
                    ),
                    field("seconds", "Interval", [{"label": f"{n} seconds", "value": n} for n in (30, 60, 300)]),
                    field("intensity", "Activity level", ["light", "normal", "busy"]),
                    field("reliability", "On-time chance (%)"),
                    field("disruption", "Disruption chance (%)"),
                ],
                style={"display": "grid", "gridTemplateColumns": "repeat(auto-fit,minmax(170px,1fr))", "gap": "12px"},
            ),
            html.Div(
                [
                    html.Button("Start / apply settings", id="ops-start", className="sp-btn sp-btn-primary"),
                    html.Button("Pause events", id="ops-stop", className="sp-btn sp-btn-outline"),
                ],
                className="planner-buttons",
            ),
            html.Div(id="ops-feedback", role="status"),
            dcc.Interval(id="ops-timer", interval=8000),
            html.Div(id="ops-log"),
            html.Details(
                [
                    html.Summary("Retry a failed operation"),
                    html.P("Enter the event ID from the log. Only failed events for this day and scope can be retried."),
                    dcc.Input(id="ops-id", placeholder="Failed event ID", style={"width": "min(390px,100%)"}),
                    html.Button("Retry", id="ops-retry", className="sp-btn sp-btn-outline"),
                ]
            ),
        ],
        className="sp-card",
        style={"padding": "20px", "marginBottom": "16px"},
    )


def table(headers, rows):
    return html.Div(
        html.Table(
            [
                html.Thead(html.Tr([html.Th(h) for h in headers])),
                html.Tbody(
                    [html.Tr([html.Td(x, style={"padding": "8px", "overflowWrap": "anywhere"}) for x in row]) for row in rows]
                ),
            ],
            style={"width": "100%", "textAlign": "left"},
        ),
        style={"overflow": "auto", "maxHeight": "340px"},
    )


def register(app, api):
    @app.callback(
        Output("ops-feedback", "children"),
        Input("ops-start", "n_clicks"),
        Input("ops-stop", "n_clicks"),
        Input("ops-retry", "n_clicks"),
        State("ops-warehouse", "value"),
        State("ops-seconds", "value"),
        State("ops-intensity", "value"),
        State("ops-reliability", "value"),
        State("ops-disruption", "value"),
        State("ops-id", "value"),
        prevent_initial_call=True,
    )
    def submit(start, stop, retry, w, s, i, r, d, key):
        if not callback_context.triggered[0]["value"]:
            return no_update
        action = callback_context.triggered_id
        if action == "ops-retry":
            from uuid import UUID

            try:
                key = str(UUID(str(key).strip()))
            except ValueError:
                return "Enter a valid failed event ID."
            result = api(URL + "/retry/" + key, method="post")
        else:
            cfg = dict(warehouse=w, seconds=s, intensity=i, reliability=r, disruption=d)
            if action == "ops-stop":
                cfg = api(URL).get("config")
                if not cfg:
                    return "Could not load settings. Try again."
            elif any(type(x) is not int or not 0 <= x <= 100 for x in (r, d)):
                return "Enter whole percentages between 0 and 100."
            result = api(URL, method="post", json=dict(cfg, enabled=action == "ops-start"))
        return result.get("message") or result.get("_error", "Update failed")

    @app.callback(Output("ops-log", "children"), Input("ops-timer", "n_intervals"), Input("ops-feedback", "children"))
    def log(*_):
        data = api(URL)
        if "config" not in data:
            return data.get("_error", "Reconnect to the worker")
        cfg = data["config"]
        state = "Paused" if not cfg["enabled"] else "Running" if data["running"] else "Waiting for simulation clock"
        rows = []
        for e in data["events"]:
            p = e["command"]
            rows.append(
                [
                    local(e["created"]),
                    e["day"],
                    p["kind"],
                    p["component_id"] + " · " + p["warehouse_id"],
                    e["state"],
                    e["note"] or "Queued",
                    e["id"],
                ]
            )
        jobs = [[j["job"], local(j["started"]), local(j["finished"]), j["result"]] for j in data["jobs"]]
        return [
            html.Strong(
                f"{state} · {cfg['warehouse'] or 'All warehouses'} · {cfg['seconds']}s · Worker {local(data['heartbeat'])} IST"
            ),
            html.P(data.get("activity"), role="status") if data.get("connected") else None,
            html.P("Worker heartbeat overdue. Check Kafka and the event worker.") if not data["connected"] else None,
            table(["Time IST", "Day", "Operation", "Stockpoint", "Status", "Result", "Event ID"], rows)
            if rows
            else html.P("No intraday operations yet."),
            html.H4("Airflow · real-time workspace") if os.environ["OPERATING_MODE"] == "real" else None,
            table(["Task", "Start IST", "Finish IST", "Latest result"], jobs)
            if jobs
            else html.P("Scheduled tasks run in the real-time workspace only."),
        ]
