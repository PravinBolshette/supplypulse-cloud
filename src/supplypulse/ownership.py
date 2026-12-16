"""Case ownership uses the authenticated username, never a display name."""
from fastapi import HTTPException


def unclaimed(owner):
    return owner in (None, "", "planner_unassigned")


def planner_access(role, username, owner):
    return role != "planner" or (not unclaimed(owner) and owner == username)


def enforce(user, owner):
    if not planner_access(user.role, user.user, owner):
        raise HTTPException(403, "Only the assigned planner may edit this case. Refresh to check ownership.")


def lock_cases(cur, user, ids):
    if user.role == "planner":
        cur.execute("""SELECT assigned_owner FROM serving.alerts WHERE alert_id=ANY(%s)
                       ORDER BY alert_id FOR UPDATE""", (ids,))
        rows = cur.fetchall()
        if len(rows) != len(set(ids)):
            raise HTTPException(404, "Alert not found")
        for row in rows:
            enforce(user, row[0])
