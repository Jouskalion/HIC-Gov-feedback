"""Shared disposable database and API helpers."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app import create_app


class WorkflowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.TemporaryDirectory()
        cls.template = Path(cls.root.name) / "template.sqlite"
        create_app({"DATABASE": str(cls.template), "SECRET_KEY": "fixture-key", "TESTING": True})

    @classmethod
    def tearDownClass(cls):
        cls.root.cleanup()

    def setUp(self):
        self.path = Path(self.root.name) / (self._testMethodName + ".sqlite")
        with closing(sqlite3.connect(self.template)) as source, closing(sqlite3.connect(self.path)) as target:
            source.backup(target)
        self.app = create_app({"DATABASE": str(self.path), "TESTING": True, "SECRET_KEY": "test-session-key"})
        self.client = self.app.test_client()
        self.csrf = self.client.get("/api/session").json["csrf"]

    def post(self, url, data, expected=200):
        response = self.client.post("/api" + url, json=data, headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(response.status_code, expected, response.json)
        return response.json

    def login(self, name):
        self.csrf = self.post("/login", {"username": name, "password": "Demo2026!"})["csrf"]

    def evaluation(self, rating=1):
        self.login("citizen")
        case = self.post("/cases", {"scenario": "B", "department_id": 1, "channel": "onsite"}, 201)["id"]
        result = self.post("/evaluations", {"case_id": case, "rating": rating,
                                          "comment": "材料清单缺少说明，造成多次往返。"}, 201)
        return result, case

    def action(self, tid, action, detail="已经核对服务记录，确认材料清单遗漏。", **extra):
        ticket = self.client.get(f"/api/tickets/{tid}").json["ticket"]
        return self.post(f"/tickets/{tid}/actions",
                         {"action": action, "version": ticket["version"], "detail": detail, **extra})
