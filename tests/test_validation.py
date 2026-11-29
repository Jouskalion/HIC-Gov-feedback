import csv
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

from db import connect
from support import WorkflowCase


class BoundaryTests(WorkflowCase):
    def test_window_scope_when_creating_cases(self):
        self.login("window")
        self.post("/cases", {"department_id": 2}, 403)
        cid = self.post("/cases", {}, 201)["id"]
        cases = self.client.get("/api/cases").json["items"]
        self.assertEqual(next(row["department_id"] for row in cases if row["id"] == cid), 1)

    def test_invalid_identifiers_and_negative_reason(self):
        self.login("citizen")
        cid = self.post("/cases", {}, 201)["id"]
        for value in (None, [], {}, False, 2**70):
            with self.subTest(value=value):
                self.post("/evaluations", {"case_id": value, "rating": 4}, 400)
                self.post("/messages", {"case_id": value}, 400)
        for data in ({"tags": ["  "]}, {"tags": [""]}, {"tags": [False]}, {"comment": "   "}):
            with self.subTest(data=data):
                self.post("/evaluations", {"case_id": cid, "rating": 1, **data}, 400)
        self.post("/evaluations", {"case_id": str(cid), "rating": 1, "tags": ["  告知不清  "]}, 201)
        item = self.client.get("/api/evaluations").json["items"][0]
        self.assertNotIn("  ", item["tags"])

    def test_all_channels_targets_and_rating_thresholds(self):
        self.login("citizen")
        for i, rating in enumerate((1, 2, 3, 4, 5)):
            channel = ("web", "mobile", "onsite", "sms")[i % 4]
            cid = self.post("/cases", {"channel":channel}, 201)["id"]
            for target in ("service", "guide", "window"):
                with self.subTest(channel=channel, rating=rating, target=target):
                    data = {"case_id": cid, "target": target, "rating": rating, "comment":"课堂模拟"}
                    result = self.post("/evaluations", data, 201)
                    self.assertEqual(result["ticket_id"] is not None, rating <= 2)
                    self.post("/evaluations", data, 409)
            rows = [row for row in self.client.get("/api/evaluations").json["items"] if row["case_id"] == cid]
            self.assertEqual({row["channel"] for row in rows}, {channel})
            self.assertEqual(len(rows), 3)

    def test_invitation_expired_unfinished_and_ownership(self):
        self.login("citizen")
        cid = self.post("/cases", {}, 201)["id"]
        token = self.post("/messages", {"case_id":cid}, 201)["token"]
        self.post("/register", {"username":"reader", "name":"另一名群众", "password":"Demo2026!"}, 201)
        self.login("reader")
        self.assertEqual(self.client.get("/api/invite/" + token).status_code, 403)
        self.post("/messages", {"case_id":cid}, 403)
        self.login("citizen")
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE messages SET expires_at='2000-01-01T00:00:00+08:00' WHERE token=?", (token,))
            db.execute("UPDATE cases SET status='processing' WHERE id=?", (cid,))
        self.assertEqual(self.client.get("/api/invite/" + token).status_code, 410)
        self.post("/messages", {"case_id":cid}, 409)
        self.post("/evaluations", {"case_id":cid, "rating":4}, 400)

    def test_survey_ownership_and_bad_durations(self):
        e, _ = self.evaluation(3)
        data = {"evaluation_id":e["evaluation_id"], "answers":[3]*5, "tlx":[0,10,20,30,40,50]}
        for bad in (-1, True, "10", 86401):
            self.post("/surveys", {**data,"task_seconds":bad}, 400)
        self.post("/register", {"username":"otherperson","name":"同学","password":"Demo2026!"}, 201)
        self.login("otherperson")
        self.post("/surveys", data, 403)
        self.login("citizen")
        self.post("/surveys", {**data, "task_seconds": 1.25}, 201)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT task_seconds FROM surveys WHERE evaluation_id=?",
                                        (data["evaluation_id"],)).fetchone()[0], 1.25)

    def test_empty_csv_still_has_headers(self):
        self.login("supervisor")
        with closing(connect(self.path)) as db, db:
            db.execute("DELETE FROM surveys")
        for kind, first in (("surveys","id"), ("survey-summary","分组口径")):
            response = self.client.get("/api/export/" + kind)
            rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], first)

    def test_atomic_rollback_on_storage_failure(self):
        self.login("citizen")
        cid = self.post("/cases", {}, 201)["id"]
        with closing(connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER test_storage_failure BEFORE INSERT ON ticket_events
                          BEGIN SELECT RAISE(ABORT, 'injected test failure'); END""")
        with self.assertLogs(self.app.logger, "ERROR"):
            self.post("/evaluations", {"case_id":cid,"rating":2,"tags":["等待过久"]}, 500)
        with closing(connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM evaluations WHERE case_id=?", (cid,)).fetchone()[0], 0)
            db.execute("DROP TRIGGER test_storage_failure")
        result = self.post("/evaluations", {"case_id":cid,"rating":2,"tags":["等待过久"]}, 201)
        self.login("admin")
        tid = result["ticket_id"]
        with closing(connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON ticket_events
                          BEGIN SELECT RAISE(ABORT, 'injected test failure'); END""")
        with self.assertLogs(self.app.logger, "ERROR"):
            self.post(f"/tickets/{tid}/actions", {"action":"dispatch","version":1,"assignee_id":4}, 500)
        detail = self.client.get(f"/api/tickets/{tid}").json
        self.assertEqual((detail["ticket"]["status"], detail["ticket"]["version"], len(detail["events"])),
                         ("pending", 1, 1))

    def _race(self, url, data, uid, count=12):
        gate = Barrier(count)
        def submit(_):
            client = self.app.test_client()
            with client.session_transaction() as session:
                session.update(uid=uid, csrf="classroom-race")
            gate.wait(timeout=15)
            return client.post("/api" + url, json=data, headers={"X-CSRF-Token":"classroom-race"}).status_code
        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(submit, range(count)))

    def test_concurrent_retries_create_one_evaluation_ticket_and_survey(self):
        self.login("citizen")
        cid = self.post("/cases", {}, 201)["id"]
        result = self._race("/evaluations", {"case_id":cid,"rating":1,"tags":["材料重复"]}, 1)
        self.assertCountEqual(result, [201] + [409]*11)
        with closing(connect(self.path)) as db:
            eid, tid = db.execute("""SELECT e.id, t.id FROM evaluations e JOIN tickets t ON t.evaluation_id=e.id
                                     WHERE e.case_id=?""", (cid,)).fetchone()
            self.assertEqual(db.execute("SELECT count(*) FROM ticket_events WHERE ticket_id=?", (tid,)).fetchone()[0], 1)
        survey = self._race("/surveys", {"evaluation_id":eid,"answers":[3]*5,"tlx":[40]*6}, 1)
        self.assertCountEqual(survey, [201]+[409]*11)

    def test_concurrent_dispatch_commits_once(self):
        result, _ = self.evaluation()
        tid = result["ticket_id"]
        codes = self._race(f"/tickets/{tid}/actions", {"action":"dispatch","version":1,"assignee_id":4}, 3)
        self.assertCountEqual(codes,[200]+[409]*11)
        state = self.client.get(f"/api/tickets/{tid}").json
        self.assertEqual((state["ticket"]["version"],len(state["events"])),(2,2))
