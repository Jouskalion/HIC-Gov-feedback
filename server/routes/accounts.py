import secrets

from flask import g, jsonify, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db
from server.config import BASE
from server.rules import require, text
from server.security import body


def register(app):
    @app.get("/")
    def index():
        return send_from_directory(BASE / "static", "index.html")

    @app.get("/api/session")
    def current():
        if not session.get("csrf"):
            session["csrf"] = secrets.token_hex(24)
        return jsonify(user=g.user, csrf=session["csrf"])

    @app.post("/api/login")
    def login():
        data = body()
        username = text(data.get("username", ""), 60)
        password = text(data.get("password", ""), 200)
        user = get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        require(user and check_password_hash(user["password"], password), "账号或密码不正确", 401)
        session.clear()
        session.update(uid=user["id"], csrf=secrets.token_hex(24))
        session.permanent = True
        fields = ("id", "username", "name", "role", "department_id")
        return jsonify(user={key: user[key] for key in fields}, csrf=session["csrf"])

    @app.post("/api/register")
    def register_account():
        data = body()
        username = text(data.get("username", ""), 30)
        name = text(data.get("name", ""), 30)
        password = text(data.get("password", ""), 100)
        require(3 <= len(username) <= 30 and username.isascii() and username.replace("_", "").isalnum(),
                "账号需为 3 至 30 位英文字母、数字或下划线")
        require(name and len(password) >= 8, "请输入姓名，并设置至少 8 位密码")
        with get_db() as db:
            db.execute("INSERT INTO users (username, password, name, role) VALUES (?, ?, ?, 'citizen')",
                       (username, generate_password_hash(password), name))
        return jsonify(ok=True), 201

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/meta")
    def meta():
        db = get_db()
        departments = db.execute("SELECT * FROM departments ORDER BY id")
        staff = db.execute("SELECT id, name, role, department_id FROM users WHERE role = 'rectifier' ORDER BY id")
        return jsonify(departments=[dict(row) for row in departments], staff=[dict(row) for row in staff])
