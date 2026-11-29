"""Test route contracts with the database and domain calls replaced at their boundaries."""

import csv
import io
import unittest
from unittest.mock import MagicMock, patch

from app import create_app
from server.rules import RuleError


class RouteContractTests(unittest.TestCase):
    def setUp(self):
        with patch("app.init_db"):
            app = create_app({"TESTING": True, "SECRET_KEY": "route-unit-key"})
        self.client = app.test_client()
        self.csrf = self.client.get("/api/session").json["csrf"]

    def sign_in_as(self, role):
        user = {"id": 17, "role": role, "name": "测试账号", "username": role, "department_id": 1}
        lookup = self.enterContext(patch("server.lifecycle.get_db"))
        lookup.return_value.execute.return_value.fetchone.return_value = user
        with self.client.session_transaction() as session:
            session["uid"] = user["id"]
        return user

    def post(self, path, data):
        return self.client.post("/api" + path, json=data, headers={"X-CSRF-Token": self.csrf})

    def transaction(self, module):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        self.enterContext(patch(f"server.routes.{module}.get_db", return_value=connection))
        return connection

    def test_evaluation_returns_service_receipt_after_committing(self):
        user = self.sign_in_as("citizen")
        db = self.transaction("evaluations")
        receipt = {"evaluation_id": 51, "ticket_id": 12}
        data = {"case_id": 30, "rating": 1, "target": "window"}
        with patch("server.routes.evaluations.evaluate", return_value=receipt) as submit:
            response = self.post("/evaluations", data)
        self.assertEqual((response.status_code, response.json), (201, receipt))
        db.execute.assert_called_once_with("BEGIN IMMEDIATE")
        submit.assert_called_once_with(db, user, data)
        db.__exit__.assert_called_once_with(None, None, None)

    def test_stale_ticket_change_leaves_the_transaction_with_an_error(self):
        user = self.sign_in_as("rectifier")
        db = self.transaction("tickets")
        data = {"action": "feedback", "version": 3, "detail": "已确认情况"}
        stale = RuleError("该工单已更新", 409)
        with patch("server.routes.tickets.transition", side_effect=stale) as update:
            response = self.post("/tickets/24/actions", data)
        self.assertEqual((response.status_code, response.json), (409, {"error": stale.message}))
        db.execute.assert_called_once_with("BEGIN IMMEDIATE")
        update.assert_called_once_with(db, user, 24, data)
        self.assertIs(db.__exit__.call_args.args[1], stale)

    def test_supervisor_passes_the_specific_decision_event_to_review(self):
        user = self.sign_in_as("supervisor")
        db = self.transaction("tickets")
        data = {"event_id": 51, "disposition": "invalid", "reason": "独立核对办理材料"}
        with patch("server.routes.tickets.reference_review") as review:
            response = self.post("/tickets/24/review", data)
        self.assertEqual((response.status_code, response.json), (200, {"ok": True}))
        review.assert_called_once_with(db, user, 24, data)

    def test_department_staff_cannot_record_independent_review(self):
        self.sign_in_as("rectifier")
        with patch("server.routes.tickets.get_db") as db:
            response = self.post("/tickets/24/review", {"event_id": 51})
        self.assertEqual(response.status_code, 403)
        db.assert_not_called()

    def test_survey_binds_answers_to_the_session_user(self):
        user = self.sign_in_as("citizen")
        db = self.transaction("evaluations")
        data = {"evaluation_id": 30, "answers": [4] * 5, "tlx": [25] * 6}
        scores = {"usability_score": 75, "workload_score": 25.0}
        with patch("server.routes.evaluations.save_survey", return_value=scores) as save:
            response = self.post("/surveys", data)
        self.assertEqual((response.status_code, response.json), (201, scores))
        save.assert_called_once_with(db, user["id"], data)

    def test_public_filters_reach_reporting_service_and_response_is_uncached(self):
        with (
            patch("server.routes.reports.get_db") as connection,
            patch("server.routes.reports.public_stats", return_value={"total": 0}) as stats,
        ):
            response = self.client.get(
                "/api/public/stats", query_string={"region": "天河区", "target": "guide"}
            )
        self.assertEqual(response.json, {"total": 0})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        db, filters = stats.call_args.args
        self.assertIs(db, connection.return_value)
        self.assertEqual(dict(filters), {"region": "天河区", "target": "guide"})

    def test_summary_csv_preserves_six_dimensions_and_instrument(self):
        self.sign_in_as("supervisor")
        group = {
            "instrument": "course5",
            "group": "A 场景好评",
            "n": 2,
            "usability": 75,
            "workload": 25,
            "tlx": [0, 10, 20, 30, 40, 50],
        }
        report = {"summaries": [], "scenario_summaries": [group]}
        with (
            patch("server.routes.reports.get_db"),
            patch("server.routes.reports.analytics_report", return_value=report),
        ):
            response = self.client.get("/api/export/survey-summary")
        self.assertEqual(response.status_code, 200)
        self.assertIn("survey-summary.csv", response.headers["Content-Disposition"])
        header, row = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(header), len(row))
        self.assertEqual(
            row,
            [
                "模拟场景",
                "course5",
                "A 场景好评",
                "2",
                "75",
                "25",
                "0",
                "10",
                "20",
                "30",
                "40",
                "50",
            ],
        )
