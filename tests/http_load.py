"""Submit 100 simultaneous evaluations over real HTTP and independently check SQLite."""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from math import ceil
from time import perf_counter
from urllib.parse import urlsplit

from live_support import isolated_server


class Client:
    def __init__(self, base):
        self.address = urlsplit(base).netloc
        self.cookies = SimpleCookie()
        self.csrf = self.request("/session")["csrf"]

    def request(self, path, data=None, expected=200):
        headers = {"Accept": "application/json"}
        if self.cookies:
            headers["Cookie"] = self.cookies.output(header="", sep=";").strip()
        if data is not None:
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        with closing(HTTPConnection(self.address, timeout=45)) as conn:
            conn.request(
                "GET" if data is None else "POST",
                "/api" + path,
                None if data is None else json.dumps(data),
                headers,
            )
            response = conn.getresponse()
            for name, value in response.getheaders():
                if name.lower() == "set-cookie":
                    self.cookies.load(value)
            body = json.loads(response.read())
            if response.status != expected:
                raise AssertionError((path, response.status, body))
            return body


def run(base, database):
    count = 100

    def prepare(index):
        client = Client(base)
        name = f"course_load_{index}"
        client.request(
            "/register", {"username": name, "name": name, "password": "CourseDemo123"}, 201
        )
        client.csrf = client.request("/login", {"username": name, "password": "CourseDemo123"})[
            "csrf"
        ]
        cid = client.request("/cases", {"department_id": index % 4 + 1}, 201)["id"]
        return client, cid, index % 5 + 1

    with ThreadPoolExecutor(max_workers=4) as pool:
        clients = list(pool.map(prepare, range(count)))
    gate = threading.Barrier(count, timeout=30)

    def submit(item):
        client, case, rating = item
        gate.wait()
        start = perf_counter()
        record = client.request(
            "/evaluations", {"case_id": case, "rating": rating, "comment": "HTTP 并发课堂测试"}, 201
        )
        assert (record["ticket_id"] is not None) == (rating <= 2)
        return (perf_counter() - start) * 1000

    with ThreadPoolExecutor(max_workers=count) as pool:
        ms = sorted(pool.map(submit, clients))
    with closing(sqlite3.connect(database)) as db:
        counts = db.execute(
            """SELECT count(DISTINCT e.id), count(DISTINCT e.user_id), count(DISTINCT t.id), count(ev.id)
               FROM evaluations e LEFT JOIN tickets t ON t.evaluation_id=e.id
               LEFT JOIN ticket_events ev ON ev.ticket_id=t.id AND ev.action='create'
               WHERE e.comment='HTTP 并发课堂测试'"""
        ).fetchone()
        assert counts == (100, 100, 40, 40), counts
        mismatches = db.execute(
            """SELECT e.id FROM evaluations e LEFT JOIN tickets t ON t.evaluation_id=e.id
               LEFT JOIN ticket_events ev ON ev.ticket_id=t.id AND ev.action='create'
               WHERE e.comment='HTTP 并发课堂测试' GROUP BY e.id, e.rating
               HAVING count(DISTINCT t.id) != (e.rating <= 2) OR count(ev.id) != (e.rating <= 2)"""
        ).fetchall()
        assert not mismatches, mismatches
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    return {
        "http_201": len(ms),
        "evaluations": counts[0],
        "citizens": counts[1],
        "tickets": counts[2],
        "creation_events": counts[3],
        "p50_ms": round(ms[ceil(count * 0.50) - 1], 1),
        "p95_ms": round(ms[ceil(count * 0.95) - 1], 1),
        "max_ms": round(ms[-1], 1),
    }


if __name__ == "__main__":
    with isolated_server() as (url, path):
        print(json.dumps(run(url, path), ensure_ascii=False))
