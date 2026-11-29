import csv
import io

from flask import Response, jsonify, request

from db import get_db
from server.report_service import analytics_report, public_stats
from server.rules import require
from server.security import auth

EXPORT_QUERIES = {
    "surveys": """SELECT s.*, c.simulated, c.scenario, e.rating, e.channel FROM surveys s
                  JOIN evaluations e ON e.id = s.evaluation_id JOIN cases c ON c.id = e.case_id ORDER BY s.id""",
    "tickets": "SELECT * FROM tickets ORDER BY id",
    "evaluations": "SELECT * FROM evaluations ORDER BY id",
}


def csv_response(kind, columns, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([("'" + value) if isinstance(value, str)
                         and value.lstrip(" ").startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value for value in row])
    return Response("\ufeff" + buffer.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'})


def register(app):
    @app.get("/api/public/stats")
    def stats():
        return jsonify(public_stats(get_db(), request.args))

    @app.get("/api/analytics")
    @auth("admin", "supervisor")
    def analytics():
        return jsonify(analytics_report(get_db()))

    @app.get("/api/export/<kind>")
    @auth("admin", "supervisor")
    def export(kind):
        if kind == "survey-summary":
            report = analytics_report(get_db())
            columns = ("分组口径", "问卷版本", "组别", "样本数", "可用性均值", "Raw TLX 均值",
                       "心理需求", "身体需求", "时间压力", "表现不佳程度", "努力程度", "挫败感")
            rows = ((basis, group["instrument"], group["group"], group["n"], group["usability"],
                     group["workload"], *group["tlx"]) for basis, key in
                    (("满意度", "summaries"), ("模拟场景", "scenario_summaries")) for group in report[key])
            return csv_response(kind, columns, rows)
        require(kind in EXPORT_QUERIES, "导出类型不存在", 404)
        cursor = get_db().execute(EXPORT_QUERIES[kind])
        return csv_response(kind, [column[0] for column in cursor.description], cursor)
