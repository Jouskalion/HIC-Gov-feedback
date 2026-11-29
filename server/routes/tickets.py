from flask import g, jsonify

from db import get_db, now
from server.access import visible_to
from server.security import auth, body
from server.ticket_service import TICKET_QUERY, reference_review, stage_durations, ticket_access, transition


def register(app):
    @app.get("/api/tickets")
    @auth()
    def tickets():
        scope, args = visible_to(g.user, "e.user_id", "t.department_id")
        rows = get_db().execute(TICKET_QUERY + scope + " ORDER BY t.id DESC", args)
        return jsonify(items=[dict(row) for row in rows])

    @app.get("/api/tickets/<int:tid>")
    @auth()
    def ticket(tid):
        db = get_db()
        row = db.execute(TICKET_QUERY + " WHERE t.id = ?", (tid,)).fetchone()
        ticket_access(g.user, row)
        events = [dict(event) for event in db.execute(
            """SELECT e.*, u.name AS actor FROM ticket_events e LEFT JOIN users u ON u.id = e.actor_id
               WHERE e.ticket_id = ? ORDER BY e.id""", (tid,),
        )]
        result = {"ticket": dict(row), "events": events, "stages": stage_durations(events, now())}
        if g.user["role"] == "supervisor":
            last = next((e for e in reversed(events) if e["action"] in ("valid", "invalid")), None)
            can_review = last and row["disposition"] != "unreviewed" and last["actor_id"] != g.user["id"]
            result["can_review"] = bool(can_review)
            review = db.execute("SELECT disposition, reason FROM ticket_reviews WHERE event_id = ?",
                                (last["id"],)).fetchone() if last else None
            result["review"] = dict(review) if review else None
            result["decision_event_id"] = last["id"] if last else None
        return jsonify(result)

    @app.post("/api/tickets/<int:tid>/actions")
    @auth()
    def actions(tid):
        data = body()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            result = transition(db, g.user, tid, data)
        return jsonify(result)

    @app.post("/api/tickets/<int:tid>/review")
    @auth("supervisor")
    def review(tid):
        data = body()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            reference_review(db, g.user, tid, data)
        return jsonify(ok=True)
