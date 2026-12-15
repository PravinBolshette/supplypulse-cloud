"""Local demo only. One committed workspace selection for all service processes."""
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from uuid import uuid4

import psycopg2
from psycopg2 import sql

LIVE = "supplypulse_demo_streamlive"
HISTORY = "supplypulse_demo_streamhistory"
ORIGINAL = "supplypulse_demo_streamconnected"
SEED = "supplypulse_demo_streamseed_v1"
CONTROL = "supplypulse_modes"
LABEL = {"real": "Real-time", "history": "Historical", "simulation": "Simulation"}
SPEEDS = (15, 30, 60, 120, 300)


def enabled():
    return os.getenv("WORKSPACE_MODES") == "true" and os.getenv("ENVIRONMENT") == "demo"


@contextmanager
def database(name=CONTROL):
    if not enabled():
        raise RuntimeError("Workspace switching is restricted to the local demo")
    db = psycopg2.connect(host=os.environ["POSTGRES_HOST"], user=os.environ["POSTGRES_USER"],
                          password=os.environ["POSTGRES_PASSWORD"], port=os.getenv("POSTGRES_PORT", "5432"),
                          dbname=name, connect_timeout=4)
    try:
        yield db
    finally:
        db.close()


def setup():
    with database() as db, db, db.cursor() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS workspace (
            id int primary key check(id=1), mode text not null, simulation text not null,
            epoch int not null, speed int not null);
            INSERT INTO workspace VALUES (1,'real',%s,1,60) ON CONFLICT DO NOTHING""", (ORIGINAL,))
        mode, name, _, _ = read(c, True)
        if mode == "simulation":
            with database(name) as sim, sim.cursor() as q:
                q.execute("SELECT running FROM serving.stream_control")
                if q.fetchone()[0]:
                    raise RuntimeError("Pause the active simulation before starting in real-time mode")
        if mode != "real":
            c.execute("UPDATE workspace SET mode='real',epoch=epoch+1")


def read(c, lock=False):
    c.execute("SELECT mode,simulation,epoch,speed FROM workspace WHERE id=1" + (" FOR UPDATE" if lock else ""))
    mode, simulation, epoch, speed = c.fetchone()
    return mode, {"real": LIVE, "history": HISTORY, "simulation": simulation}[mode], epoch, speed


def current():
    with database() as db, db.cursor() as c:
        return read(c)


def change(action, speed, expected):
    from fastapi import HTTPException

    with database() as db, db, db.cursor() as c:
        mode, name, epoch, _ = read(c, True)
        if epoch != expected or name != os.environ["POSTGRES_DB"]:
            raise HTTPException(409, "Workspace changed. Sign in again.")
        if action == "speed" and mode == "simulation" and speed in SPEEDS:
            c.execute("UPDATE workspace SET speed=%s", (speed,))
            return {"message": f"One day every {speed} seconds."}
        if mode == "simulation":
            with database(name) as sim, sim.cursor() as q:
                q.execute("""SELECT running OR last_factory_day >=
                             (SELECT max(date) FROM dwh.fact_inventory_daily) FROM serving.stream_control""")
                if q.fetchone()[0]:
                    raise HTTPException(409, "Pause and wait for the last day to finish first.")
        if action in ("reset", "original") and mode == "simulation":
            target = ORIGINAL
            if action == "reset":
                target = "supplypulse_demo_streamrun_" + uuid4().hex[:12]
                with database() as admin:
                    admin.autocommit = True
                    with admin.cursor() as q:
                        q.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                            sql.Identifier(target), sql.Identifier(SEED)))
            c.execute("UPDATE workspace SET simulation=%s,epoch=epoch+1", (target,))
        elif action in LABEL:
            c.execute("UPDATE workspace SET mode=%s,epoch=epoch+1", (action,))
        else:
            raise HTTPException(400, "Invalid workspace operation")
    return {"message": "Switching for all users. Sign in again when ready."}


def supervise(command):
    # Replace the entire process, including database pools, caches and LISTEN connections.
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        with database() as db, db.cursor() as c:
            db.autocommit = True
            mode, name, epoch, _ = read(c)
            env = dict(os.environ, POSTGRES_DB=name, OPERATING_MODE=mode, MODE_EPOCH=str(epoch))
            if mode != "simulation":
                env["ERP_SALES"] = "false"
            role = env["MODE_SERVICE"]
            idle = role in {"producer", "consumer", "sales"} and mode != "simulation"
            if mode != "real":
                env["PUBLIC_SYNC"] = "false"
            idle = idle or (role == "events" and mode == "history")
            child = None if idle else subprocess.Popen(command, env=env)
            try:
                while not stopping and read(c)[2] == epoch:
                    if child and child.poll() is not None:
                        raise SystemExit(child.returncode or 1)
                    time.sleep(1)
            finally:
                if child and child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["setup"]:
        setup()
    else:
        supervise(sys.argv[1:])
