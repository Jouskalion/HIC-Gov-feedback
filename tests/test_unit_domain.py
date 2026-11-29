import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from db import connect, init_db
from server.access import visible_to
from server.config import BASE, session_key
from server.evaluation_service import evaluate
from server.report_service import analytics_report, percentage, public_stats
from server.rules import record_id
from server.survey_service import save_survey, survey_scores
from server.ticket_service import reference_review, stage_durations, transition
from services import RuleError, text


class RuleTests(unittest.TestCase):
    def test_score_extremes_midpoint_and_reversed_items(self):
        for values, expected in (([1]*5,0),([3]*5,50),([5]*5,100)):
            self.assertEqual(survey_scores("course5",values,[0,20,40,60,80,100]),(expected,50.0))
        self.assertEqual(survey_scores("sus10",[5,1]*5,[0]*6),(100,0))
        self.assertEqual(survey_scores("sus10",[1,5]*5,[100]*6),(0,100))
        for index in range(10):
            answers=[3]*10
            answers[index]=4
            self.assertEqual(survey_scores("sus10",answers,[35]*6)[0],52.5 if index%2==0 else 47.5)

    def test_invalid_answer_types_and_dimensions(self):
        for args in (("course5",[],[0]*6), ("sus10",[2]*5,[0]*6), ("course5",[True]*5,[0]*6),
                     ("course5",[1]*5,[1]*5), ("course5",[1]*5,[-1]*6), ("course5",[1]*5,[101]*6),
                     ("course5",[1]*5,[False]*6), ("unknown",[3]*5,[0]*6)):
            with self.subTest(args=args), self.assertRaises(RuleError):
                survey_scores(*args)

    def test_ids_text_and_denominators(self):
        for valid in (1,"1", (1<<63)-1):
            self.assertEqual(record_id(valid,"测试"),int(valid))
        for value in (True,0,-1,1<<63,[],{},"1.5"):
            with self.assertRaises(RuleError):
                record_id(value,"测试")
        self.assertEqual(text("  说明  "),"说明")
        for value in (None,[],42,"x"*51):
            with self.assertRaises(RuleError):
                text(value,50)
        self.assertIsNone(percentage(0,0))
        self.assertEqual(percentage(1,3),33.3)

    def test_role_read_scope(self):
        for role in ("citizen","window","rectifier","admin","supervisor"):
            where,values=visible_to({"role":role,"id":11,"department_id":7},"owner","dept")
            if role=="citizen":
                self.assertEqual((where,values),(" WHERE owner = ?",(11,)))
            elif role in ("admin","supervisor"):
                self.assertEqual((where,values),("",()))
            else:
                self.assertEqual((where,values),(" WHERE dept = ?",(7,)))

    def test_stage_clock_ignores_reminders_and_retains_return_visits(self):
        def at(second):
            return f"2026-11-29T10:00:{second:02d}+08:00"
        rows=[{"action":a,"to_status":s,"created_at":at(t)} for a,s,t in
              [("create","pending",0),("remind","pending",5),("dispatch","dispatched",10),
               ("invalid","feedback",15),("reopen","dispatched",25),("valid","rectifying",30),
               ("plan","rectifying",31),("feedback","feedback",40),("accept","closed",50)]]
        stages=stage_durations(rows,at(59))
        self.assertEqual([x["seconds"] for x in stages],[10,5,10,5,10,10,None])
        self.assertEqual(stages[-1]["left_at"],None)
        snap=[{"action":"seed","to_status":"rectifying","created_at":at(1)}]
        self.assertIsNone(stage_durations(snap,at(59))[0]["seconds"])
        self.assertEqual(stage_durations([],at(59)),[])

    def test_session_key_first_and_parallel_start(self):
        with tempfile.TemporaryDirectory() as root:
            with ThreadPoolExecutor(max_workers=8) as pool:
                keys=list(pool.map(lambda _:session_key(Path(root)),range(20)))
            self.assertEqual(len(set(keys)),1)
            self.assertEqual(len(keys[0]),64)
            self.assertEqual(session_key(Path(root)),keys[0])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.db=connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((BASE/"schema.sql").read_text(encoding="utf-8"))
        self.db.execute("INSERT INTO departments VALUES (1,'服务中心','天河区')")
        for uid,role in [(1,"citizen"),(2,"admin"),(3,"rectifier"),(4,"supervisor"),(5,"citizen")]:
            self.db.execute("INSERT INTO users VALUES (?,?,'unused','课堂测试',?,?)",
                            (uid,f"test_{uid}",role,1 if role=="rectifier" else None))
        self.db.execute("""INSERT INTO cases (id,number,user_id,department_id,title,channel,scenario,created_at,simulated)
                           VALUES (1,'TEST-1',1,1,'办事指南','web','B','2026-11-26',1)""")
        self.people={r["role"]:dict(r) for r in self.db.execute("SELECT * FROM users WHERE id<5")}
        self.db.commit()

    def test_direct_review_lifecycle_and_grouped_report(self):
        people=self.people
        ticket=evaluate(self.db,people["citizen"],{"case_id":1,"rating":1,"channel":"onsite","tags":["等待时间长"]})
        tid=ticket["ticket_id"]
        self.assertEqual(save_survey(self.db,1,{"evaluation_id":ticket["evaluation_id"],"answers":[3]*5,"tlx":[60]*6}),
                         {"usability_score":50,"workload_score":60.0})
        sequence=[("admin","dispatch",{"assignee_id":3}), ("rectifier","invalid",{}), ("citizen","reopen",{}),
                  ("rectifier","valid",{}), ("rectifier","plan",{}), ("supervisor","remind",{}),
                  ("rectifier","feedback",{}), ("citizen","accept",{})]
        for version,(role,action,extra) in enumerate(sequence,1):
            info=transition(self.db,people[role],tid,{"action":action,"version":version,"detail":"根据模拟记录形成的独立说明",**extra})
            self.assertEqual(info["version"],version+1)
        event_id=self.db.execute("SELECT id FROM ticket_events WHERE action='valid'").fetchone()[0]
        reference_review(self.db,people["supervisor"],tid,{"event_id":event_id,"disposition":"valid","reason":"独立核对服务窗口记录"})
        report=analytics_report(self.db)
        self.assertEqual(report["review_accuracy"]["rate"],100.0)
        self.assertEqual(report["scenario_summaries"][0]["tlx"],[60]*6)
        stats=public_stats(self.db,{"region":"天河区","target":"service"})
        self.assertEqual((stats["total"],stats["valid"],stats["rectified"],stats["positive_rate"]),(1,1,1,0.0))
        self.assertNotIn("user_id",stats["recent"][0])

    def test_valid_reopen_and_stale_version(self):
        tid=evaluate(self.db,self.people["citizen"],{"case_id":1,"rating":2,"comment":"材料清单不清楚"})["ticket_id"]
        for version,(role,action) in enumerate([("admin","dispatch"),("rectifier","valid"),("rectifier","plan"),
                                                ("rectifier","feedback"),("citizen","reopen")],1):
            transition(self.db,self.people[role],tid,{"action":action,"version":version,"detail":"完整说明需要进一步澄清",
                                                      "assignee_id":3})
        current=self.db.execute("SELECT * FROM tickets WHERE id=?",(tid,)).fetchone()
        self.assertEqual((current["status"],current["feedback"]),("rectifying",""))
        with self.assertRaises(RuleError) as error:
            transition(self.db,self.people["rectifier"],tid,{"action":"feedback","version":1})
        self.assertEqual(error.exception.status,409)

    def test_prior_rows_survive_idempotent_schema_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"old.sqlite3"
            with closing(sqlite3.connect(path)) as disk:
                self.db.backup(disk)
                disk.execute("DROP TABLE ticket_reviews")
                disk.commit()
            init_db(path)
            init_db(path)
            with closing(connect(path)) as db:
                self.assertEqual(db.execute("SELECT number FROM cases").fetchone()[0],"TEST-1")
                self.assertEqual(db.execute("SELECT count(*) FROM users").fetchone()[0],5)
                self.assertEqual(db.execute("SELECT count(*) FROM ticket_reviews").fetchone()[0],0)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
