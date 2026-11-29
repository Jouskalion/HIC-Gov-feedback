"""Read models for the public ranking and the course usability report."""
import json
from collections import Counter, defaultdict
from datetime import date, timedelta

from server.rules import RuleError, require

SATISFACTION_POINTS = (0, 3, 6, 8, 10)
COUNTS = ("total", "positive", "negative", "valid", "rectified", "ontime")
RATING_GROUPS = ("好评组", "基本满意组", "差评组")


def percentage(numerator, denominator):
    return round(numerator * 100 / denominator, 1) if denominator else None


def _day(value):
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise RuleError("日期格式应为 YYYY-MM-DD") from None
    require(value == parsed.isoformat(), "日期格式应为 YYYY-MM-DD")
    return parsed


def _evaluation_filter(filters):
    clauses, values = [], []
    for key, column in (("region", "d.region"), ("target", "e.target")):
        if filters.get(key):
            clauses.append(f"{column} = ?")
            values.append(filters[key])
    start = _day(filters["start"]) if filters.get("start") else None
    end = _day(filters["end"]) if filters.get("end") else None
    require(not (start and end) or start <= end, "开始日期不能晚于结束日期")
    if start:
        clauses.append("e.created_at >= ?")
        values.append(start.isoformat())
    if end and end < date.max:
        clauses.append("e.created_at < ?")
        values.append((end + timedelta(days=1)).isoformat())
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), values


def _rank(groups):
    for group in groups:
        group["positive_rate"] = percentage(group["positive"], group["total"])
        group["rectification_rate"] = percentage(group["rectified"], group["valid"])
    return sorted(groups, key=lambda g: (-g["total"], g["name"], g.get("id", 0)))


def public_stats(db, filters):
    where, params = _evaluation_filter(filters)
    departments = {}
    for row in db.execute("SELECT id, name, region FROM departments ORDER BY id"):
        if not filters.get("region") or row["region"] == filters["region"]:
            departments[row["id"]] = {**dict(row), **dict.fromkeys(COUNTS, 0)}
    query = """SELECT e.id, e.rating, e.comment, e.channel, e.created_at, c.simulated,
                      c.title, d.id AS department_id, d.name AS department, d.region,
                      t.status, t.disposition, t.due_at, t.closed_at
               FROM evaluations e JOIN cases c ON c.id = e.case_id
               JOIN departments d ON d.id = c.department_id LEFT JOIN tickets t ON t.evaluation_id = e.id"""
    trend, channels = Counter(), Counter()
    ratings, recent = [0] * 5, []
    simulated = 0
    for row in db.execute(query + where + " ORDER BY e.created_at DESC, e.id DESC", params):
        rating = row["rating"]
        group = departments[row["department_id"]]
        done = row["disposition"] == "valid" and row["status"] == "closed"
        group["total"] += 1
        group["positive"] += rating >= 4
        group["negative"] += rating <= 2
        group["valid"] += row["disposition"] == "valid"
        group["rectified"] += done
        group["ontime"] += bool(done and row["closed_at"] and row["closed_at"] <= row["due_at"])
        trend[row["created_at"][:10]] += 1
        channels[row["channel"]] += 1
        ratings[rating - 1] += 1
        simulated += row["simulated"]
        if len(recent) < 12:
            recent.append({key: row[key] for key in
                           ("id", "rating", "comment", "department", "region", "title", "created_at", "channel", "simulated")})
    regions = {}
    totals = dict.fromkeys(COUNTS, 0)
    for group in departments.values():
        region = regions.setdefault(group["region"], {"name": group["region"], **dict.fromkeys(COUNTS, 0)})
        for name in COUNTS:
            region[name] += group[name]
            totals[name] += group[name]
    weighted_score = sum(count * points for count, points in zip(ratings, SATISFACTION_POINTS))
    return {
        **totals, "positive_rate": percentage(totals["positive"], totals["total"]),
        "rectification_rate": percentage(totals["rectified"], totals["valid"]),
        "average_score": round(weighted_score / totals["total"], 1) if totals["total"] else None,
        "departments": _rank(list(departments.values())), "regions": _rank(list(regions.values())),
        "trend": [{"date": day, "count": trend[day]} for day in sorted(trend)],
        "channels": dict(channels), "ratings": ratings, "simulated": simulated, "recent": recent,
    }


def _group_means(groups):
    result = []
    for (instrument, label), group in groups.items():
        n = len(group)
        result.append({
            "instrument": instrument, "group": label, "n": n,
            "usability": round(sum(row["usability_score"] for row in group) / n, 1),
            "workload": round(sum(row["workload_score"] for row in group) / n, 1),
            "tlx": [round(sum(row["dimensions"][i] for row in group) / n, 1) for i in range(6)],
        })
    return sorted(result, key=lambda r: (r["instrument"], RATING_GROUPS.index(r["group"])
                  if r["group"] in RATING_GROUPS else r["group"]))


def analytics_report(db):
    by_rating, by_scenario = defaultdict(list), defaultdict(list)
    total = simulated = 0
    rows = db.execute("""SELECT s.instrument, s.usability_score, s.workload_score, s.tlx,
                                e.rating, c.simulated, c.scenario
                         FROM surveys s JOIN evaluations e ON e.id = s.evaluation_id
                         JOIN cases c ON c.id = e.case_id""")
    for row in rows:
        data = dict(row)
        data["dimensions"] = json.loads(row["tlx"])
        rating = row["rating"]
        group = RATING_GROUPS[0] if rating >= 4 else RATING_GROUPS[2] if rating <= 2 else RATING_GROUPS[1]
        by_rating[(row["instrument"], group)].append(data)
        if row["scenario"] == "A" and rating >= 4:
            by_scenario[(row["instrument"], "A 场景好评")].append(data)
        if row["scenario"] == "B" and rating <= 2:
            by_scenario[(row["instrument"], "B 场景差评")].append(data)
        total += 1
        simulated += row["simulated"]
    reviewed, correct = db.execute(
        """SELECT count(*), coalesce(sum(r.disposition = e.action), 0)
           FROM ticket_reviews r JOIN ticket_events e ON e.id = r.event_id"""
    ).fetchone()
    return {"total": total, "simulated": simulated, "summaries": _group_means(by_rating),
            "scenario_summaries": _group_means(by_scenario),
            "review_accuracy": {"reviewed": reviewed, "correct": correct, "rate": percentage(correct, reviewed)}}
