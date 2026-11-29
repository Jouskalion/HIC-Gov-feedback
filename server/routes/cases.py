import secrets

from flask import g, jsonify

from db import get_db, now
from server.access import visible_to
from server.rules import record_id, require
from server.security import auth, body

SCENARIOS = {
    "A": ("社保参保证明办理", "材料齐全，线上办结，等待群众评价。"),
    "B": ("住房公积金提取咨询", "窗口材料告知不清，群众多次补交。"),
    "C": ("个体工商户登记", "已明确告知材料清单，申请人仍缺少必要材料；需结合服务态度核实评价。"),
}


def register(app):
    @app.get("/api/cases")
    @auth()
    def cases():
        sql = """SELECT c.*, d.name AS department, d.region,
                   EXISTS(SELECT 1 FROM evaluations e WHERE e.case_id = c.id
                          AND e.target = 'service') AS evaluated,
                   (SELECT group_concat(e.target) FROM evaluations e
                    WHERE e.case_id = c.id) AS evaluated_targets
                 FROM cases c JOIN departments d ON d.id = c.department_id"""
        scope, args = visible_to(g.user, "c.user_id", "c.department_id")
        rows = get_db().execute(sql + scope + " ORDER BY c.id DESC", args)
        return jsonify(items=[dict(row) for row in rows])

    @app.post("/api/cases")
    @auth("citizen", "window", "admin")
    def create_case():
        data = body()
        scenario = data.get("scenario", "A")
        require(scenario in ("A", "B", "C"), "请选择模拟场景")
        channel = data.get("channel", "web")
        require(channel in ("web", "mobile", "onsite", "sms"), "渠道无效")
        own_department = g.user["department_id"]
        department = record_id(data.get("department_id", own_department or 1), "部门")
        if g.user["role"] == "window":
            require(department == own_department, "窗口只能为本部门创建办件", 403)
        title, materials = SCENARIOS[scenario]
        with get_db() as db:
            require(db.execute("SELECT 1 FROM departments WHERE id = ?", (department,)).fetchone(), "部门不存在")
            user_id = g.user["id"]
            if g.user["role"] != "citizen":
                owner = db.execute("SELECT id FROM users WHERE username = 'citizen' AND role = 'citizen'").fetchone()
                require(owner, "缺少教学群众账号，无法创建模拟办件", 409)
                user_id = owner["id"]
            at = now()
            cid = db.execute(
                """INSERT INTO cases (number, user_id, department_id, title, channel, scenario,
                   materials, created_at, completed_at, simulated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                ("LAB-" + secrets.token_hex(8).upper(), user_id, department, title, channel,
                 scenario, materials, at, at),
            ).lastrowid
        return jsonify(id=cid), 201
