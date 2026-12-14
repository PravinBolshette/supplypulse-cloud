"""Display committed changes without rerouting users or replacing input forms."""

from datetime import date
from urllib.parse import parse_qs

from dash import Input, Output, State, dcc, html, no_update, set_props

from supplypulse.dashboard import planning


def display(user, page, body):
    return html.Div(
        [
            dcc.Store(id="live-signal"),
            dcc.Store(id="import-day"),
            dcc.Store(id="live-render"),
            dcc.Store(id="live-seen"),
            dcc.Interval(id="live-clock", interval=6000),
            html.Div(
                [
                    html.Div(id="live-notifications", role="status"),
                    html.Div(id="live-edit-warning", role="status"),
                    html.Details(
                        [
                            html.Summary("Inspect earlier stock and risk scores"),
                            html.P("Read-only history. The operating date and all actions stay on the current day."),
                            dcc.Input(id="history-date", type="text", placeholder="YYYY-MM-DD", debounce=True),
                            dcc.Input(id="history-warehouse", placeholder="All warehouses or ID", debounce=True),
                            html.Button("View history", id="history-go", className="sp-btn"),
                            html.Div(id="history-result", role="status"),
                        ]
                    ),
                ],
                className="sp-card live-bar",
            ),
            html.Div(body, id="live-page", **{"data-active": page}),
        ],
        className="live-workspace",
        key=page,
    )


def health(api, training=False):
    data = api("/v1/continuous/health")
    if "_error" in data:
        return planning.notice("Integration status unavailable. Check the services and database migration.")
    if training:
        recent = data["training"]
        if not recent:
            return planning.notice("Live model checks begin after the first simulated day.")
        report = recent[0]["report"]
        candidates = data["candidate"]
        error = f"{report['brier']:.4f}" if report["brier"] is not None else "pending"
        lines = [
            html.H3("Simulation monitoring · " + recent[0]["as_of_date"]),
            html.P(
                f"{report['days']} simulated days · {report['matured_rows']} completed 14-day outcomes · "
                f"Stockout Brier score {error}"
            ),
            html.P(
                "The Brier score measures probability error. Lower is better. Historical outcomes here include synthetic records."
            ),
        ]
        for row in data.get("served", []):
            lines.append(html.P(f"Serving {row['model_version']} · {row['points']} stockpoints on {row['as_of_date']}"))
        if candidates:
            result = candidates[0]["candidate"]
            lines.append(
                html.P(
                    f"Latest stockout candidate · {candidates[0]['as_of_date']} · {result['train_rows']} training cases · "
                    f"{result['test_rows']} later test cases · Candidate {result['candidate_brier']:.4f} · "
                    f"Model at evaluation {result['current_brier']:.4f}."
                )
            )
            decision = result.get("decision")
            if decision:
                label = {
                    "promote": "Use the new model",
                    "retain": "Keep the active model",
                    "rollback": "Restore the packaged model",
                }[decision]
                lines.append(html.P(f"{label} from {result['effective_from']} · {result['reason']}."))
            else:
                lines.append(html.P("This comparison predates automatic selection."))
        else:
            lines.append(
                html.P("Candidate training starts after 21 simulated days with enough labeled examples of both outcomes.")
            )
        for row in data.get("active_delays", []):
            lines.append(html.P(f"{row['task'].title()} model in use · {row['model_version']}"))
        for row in data.get("delays", []):
            item = row["result"]
            lines.append(html.P(
                f"{row['task'].title()} review on {row['as_of_date']} · {item['train_rows']} training cases · "
                f"{item['test_rows']} test cases ({item['positives']} positive) · "
                f"{item['decision'].title()} from {row['effective_from']} · {item['reason']}."
            ))
            if "candidate_brier" in item:
                lines.append(html.P(f"Candidate error {item['candidate_brier']:.4f} · "
                                    f"Active {item['current_brier']:.4f} · Packaged {item['original_brier']:.4f}"))
        return html.Section(lines, className="sp-card")
    rows = []
    links = []
    for row in data["sources"]:
        state = row["status"]
        if state == "error":
            state = "Failed · " + str(row["reason"])
        elif row["name"] == "News":
            state = "Context only" if state == "ready" else state
        elif state == "ready":
            state = (
                ("Applied " + row["applied"] if row["applied_count"] else "No new eligible rows")
                if row["applied"]
                else "Waiting for eligible day"
            )
        rows.append(
            [
                row["name"],
                state,
                row["observed"] or "No observation",
                row["eligible"] or "Pending",
                row["records"],
                (row["succeeded_at"] or "Never")[:19],
                row["attempted_at"][:19],
            ]
        )
        for item in row["headlines"]:
            if item["url"].startswith("https://news.google.com/"):
                links.append(
                    html.Li(
                        html.A(item["day"] + " · " + item["title"], href=item["url"], target="_blank", rel="noopener noreferrer")
                    )
                )
    missing = ", ".join(r["supplier_id"] for r in data["missing"])
    return html.Section(
        [
            html.H3("Public feed updates"),
            html.P(
                "The simulation uses observations only after their first download date. News is for investigation only. Times are UTC."
            ),
            planning.grid(
                ["Source", "State", "Latest observation", "Eligible from", "Rows", "Last success", "Last attempt"], rows
            )
            if rows
            else html.P("No public fetch recorded. Check the integration worker and PUBLIC_SYNC."),
            html.P(
                "Last weather download · " + " · ".join(f"{r['covered']} of {r['total']} {r['kind']}s" for r in data["weather"])
            )
            if data.get("weather") and any(r["name"] == "Weather" for r in data["sources"])
            else None,
            html.P("Weather coordinates missing for " + missing) if missing else None,
            html.Details([html.Summary("Recent public headlines"), html.Ul(links)]) if links else None,
            html.H3("Public observation history"),
            planning.grid(["Source", "Earliest", "Latest", "Archived observations", "Revisions"],
                          [[r["name"], r["first_day"], r["last_day"], r["observations"], r.get("versions", r["observations"]) - r["observations"]]
                           for r in data.get("history", [])]) if data.get("history") else html.P("Awaiting first download."),
            html.H3("Automatic file imports and ERP sales"),
            planning.grid(
                ["File or reference", "Type", "Status", "Result", "Checked (UTC)"],
                [[r["filename"], r["kind"], r["status"], r["note"], r["checked_at"][:19]] for r in data["imports"]],
            )
            if data["imports"]
            else html.P("Waiting for files or sales."),
        ],
        className="sp-card",
    )


