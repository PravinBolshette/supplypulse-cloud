"""Fan out PostgreSQL commit hints through one listener per dashboard process."""
import logging
import os
import select
import threading
import time
from contextlib import closing

from flask import Response, abort

from supplypulse.db import get_connection


class CommitFeed:
    def __init__(self):
        self.changed = threading.Condition()
        self.sequence = 0
        self.listener = None

    def publish(self):
        with self.changed:
            self.sequence += 1
            self.changed.notify_all()

    def listen(self):
        last_tx = None
        while True:
            try:
                if os.getenv("POSTGRES_PORT") == "6543":
                    with closing(get_connection()) as conn, conn.cursor() as cursor:
                        cursor.execute("SELECT coalesce(max(transaction_id), 0) FROM serving.live_changes")
                        tx = cursor.fetchone()[0]
                    if last_tx is not None and tx != last_tx:
                        self.publish()
                    elif last_tx is None:
                        self.publish()
                    last_tx = tx
                    time.sleep(6)
                    continue
                with closing(get_connection()) as conn:
                    conn.autocommit = True
                    with conn.cursor() as cursor:
                        cursor.execute("LISTEN supplypulse_changed")
                    self.publish()  # Reconcile anything missed while disconnected.
                    while True:
                        if not select.select([conn], [], [], 15)[0]:
                            with conn.cursor() as cursor:
                                cursor.execute("SELECT 1")
                        conn.poll()
                        if conn.notifies:
                            conn.notifies.clear()
                            self.publish()
            except Exception:
                logging.getLogger(__name__).exception("Live listener reconnecting")
                time.sleep(3)

    def events(self):
        with self.changed:
            if self.listener is None or not self.listener.is_alive():
                self.listener = threading.Thread(target=self.listen, daemon=True, name="dashboard-commits")
                self.listener.start()
            seen = self.sequence
        yield "retry: 2000\ndata: sync\n\n"
        # Reopen through the session and permission check periodically.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with self.changed:
                updated = self.changed.wait_for(lambda previous=seen: self.sequence != previous, timeout=12)
                seen = self.sequence
            yield "data: changed\n\n" if updated else ": keepalive\n\n"


def register(server, profile):
    feed = CommitFeed()

    @server.get("/live/events")
    def events():
        user = profile()
        if not user:
            abort(401)
        if "dashboard.read" not in user.get("permissions", ()):
            abort(403)
        if os.getenv("VERCEL") == "1":
            return Response(
                "retry: 30000\ndata: sync\n\n",
                mimetype="text/event-stream",
                headers={"Cache-Control": "no-store, no-transform"},
            )
        # No business data or tokens on this channel. Dash reloads each view
        # through the normal permission-checked API with the user's own session.
        return Response(feed.events(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})
