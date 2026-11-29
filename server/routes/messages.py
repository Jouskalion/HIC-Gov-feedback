import secrets
from datetime import datetime, timedelta

from flask import g, jsonify

from db import get_db, now
from server.rules import record_id, require
from server.security import auth, body


def register(app):
    @app.get("/api/messages")
    @auth("citizen")
    def messages():
        rows = get_db().execute(
            """SELECT m.*, c.title FROM messages m JOIN cases c ON c.id = m.case_id
               WHERE m.user_id = ? ORDER BY m.id DESC""", (g.user["id"],),
        )
        return jsonify(items=[dict(row) for row in rows])

    @app.post("/api/messages")
    @auth("citizen", "admin", "window")
    def message():
        case_id = record_id(body().get("case_id"), "办件")
        with get_db() as db:
            case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
            require(case is not None, "办件不存在", 404)
            if g.user["role"] == "citizen":
                require(case["user_id"] == g.user["id"], "只能邀请本人的办件", 403)
            if g.user["role"] == "window":
                require(case["department_id"] == g.user["department_id"], "只能邀请本部门的办件", 403)
            require(case["status"] == "completed", "请在办件完成后生成评价邀请", 409)
            token = secrets.token_urlsafe(24)
            at = now()
            expires = (datetime.fromisoformat(at) + timedelta(days=7)).isoformat(timespec="seconds")
            db.execute(
                """INSERT INTO messages (case_id, user_id, token, body, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (case_id, case["user_id"], token, "【教学模拟】事项已办结，请自愿评价。本消息仅显示在模拟收件箱。", at, expires),
            )
        return jsonify(token=token), 201

    @app.get("/api/invite/<token>")
    @auth("citizen")
    def invitation(token):
        row = get_db().execute("SELECT * FROM messages WHERE token = ?", (token,)).fetchone()
        require(row is not None, "补评链接不存在", 404)
        require(row["user_id"] == g.user["id"], "请使用该办件的群众账号登录", 403)
        require(row["expires_at"] >= now(), "此补评链接已过期", 410)
        return jsonify(case_id=row["case_id"])
