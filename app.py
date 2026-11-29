"""Application factory and Waitress entry point."""
import os
from datetime import timedelta

from flask import Flask

from db import init_db
from server import lifecycle
from server.config import BASE, session_key
from server.routes import accounts, cases, evaluations, messages, reports, tickets


def create_app(config=None):
    app = Flask(__name__, static_folder="static")
    local = BASE / ".local"
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY"), DATABASE=str(local / "feedback.sqlite3"),
        MAX_CONTENT_LENGTH=128 * 1024, SESSION_COOKIE_NAME="gov_feedback_session",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    )
    if config:
        app.config.update(config)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = session_key(local)
    init_db(app.config["DATABASE"], app.config.get("SEED", True))
    for module in (lifecycle, accounts, cases, evaluations, tickets, messages, reports):
        module.register(app)
    return app


if __name__ == "__main__":
    from waitress import serve

    port = int(os.environ.get("PORT", "5100"))
    print(f"Gov feedback: http://localhost:{port}", flush=True)
    serve(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=port, threads=16)