def register(app, api, profile, pages):
    @app.callback(Output("live-signal", "data"), Output("live-notifications", "children"), Input("live-clock", "n_intervals"))
    def pulse(_):
        data = api("/v1/continuous/status")
        if "_error" in data:
            return no_update, "Live updates interrupted. Retrying…"
        notices = [html.Span("Operating date " + data["day"] + " · Checking for updates every 6 seconds")]
        if data.get("pending"):
            notices.append(html.Span(" · Waiting for the synthetic ERP sales batch"))
        if data["critical"]:
            count = len(data["critical"])
            notices.append(html.Strong(f" · {count} critical alert{'s' if count != 1 else ''} "))
            notices.extend(
                dcc.Link(f"#{a['alert_id']} {a['entity_id']} ", href=f"/app/alerts?alert_id={a['alert_id']}")
                for a in data["critical"][:5]
            )
        return data, notices

    app.clientside_callback(
        """function(signal, seen) {
            const skip=window.dash_clientside.no_update;
            if (!signal || signal.version === seen) return [skip,skip,skip];
            const page=document.querySelector('#live-page');
            if (!page) return [skip,skip,skip];
            const editing=page.querySelector('textarea:focus, input:focus, [contenteditable=true]:focus') ||
                [...page.querySelectorAll('textarea,input')].some(i=>i.value && i.closest('#alert-detail, #record-decision, #stock-body') &&
                    !['hidden','checkbox','radio'].includes(i.type) && !i.closest('[role=combobox], .dash-dropdown') &&
                    (i.dataset.edited==='yes' || i.tagName==='TEXTAREA')) ||
                page.querySelector('#bulk-ack-ids input:checked') ||
                [...page.querySelectorAll('.dash-filter input')].some(i=>i.dataset.edited==='yes' && i.value);
            if (editing && seen) return [skip,skip,'New data available. Finish or clear your entry to refresh this view.'];
            return [seen ? signal : skip,signal.version,''];
        }""",
        Output("live-render", "data"),
        Output("live-seen", "data"),
        Output("live-edit-warning", "children"),
        Input("live-signal", "data"),
        State("live-seen", "data"),
    )

    app.clientside_callback(
        """function(signal, day) {
            if (!signal || signal.day === day) return window.dash_clientside.no_update;
            return signal.day;
        }""",
        Output("import-day", "data"), Input("live-signal", "data"), State("import-day", "data"),
    )

    @app.callback(
        Output("live-page", "children"),
        Input("live-render", "data"),
        State("url", "pathname"),
        State("url", "search"),
        State("sup-pick", "value", allow_optional=True),
        State("btn-sim", "n_clicks", allow_optional=True),
        State("health-reports", "id", allow_optional=True),
        prevent_initial_call=True,
    )
    def update(signal, path, search, supplier, ran, health_reports=None):
        page = (path or "").rstrip("/").split("/")[-1]
        if not signal or page not in pages or page in {"overview", "imports", "admin"}:
            return no_update
        user = profile()
        _, _, permission, render = pages[page]
        if not user or permission not in user.get("permissions", []):
            return planning.notice("Sign in again to refresh this view.")
        if page == "health" and health_reports:
            return render(user, refresh_sections=True)
        if page == "alerts":
            set_props("alerts-refresh-trigger", {"data": int(signal["version"].split("-")[0]) + 1000000})
            return no_update
        if page == "inventory":
            set_props("stock-live", {"data": signal["version"]})
            set_props("stock-date", {"children": "Snapshot " + signal["day"]})
            return no_update
        if page == "scenarios":
            if ran:
                set_props("scenario-live", {"data": signal["version"]})
            return no_update
        selection = {k: v[0] for k, v in parse_qs((search or "").lstrip("?")).items()}
        if page == "suppliers" and supplier:
            selection["supplier_id"] = supplier
        return render(dict(user, selection=selection))

    @app.callback(
        Output("history-result", "children"),
        Input("history-go", "n_clicks"),
        State("history-date", "value"),
        State("history-warehouse", "value"),
        prevent_initial_call=True,
    )
    def history(_, day, warehouse):
        try:
            date.fromisoformat(day or "")
        except ValueError:
            return "Enter a date in YYYY-MM-DD format."
        r = api(planning.url("/v1/continuous/history", day=day, warehouse=(warehouse or "").strip() or None))
        if "_error" in r:
            return "History could not be loaded."
        if not r["rows"]:
            return "No stored scores for that date and warehouse."
        fields = ["warehouse_id", "component_id", "level", "score", "on_hand", "safety_stock", "cover_days"]
        return planning.grid(
            ["Warehouse", "Component", "Risk", "Score", "On hand", "Safety stock", "Cover (days)"],
            [[x[k] for k in fields] for x in r["rows"]],
        )
