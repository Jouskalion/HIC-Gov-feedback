"""Deterministic teaching records for a newly initialized classroom database."""
import json
import random
import secrets
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

DEPARTMENTS = (("政务服务中心", "天河区"), ("社会保障服务中心", "越秀区"),
               ("住房公积金服务中心", "海珠区"), ("市场监管服务中心", "白云区"))
TITLES = ("社保参保证明办理", "住房公积金提取咨询", "个体工商户登记", "居住证办理咨询")
CHANNELS = ("web", "mobile", "onsite", "sms")


def _accounts(db, departments):
    accounts = [("citizen", "林同学", "citizen", None), ("window", "窗口工作人员", "window", departments[0]),
                ("admin", "实验管理员", "admin", None), ("rectifier", "整改专员", "rectifier", departments[0]),
                ("supervisor", "监督专员", "supervisor", None)]
    for i, department in enumerate(departments[1:], start=2):
        accounts.append((f"rectifier{i}", DEPARTMENTS[i - 1][0] + "整改专员", "rectifier", department))
    ids = {}
    for username, name, role, department in accounts:
        ids[username] = db.execute(
            "INSERT INTO users (username, password, name, role, department_id) VALUES (?, ?, ?, ?, ?)",
            (username, generate_password_hash("Demo2026!"), name, role, department),
        ).lastrowid
    return ids


def _ticket(db, eid, dept, assignee, admin, status, at):
    reviewed = status in ("rectifying", "feedback", "closed")
    answered = status in ("feedback", "closed")
    due = (datetime.fromisoformat(at) + timedelta(days=5)).isoformat(timespec="seconds")
    tid = db.execute(
        """INSERT INTO tickets (evaluation_id, department_id, assignee_id, status, disposition,
           evidence, plan, feedback, due_at, created_at, updated_at, closed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (eid, dept, assignee if status != "pending" else None, status, "valid" if reviewed else "unreviewed",
         "模拟核实：材料清单存在遗漏。" if reviewed else "", "完善材料清单并一次告知。" if answered else "",
         "已补充清单并通知办事人。" if answered else "", due, at, at, at if status == "closed" else None),
    ).lastrowid
    db.execute(
        """INSERT INTO ticket_events (ticket_id, actor_id, action, to_status, detail, created_at)
           VALUES (?, ?, 'seed', ?, ?, ?)""", (tid, admin, status, "预置教学案例，状态为模拟快照。", at),
    )


def seed_data(db, base):
    departments = [db.execute("INSERT INTO departments (name, region) VALUES (?, ?)", row).lastrowid
                   for row in DEPARTMENTS]
    users = _accounts(db, departments)
    citizen = users["citizen"]
    rng = random.Random(20261113)
    for i in range(64):
        index = i % len(departments)
        dept, channel = departments[index], CHANNELS[index]
        at = (base - timedelta(days=31 - i // 2, hours=i % 5)).isoformat(timespec="seconds")
        case_id = db.execute(
            """INSERT INTO cases (number, user_id, department_id, title, channel, status, scenario,
               materials, created_at, completed_at, simulated) VALUES (?, ?, ?, ?, ?, 'completed', ?, ?, ?, ?, 1)""",
            (f"SIM-{i + 1:05d}", citizen, dept, TITLES[index], channel, ("A", "B", "C")[i % 3],
             "教学模拟材料，非真实申请", at, at),
        ).lastrowid
        if i >= 58:
            continue
        rating = rng.choices([1, 2, 3, 4, 5], [1, 2, 1, 3, 8])[0]
        comment = "办理指引清晰，操作方便。" if rating >= 3 else "材料清单不够清楚，希望一次告知需要补充的内容。"
        eid = db.execute(
            """INSERT INTO evaluations (case_id, user_id, target, rating, tags, comment, channel,
               anonymous, created_at) VALUES (?, ?, 'service', ?, ?, ?, ?, 1, ?)""",
            (case_id, citizen, rating, json.dumps(["流程清晰" if rating >= 3 else "材料告知不清"], ensure_ascii=False),
             comment, channel, at),
        ).lastrowid
        if rating <= 2:
            assignee = users["rectifier" if index == 0 else f"rectifier{index + 1}"]
            status = ("pending", "dispatched", "rectifying", "feedback", "closed")[i % 5]
            _ticket(db, eid, dept, assignee, users["admin"], status, at)
        answers = [rng.randint(3, 5) if rating >= 3 else rng.randint(1, 3) for _ in range(5)]
        tlx = [rng.randrange(10, 45, 5) if rating >= 3 else rng.randrange(40, 85, 5) for _ in range(6)]
        db.execute(
            """INSERT INTO surveys (evaluation_id, user_id, instrument, answers, tlx, usability_score,
               workload_score, task_seconds, created_at) VALUES (?, ?, 'course5', ?, ?, ?, ?, ?, ?)""",
            (eid, citizen, json.dumps(answers), json.dumps(tlx), (sum(answers) - 5) * 5,
             sum(tlx) / 6, rng.randint(45, 180), at),
        )
    db.execute(
        """INSERT INTO messages (case_id, user_id, token, body, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (case_id, citizen, secrets.token_urlsafe(24), "【教学模拟】您的事项已办结，欢迎自愿评价。此消息未发送到真实手机。",
         base.isoformat(timespec="seconds"), (base + timedelta(days=7)).isoformat(timespec="seconds")),
    )
