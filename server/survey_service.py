"""Course and standard usability instruments and the corresponding survey record."""
import json

from db import now
from server.rules import record_id, require


def survey_scores(instrument, answers, tlx):
    require(instrument in ("course5", "sus10"), "问卷版本无效")
    count = 5 if instrument == "course5" else 10
    require(isinstance(answers, list) and len(answers) == count, "请完成全部可用性题目")
    require(all(type(x) is int and 1 <= x <= 5 for x in answers), "问卷分值必须是 1 至 5 的整数")
    require(
        isinstance(tlx, list) and len(tlx) == 6
        and all(type(x) is int and 0 <= x <= 100 for x in tlx),
        "请完成六项 0 至 100 的任务负荷评分",
    )
    if instrument == "course5":
        score = (sum(answers) - 5) * 5
    else:
        score = sum(x - 1 if i % 2 == 0 else 5 - x for i, x in enumerate(answers)) * 2.5
    return score, round(sum(tlx) / 6, 2)


def save_survey(db, user_id, data):
    instrument = data.get("instrument", "course5")
    answers, tlx = data.get("answers"), data.get("tlx")
    score, workload = survey_scores(instrument, answers, tlx)
    evaluation_id = record_id(data.get("evaluation_id"), "评价")
    owner = db.execute("SELECT user_id FROM evaluations WHERE id = ?", (evaluation_id,)).fetchone()
    require(owner and owner["user_id"] == user_id, "只能填写本人评价对应的问卷", 403)
    seconds = data.get("task_seconds", 0)
    require(type(seconds) in (int, float) and 0 <= seconds <= 86400, "任务用时无效")
    db.execute(
        """INSERT INTO surveys
           (evaluation_id, user_id, instrument, answers, tlx, usability_score,
            workload_score, task_seconds, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (evaluation_id, user_id, instrument, json.dumps(answers), json.dumps(tlx),
         score, workload, seconds, now()),
    )
    return {"usability_score": score, "workload_score": workload}
