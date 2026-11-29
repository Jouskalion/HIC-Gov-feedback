import secrets
import sqlite3

from flask import g, jsonify, request, session

from db import get_db
from server.rules import RuleError, require


def register(app):
    @app.teardown_appcontext
    def close(_):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.errorhandler(RuleError)
    def rule_error(error):
        return jsonify(error=error.message), error.status

    @app.errorhandler(sqlite3.IntegrityError)
    def integrity(error):
        if error.sqlite_errorcode in (sqlite3.SQLITE_CONSTRAINT_UNIQUE, sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY):
            return jsonify(error="记录已存在，请刷新后查看"), 409
        if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
            return jsonify(error="关联记录不存在"), 409
        app.logger.error("Database integrity error", exc_info=True)
        return jsonify(error="保存记录失败"), 500

    @app.errorhandler(413)
    def too_large(_):
        return jsonify(error="提交内容过大"), 413

    @app.before_request
    def authenticate():
        g.user = None
        if not request.path.startswith("/api/"):
            return
        if session.get("uid"):
            row = get_db().execute(
                "SELECT id, username, name, role, department_id FROM users WHERE id = ?", (session["uid"],),
            ).fetchone()
            if row:
                g.user = dict(row)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            supplied = request.headers.get("X-CSRF-Token", "")
            expected = session.get("csrf")
            require(expected and supplied.isascii() and secrets.compare_digest(supplied, expected),
                    "页面验证已过期，请刷新后重试", 403)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
