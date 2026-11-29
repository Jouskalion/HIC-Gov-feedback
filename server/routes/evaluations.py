from flask import g, jsonify

from db import get_db
from server.access import visible_to
from server.evaluation_service import evaluate
from server.security import auth, body
from server.survey_service import save_survey


def register(app):
    @app.post("/api/evaluations")
    @auth("citizen")
    def submit_evaluation():
        data = body()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            result = evaluate(db, g.user, data)
        return jsonify(result), 201

    @app.get("/api/evaluations")
    @auth()
    def evaluations():
        sql = """SELECT e.*, c.title, c.number, c.simulated, d.name AS department, d.region,
                        t.id AS ticket_id, t.status AS ticket_status, s.id AS survey_id
                 FROM evaluations e JOIN cases c ON c.id = e.case_id
                 JOIN departments d ON d.id = c.department_id
                 LEFT JOIN tickets t ON t.evaluation_id = e.id
                 LEFT JOIN surveys s ON s.evaluation_id = e.id"""
        scope, args = visible_to(g.user, "e.user_id", "c.department_id")
        rows = get_db().execute(sql + scope + " ORDER BY e.id DESC", args)
        return jsonify(items=[dict(row) for row in rows])

    @app.post("/api/surveys")
    @auth("citizen")
    def survey():
        with get_db() as db:
            result = save_survey(db, g.user["id"], body())
        return jsonify(result), 201
