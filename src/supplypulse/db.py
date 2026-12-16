"""Database helpers.  CLI:  python -m supplypulse.db ping | init"""
from __future__ import annotations

import argparse
import logging
import os
import threading
from pathlib import Path

try:
    import psycopg2
except ImportError:
    try:
        import psycopg as psycopg2
    except ImportError:
        psycopg2 = None
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from supplypulse.config import get_settings

log = logging.getLogger("supplypulse.db")
SQL_DIR = Path(__file__).resolve().parents[2] / "sql"
_ENGINE_LOCK = threading.Lock()
_ENGINE_CACHE: dict[tuple[str, str, str, int], Engine] = {}


def _pg_connect_args(s) -> dict:
    is_local = s.postgres_host in ("localhost", "127.0.0.1", "postgres", "::1")
    args: dict = {"connect_timeout": 3 if is_local else 10}
    sslmode = os.getenv("POSTGRES_SSLMODE") or os.getenv("PGSSLMODE")
    if not sslmode and s.postgres_host.endswith((".supabase.co", ".supabase.com")):
        sslmode = "require"
    if sslmode:
        args["sslmode"] = sslmode
    return args


def get_engine() -> Engine:
    s = get_settings()
    is_pg = s.database_url.drivername.startswith("postgres")
    connect_args = _pg_connect_args(s) if is_pg else {}
    key = (
        s.database_url.render_as_string(hide_password=False),
        str(connect_args.get("sslmode", "")),
        str(connect_args.get("connect_timeout", "")),
        os.getpid(),
    )
    with _ENGINE_LOCK:
        eng = _ENGINE_CACHE.get(key)
        if eng is None:
            if is_pg:
                if os.getenv("VERCEL") == "1":
                    pool_kw = {"pool_size": 2, "max_overflow": 3, "pool_recycle": 120}
                else:
                    pool_kw = {"pool_size": 5, "max_overflow": 10, "pool_recycle": 300}
            else:
                pool_kw = {}
            eng = create_engine(s.database_url, pool_pre_ping=True, connect_args=connect_args, **pool_kw)
            _ENGINE_CACHE[key] = eng
        return eng


def get_connection():
    s = get_settings()
    is_pg = s.database_url.drivername.startswith("postgres")
    connect_mod = getattr(getattr(psycopg2, "connect", None), "__module__", "")
    if (
        is_pg
        and psycopg2 is not None
        and connect_mod.startswith("psycopg")
        and not os.getenv("PYTEST_CURRENT_TEST")
    ):
        return get_engine().raw_connection()
    extra = _pg_connect_args(s)
    return psycopg2.connect(
        host=s.postgres_host, port=s.postgres_port, user=s.postgres_user,
        password=s.postgres_password, dbname=s.postgres_db,
        **extra,
    )


def ping() -> str:
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT version()")).scalar_one()


def init_schema() -> None:
    """Apply every sql/*.sql file (idempotent: all statements use IF NOT EXISTS)."""
    if get_settings().environment == "production":
        from alembic import command
        from alembic.config import Config
        command.upgrade(Config(str(SQL_DIR.parent / "alembic.ini")), "head")
        return
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for f in sorted(SQL_DIR.glob("*.sql")):
                if f.name.startswith("00_"):
                    continue
                log.info("applying %s", f.name)
                cur.execute(f.read_text(encoding="utf-8"))
            from supplypulse.data_gen.sample_receipts import restore_receipts
            restore_receipts(cur)
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["ping", "init"])
    cmd = ap.parse_args().command
    if cmd == "ping":
        print(ping())
    else:
        init_schema()
        print("schema applied")
