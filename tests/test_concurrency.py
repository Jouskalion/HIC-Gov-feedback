"""One real Flask session and one owned case for each concurrent simulated user."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from time import perf_counter

from db import connect
from support import WorkflowCase


class ConcurrentUsers(WorkflowCase):
    def test_100_independent_accounts_submit_together(self):
        count = 100
        with closing(connect(self.path)) as db, db:
            shared = db.execute("SELECT password FROM users WHERE username='citizen'").fetchone()[0]
            db.executemany("INSERT INTO users (username,password,name,role) VALUES (?, ?, ?, 'citizen')",
                           [(f"load_{i}", shared, f"模拟用户{i}") for i in range(count)])

        def prepare(i):
            client = self.app.test_client()
            token = client.get("/api/session").json["csrf"]
            login = client.post("/api/login", json={"username":f"load_{i}", "password":"Demo2026!"},
                                headers={"X-CSRF-Token":token})
            self.assertEqual(login.status_code,200)
            headers = {"X-CSRF-Token":login.json["csrf"]}
            case = client.post("/api/cases",json={"department_id":i%4+1},headers=headers)
            self.assertEqual(case.status_code,201)
            return client, headers, case.json["id"], i%5+1

        with ThreadPoolExecutor(max_workers=4) as pool:
            users = list(pool.map(prepare,range(count)))
        gate = Barrier(count)

        def submit(item):
            client, headers, cid, rating = item
            gate.wait(timeout=30)
            start=perf_counter()
            response=client.post("/api/evaluations",headers=headers,
                json={"case_id":cid,"rating":rating,"comment":"课堂并发混合评分"})
            return response.status_code, (perf_counter()-start)*1000

        with ThreadPoolExecutor(max_workers=count) as pool:
            results=list(pool.map(submit,users))
        self.assertEqual([status for status,_ in results],[201]*count)
        with closing(connect(self.path)) as db:
            check=db.execute("""SELECT count(*), count(DISTINCT e.user_id), count(t.id), count(l.id)
                           FROM evaluations e LEFT JOIN tickets t ON t.evaluation_id=e.id
                           LEFT JOIN ticket_events l ON l.ticket_id=t.id AND l.action='create'
                           WHERE e.comment='课堂并发混合评分'""").fetchone()
            self.assertEqual(tuple(check),(100,100,40,40))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        elapsed=sorted(ms for _,ms in results)
        print(f"100 accounts (WSGI + SQLite): p50={elapsed[49]:.1f} ms, p95={elapsed[94]:.1f} ms, max={elapsed[-1]:.1f} ms")
