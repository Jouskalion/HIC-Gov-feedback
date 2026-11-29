"""Record an evaluation and its initial complaint ticket in the same transaction."""
import json
from datetime import datetime, timedelta

from db import now
from server.rules import record_id, require, text


def evaluate(db, user, data):
    case_id = record_id(data.get("case_id"), "办件")
    case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    require(case is not None, "办件不存在", 404)
    require(case["user_id"] == user["id"], "只能评价本人的办件", 403)
    require(case["status"] == "completed", "办件完成后才能评价")
    rating = data.get("rating")
    require(type(rating) is int and 1 <= rating <= 5, "请选择满意度")
    target = data.get("target", "service")
    channel = data.get("channel", case["channel"])
    require(target in ("service", "guide", "window"), "评价对象无效")
    require(channel in ("web", "mobile", "onsite", "sms"), "评价渠道无效")
    tags = data.get("tags", [])
    require(isinstance(tags, list) and len(tags) <= 8, "原因标签无效")
    tags = [text(tag, 30) for tag in tags]
    require(all(tags), "原因标签不能为空")
    comment = text(data.get("comment", ""), 1000)
    require(rating >= 3 or comment or tags, "请填写差评原因或选择原因标签，便于工作人员核实")
    anonymous = data.get("anonymous", True)
    require(type(anonymous) is bool or (type(anonymous) is int and anonymous in (0, 1)), "匿名选项无效")

    at = now()
    cursor = db.execute(
        """INSERT INTO evaluations
           (case_id, user_id, target, rating, tags, comment, channel, anonymous, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(case_id, target) DO NOTHING""",
        (case_id, user["id"], target, rating, json.dumps(tags, ensure_ascii=False),
         comment, channel, int(anonymous), at),
    )
    require(cursor.rowcount == 1, "此办件的该对象已评价，请在评价记录中查看", 409)
    evaluation_id = cursor.lastrowid
    ticket_id = None
    if rating <= 2:
        due = (datetime.fromisoformat(at) + timedelta(days=5)).isoformat(timespec="seconds")
        ticket_id = db.execute(
            """INSERT INTO tickets (evaluation_id, department_id, due_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)""", (evaluation_id, case["department_id"], due, at, at),
        ).lastrowid
        db.execute(
            """INSERT INTO ticket_events (ticket_id, actor_id, action, to_status, detail, created_at)
               VALUES (?, ?, 'create', 'pending', ?, ?)""",
            (ticket_id, user["id"], "群众提交差评，自动创建待受理工单。", at),
        )
    return {"evaluation_id": evaluation_id, "ticket_id": ticket_id}
