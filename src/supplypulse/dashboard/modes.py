"""Operating mode controls and shared status for the local demo."""
import os

from dash import Input, Output, State, callback_context, dcc, html, no_update

from supplypulse.dashboard import operations


def panel(api):
    mode = os.environ["OPERATING_MODE"]
    simulation = mode == "simulation"
    return html.Section([
        html.H3("Operating mode"),
        html.P("Switching changes the workspace for everyone. Save your work first. All users must sign in again."),
        html.Div([
            dcc.Dropdown(id="mode-choice", options=[
                {"label": "Real-time · India calendar", "value": "real"},
                {"label": "Historical · 31 Oct 2026", "value": "history"},
                {"label": "Simulation · accelerated days", "value": "simulation"},
            ], value=mode, clearable=False, style={"minWidth": "285px"}),
            html.Button("Switch workspace", id="mode-switch", className="sp-btn sp-btn-primary"),
        ], style={"display": "flex", "gap": "12px", "flexWrap": "wrap"}),
        html.Div([
            html.P("Pause before switching or resetting. Reset starts a new copy of 31 Oct 2026 and keeps the previous database."),
            dcc.Dropdown(id="mode-speed", options=[{"label": f"{x} seconds per day", "value": x}
                                                   for x in (15, 30, 60, 120, 300)],
                         placeholder="Choose speed", style={"maxWidth": "300px"}),
            html.Button("Apply speed", id="mode-apply", className="sp-btn sp-btn-outline"),
            dcc.ConfirmDialogProvider(id="mode-reset", message="Create a new paused simulation? All users will sign in again.",
                                      children=html.Button("Reset simulation", className="sp-btn sp-btn-outline")),
            html.Button("Open original simulation", id="mode-original", className="sp-btn sp-btn-outline"),
        ], hidden=not simulation),
        html.Strong(id="mode-feedback", role="status"),
        operations.panel(api),
    ], className="sp-card", style={"padding": "20px", "marginBottom": "18px"})


def register(app, api):
    operations.register(app, api)
    @app.callback(Output("mode-feedback", "children"),
                  Input("mode-switch", "n_clicks"), Input("mode-apply", "n_clicks"),
                  Input("mode-reset", "submit_n_clicks"), Input("mode-original", "n_clicks"),
                  State("mode-choice", "value"), State("mode-speed", "value"), prevent_initial_call=True)
    def submit(switch, apply, reset, original, choice, speed):
        if not callback_context.triggered[0]["value"]:
            return no_update
        action = {"mode-switch": choice, "mode-apply": "speed", "mode-reset": "reset",
                  "mode-original": "original"}[callback_context.triggered_id]
        if action == "speed" and not speed:
            return "Choose a speed first."
        result = api("/v1/streaming/workspace/" + action, method="post",
                     params={"epoch": int(os.environ["MODE_EPOCH"]), "speed": speed or 60})
        return result.get("message") or result.get("_error", "Please try again.")

    @app.callback(Output("mode-status", "children"), Input("mode-clock", "n_intervals"))
    def stamp(_):
        info = api("/v1/streaming/workspace")
        if "day" not in info:
            return "Connecting to workspace…"
        suffix = ""
        if info["mode"] == "simulation":
            suffix = ("Running" if info["running"] else "Paused") + f" · {info['speed']} s/day"
        elif info["mode"] == "real" and info["day"] != info["today"]:
            suffix = "Catching up to " + info["today"]
        return "  ·  ".join(filter(None, [info["label"], "Synthetic factory", info["day"],
                                          "Last update " + info["updated"], suffix]))
