"""Vercel serverless ASGI entrypoint serving both FastAPI (/v1/*) and Plotly Dash (/)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ["API_BASE_URL"] = "asgi://local"
os.environ.setdefault("ENVIRONMENT", "demo")
os.environ.setdefault("MODEL_OUTPUT_DIR", "/tmp/supplypulse_models")

from starlette.middleware.wsgi import WSGIMiddleware  # noqa: E402

from supplypulse.api.main import app as fastapi_app  # noqa: E402
from supplypulse.dashboard.app import app as dash_app  # noqa: E402
from supplypulse.dashboard.app import set_local_asgi_app  # noqa: E402

set_local_asgi_app(fastapi_app)
fastapi_app.mount("/", WSGIMiddleware(dash_app.server))

app = fastapi_app
