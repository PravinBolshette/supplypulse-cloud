"""Per-user case history. Only mark notices the user has actually loaded."""

from dash import Input, Output, State, callback_context, dcc, html

from supplypulse.dashboard import planning


def bell():
    return html.Details(
        [
            html.Summary("🔔 Updates", id="case-bell", style={"cursor": "pointer", "whiteSpace": "nowrap"}),
            dcc.Interval(id="case-timer", interval=10000),
            dcc.Store(id="case-ids"),
            dcc.Store(id="case-page"),
            html.Div(
                [
                    html.Strong("Case updates"),
                    html.Div(
                        [
                            html.Button(label, id="case-" + key, className="sp-btn sp-btn-outline")
                            for key, label in [("read", "Mark displayed as read"), ("latest", "Latest"), ("older", "Older")]
                        ],
                        className="planner-buttons",
                    ),
                    html.Div(id="case-items"),
                ],
                className="sp-card",
                style={
                    "position": "absolute",
                    "right": "12px",
                    "top": "100%",
                    "padding": "16px",
                    "width": "min(490px,94vw)",
                    "maxHeight": "70vh",
                    "overflowY": "auto",
                    "zIndex": 200,
                    "background": "white",
                },
            ),
        ],
        className="case-inbox",
    )


def evidence(api, aid):
    data = api(f"/v1/case-updates?aid={int(aid)}")
    if data.get("_error"):
        return html.P("Case updates temporarily unavailable.")
    return (
        html.Div([html.Strong("Case updates"), html.Ul([html.Li(f"{r['day']} · {r['message']}") for r in data["items"][:10]])])
        if data.get("items")
        else None
    )


def register(app, api):
    @app.callback(
        Output("case-bell", "children"),
        Output("case-items", "children"),
        Output("case-ids", "data"),
        Output("case-page", "data"),
        Output("case-older", "disabled"),
        Input("case-timer", "n_intervals"),
        Input("case-read", "n_clicks"),
        Input("case-latest", "n_clicks"),
        Input("case-older", "n_clicks"),
        State("case-ids", "data"),
        State("case-page", "data"),
    )
    def refresh(_, read, latest, older, ids, before):
        trigger = callback_context.triggered_id
        error = None
        if trigger == "case-read" and ids:
            error = api("/v1/case-updates/read", method="post", json=ids).get("_error")
        if trigger == "case-latest":
            before = None
        if trigger == "case-older" and ids:
            before = min(ids)
        top = api("/v1/case-updates")
        data = api("/v1/case-updates", params={"before": before}) if before else top
        if data.get("_error") or top.get("_error"):
            return "🔔 Updates", "Updates unavailable. Retrying…", [], before, True
        items = data["items"]
        content = [html.P("Could not mark notices as read.")] if error else []
        for r in items:
            identity = " · ".join(filter(None, [str(r["day"]), r["entity_id"], r["warehouse_id"]]))
            content.append(
                html.Div(
                    [planning.link(f"#{r['alert_id']} · {identity}", "alerts", alert_id=r["alert_id"]), html.P(r["message"])],
                    style={
                        "padding": "10px",
                        "borderBottom": "1px solid #d1dedb",
                        "background": "white" if r["seen"] else "#e3f6f1",
                        "fontWeight": 400 if r["seen"] else 600,
                    },
                )
            )
        return (
            f"🔔 Updates ({top['unread']})",
            content or "No case updates on this page.",
            [r["id"] for r in items],
            before,
            len(items) < 50,
        )
