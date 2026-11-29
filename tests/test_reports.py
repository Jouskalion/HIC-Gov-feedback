import csv
import io
from contextlib import closing

from db import connect
from server.report_service import analytics_report, public_stats
from support import WorkflowCase


class ReportTests(WorkflowCase):
    def test_same_name_departments_and_weighted_region(self):
        with closing(connect(self.path)) as db, db:
            rows = db.execute("SELECT id, name, region FROM departments ORDER BY id").fetchall()
            db.execute("UPDATE departments SET name=?, region=? WHERE id=?", (rows[0]["name"], rows[0]["region"], rows[1]["id"]))
            db.execute("INSERT INTO departments (name, region) VALUES ('零样本部门','空白区域')")
            report = public_stats(db, {})
            self.assertEqual(len(report["departments"]), 5)
            region = next(r for r in report["regions"] if r["name"] == rows[0]["region"])
            independent = db.execute("""SELECT count(*), sum(e.rating>=4), sum(t.disposition='valid'),
                     sum(t.disposition='valid' AND t.status='closed')
                     FROM evaluations e JOIN cases c ON c.id=e.case_id JOIN departments d ON d.id=c.department_id
                     LEFT JOIN tickets t ON t.evaluation_id=e.id WHERE d.region=?""", (rows[0]["region"],)).fetchone()
            total, good, valid, rectified = independent
            self.assertEqual((region["total"],region["positive"],region["valid"],region["rectified"]),
                             (total, good, valid, rectified))
            self.assertEqual(region["positive_rate"], round(100*good/total,1))
            self.assertEqual(region["rectification_rate"],round(100*rectified/valid,1) if valid else None)
            self.assertEqual(sum(r["total"] for r in report["regions"]),report["total"])
            self.assertIsNone(next(r for r in report["regions"] if r["name"]=="空白区域")["positive_rate"])

    def test_inclusive_dates_and_empty_result(self):
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE evaluations SET created_at='2020-03-10T23:59:59+08:00' WHERE id=1")
        url="/api/public/stats"
        stats=self.client.get(url+"?start=2020-03-10&end=2020-03-10").json
        self.assertEqual((stats["total"],stats["recent"][0]["id"]), (1,1))
        empty=self.client.get(url+"?start=2020-03-11&end=2020-03-11").json
        self.assertEqual(empty["total"],0)
        self.assertIsNone(empty["average_score"])
        for query in ("start=bad","end=2026-02-30","start=2026-10-02&end=2026-10-01"):
            self.assertEqual(self.client.get(url+"?"+query).status_code,400)

    def test_scenarios_instruments_and_csv_agree(self):
        with closing(connect(self.path)) as db:
            report=analytics_report(db)
            counts={}
            for row in db.execute("""SELECT c.scenario,e.rating,s.instrument,s.usability_score,s.workload_score
                      FROM surveys s JOIN evaluations e ON e.id=s.evaluation_id JOIN cases c ON c.id=e.case_id"""):
                if row["scenario"]=="A" and row["rating"]>=4:
                    key=("A 场景好评",row["instrument"])
                elif row["scenario"]=="B" and row["rating"]<=2:
                    key=("B 场景差评",row["instrument"])
                else:
                    continue
                counts.setdefault(key,[]).append(row)
            for group in report["scenario_summaries"]:
                rows=counts.pop((group["group"],group["instrument"]))
                self.assertEqual(group["n"],len(rows))
                self.assertEqual(group["workload"],round(sum(r["workload_score"] for r in rows)/len(rows),1))
            self.assertFalse(counts)
        self.login("supervisor")
        csv_rows=list(csv.DictReader(io.StringIO(self.client.get("/api/export/survey-summary").data.decode("utf-8-sig"))))
        self.assertEqual(len(csv_rows),len(report["summaries"])+len(report["scenario_summaries"]))
        self.assertEqual(len(csv_rows[0]),12)

    def test_review_agreement_uses_independent_reference(self):
        result,_=self.evaluation()
        tid=result["ticket_id"]
        self.login("admin")
        self.action(tid,"dispatch",assignee_id=4)
        self.action(tid,"valid")
        self.login("supervisor")
        detail=self.client.get(f"/api/tickets/{tid}").json
        self.assertTrue(detail["can_review"])
        event_id=detail["decision_event_id"]
        path=f"/tickets/{tid}/review"
        base={"reason":"已对照窗口原始接待记录","event_id":event_id}
        self.post(path,{**base,"event_id":event_id+1,"disposition":"valid"},409)
        self.post(path,{**base,"disposition":"invalid"})
        def summary():
            return self.client.get("/api/analytics").json["review_accuracy"]
        self.assertEqual(summary(),{"reviewed":1,"correct":0,"rate":0.0})
        self.post(path,{**base,"disposition":"valid"})
        self.assertEqual(summary(),{"reviewed":1,"correct":1,"rate":100.0})
        self.login("rectifier")
        self.post(path,{**base,"disposition":"valid"},403)

    def test_supervisor_cannot_mark_own_decision(self):
        result,_=self.evaluation()
        tid=result["ticket_id"]
        self.login("supervisor")
        self.action(tid,"dispatch",assignee_id=4)
        self.action(tid,"invalid","已核对书面清单及窗口录音。")
        state=self.client.get(f"/api/tickets/{tid}").json
        self.assertFalse(state["can_review"])
        self.post(f"/tickets/{tid}/review",{"disposition":"invalid","reason":"核对原始记录结果一致",
                                           "event_id":state["decision_event_id"]},403)
        self.assertIsNone(self.client.get("/api/analytics").json["review_accuracy"]["rate"])

    def test_invalid_closure_excluded_from_rectification(self):
        baseline=self.client.get("/api/public/stats").json
        result,_=self.evaluation()
        tid=result["ticket_id"]
        self.login("admin")
        self.action(tid,"dispatch",assignee_id=4)
        self.action(tid,"invalid","已确认办事材料清单与窗口说明一致。")
        self.login("citizen")
        self.action(tid,"accept")
        updated=self.client.get("/api/public/stats").json
        self.assertEqual(updated["negative"],baseline["negative"]+1)
        self.assertEqual((updated["valid"],updated["rectified"]),(baseline["valid"],baseline["rectified"]))
