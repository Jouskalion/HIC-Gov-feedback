"""Complaint workflow, independent adjudication checks and event history."""
from datetime import datetime, timedelta

from db import now
from server.rules import record_id, require, text

TICKET_QUERY = """
    SELECT t.*, e.user_id, e.rating, e.comment, e.tags, e.target, e.anonymous,
           c.title, c.number, c.simulated, d.name AS department, d.region, u.name AS assignee
    FROM tickets t JOIN evaluations e ON e.id = t.evaluation_id
    JOIN cases c ON c.id = e.case_id JOIN departments d ON d.id = t.department_id
    LEFT JOIN users u ON u.id = t.assignee_id
"""
# Only status changes are used to measure stages. Reminders and saved plans are events within a stage.
ALLOWED_STATES = {
    "dispatch": ("pending",), "valid": ("dispatched",), "invalid": ("dispatched",),
    "plan": ("rectifying",), "feedback": ("rectifying",),
    "accept": ("feedback",), "reopen": ("feedback",),
    "remind": ("pending", "dispatched", "rectifying", "feedback"),
}


def can_work(user, ticket):
    return user["role"] in ("admin", "supervisor") or (
        user["role"] == "rectifier" and user["department_id"] == ticket["department_id"]
        and ticket["assignee_id"] in (None, user["id"])
    )


def ticket_access(user, ticket):
    require(ticket is not None, "工单不存在", 404)
    if user["role"] == "citizen":
        require(user["id"] == ticket["user_id"], "无权查看此工单", 403)
    elif user["role"] in ("window", "rectifier"):
        require(user["department_id"] == ticket["department_id"], "无权查看此工单", 403)


def transition(db, user, tid, data):
    ticket = db.execute(TICKET_QUERY + " WHERE t.id = ?", (tid,)).fetchone()
    ticket_access(user, ticket)
    action = data.get("action")
    require(isinstance(action, str) and action in ALLOWED_STATES, "未知的工单操作")
    if action in ("dispatch", "remind"):
        require(user["role"] in ("admin", "supervisor"), "需要管理员或监督专员操作", 403)
    elif action in ("accept", "reopen"):
        require(user["role"] == "citizen" and user["id"] == ticket["user_id"], "仅评价人可确认处理结果", 403)
    else:
        require(can_work(user, ticket), "没有此工单的处理权限", 403)
    version = data.get("version")
    require(type(version) is int and ticket["version"] == version, "工单已被其他人更新，请刷新后重试", 409)
    old = ticket["status"]
    require(old in ALLOWED_STATES[action], "当前工单状态不支持此操作", 409)
    at = now()
    detail = text(data.get("detail", ""))
    updates = {"status": old, "updated_at": at, "version": version + 1}
    if action == "dispatch":
        assignee = record_id(data.get("assignee_id"), "整改专员")
        match = db.execute(
            "SELECT 1 FROM users WHERE id = ? AND role = 'rectifier' AND department_id = ?",
            (assignee, ticket["department_id"]),
        ).fetchone()
        require(match, "请选择负责该部门的整改专员")
        updates.update(assignee_id=assignee, status="dispatched")
        detail = detail or "工单已派发给整改专员。"
    elif action in ("valid", "invalid"):
        require(len(detail) >= 6, "请填写至少 6 字的核实依据，不能只根据材料不全判断")
        updates.update(disposition=action, evidence=detail, status="rectifying" if action == "valid" else "feedback")
        if action == "invalid":
            updates["feedback"] = "核实结论：不属于服务整改事项。说明：" + detail
    elif action == "plan":
        require(len(detail) >= 6, "请填写具体整改方案")
        updates["plan"] = detail
    elif action == "feedback":
        require(ticket["plan"], "请先保存整改方案", 409)
        require(len(detail) >= 6, "请说明整改结果及后续措施")
        updates.update(feedback=detail, status="feedback")
    elif action == "accept":
        detail = detail or "评价人确认已收到并接受处理结果。"
        updates.update(status="closed", closed_at=at, citizen_response=detail)
    elif action == "reopen":
        require(len(detail) >= 6, "请说明不接受的原因，便于重新核实")
        updates.update(status="rectifying", citizen_response=detail, feedback="")
        if ticket["disposition"] == "invalid":
            updates.update(status="dispatched", disposition="unreviewed", evidence="")
        updates["due_at"] = (datetime.fromisoformat(at) + timedelta(days=5)).isoformat(timespec="seconds")
    elif action == "remind":
        detail = detail or "监督催办：请及时核实、处理并反馈。"

    # Keys are set exclusively by the actions above. The caller commits the change and event together.
    changes = ", ".join(f"{column} = ?" for column in updates)
    changed = db.execute(f"UPDATE tickets SET {changes} WHERE id = ? AND version = ?",
                         (*updates.values(), tid, version))
    require(changed.rowcount == 1, "工单已更新，请刷新", 409)
    db.execute(
        """INSERT INTO ticket_events (ticket_id, actor_id, action, from_status, to_status, detail, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (tid, user["id"], action, old, updates["status"], detail, at),
    )
    return {"status": updates["status"], "version": updates["version"]}


def stage_durations(events, as_of):
    """Keep repeated visits separate; a seed snapshot has no earlier observable history."""
    stages = []
    for event in events:
        if stages and stages[-1]["status"] == event["to_status"]:
            continue
        stages.append({"status": event["to_status"], "entered_at": event["created_at"],
                       "snapshot": event["action"] == "seed"})
    for index, stage in enumerate(stages):
        end = stages[index + 1]["entered_at"] if index + 1 < len(stages) else None
        stage["left_at"] = end
        seconds = (datetime.fromisoformat(end or as_of) - datetime.fromisoformat(stage["entered_at"])).total_seconds()
        stage["seconds"] = None if stage["snapshot"] or stage["status"] == "closed" else max(0, int(seconds))
    return stages


def reference_review(db, user, tid, data):
    """Store an independent supervisor reference against the specific adjudication event."""
    event = db.execute(
        """SELECT e.id, e.actor_id FROM ticket_events e JOIN tickets t ON t.id = e.ticket_id
           WHERE t.id = ? AND t.disposition IN ('valid','invalid') AND e.action IN ('valid','invalid')
           ORDER BY e.id DESC LIMIT 1""", (tid,),
    ).fetchone()
    require(event, "工单尚无可独立复核的甄别记录", 409)
    require(record_id(data.get("event_id"), "甄别记录") == event["id"], "甄别记录已更新，请重新查看", 409)
    require(event["actor_id"] != user["id"], "需由另一名人员独立复核", 403)
    expected = data.get("disposition")
    require(expected in ("valid", "invalid"), "请选择复核结论")
    reason = text(data.get("reason", ""))
    require(len(reason) >= 6, "请填写至少 6 字的独立复核依据")
    db.execute(
        """INSERT INTO ticket_reviews (event_id, reviewer_id, disposition, reason, reviewed_at)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT(event_id) DO UPDATE SET
           reviewer_id=excluded.reviewer_id, disposition=excluded.disposition,
           reason=excluded.reason, reviewed_at=excluded.reviewed_at""",
        (event["id"], user["id"], expected, reason, now()),
    )
