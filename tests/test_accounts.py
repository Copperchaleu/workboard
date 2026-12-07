import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from workboard.app import create_app


BASE = "/api/work-accounts"


class WorkAccountsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = self.connect(self.root / "state")
        self.secret = "  合成样本 \t:密  "
        self.pin = "  0007 "
        self.path_id = str(uuid4())
        self.path = {"id": self.path_id, "channel": "self", "identity": "演示身份",
                     "username": "sample", "password": self.secret, "pin": self.pin}

    def connect(self, state):
        client = TestClient(create_app(state, schedule=False), base_url="http://localhost")
        self.addCleanup(client.close)
        client.headers["X-Workboard-Token"] = client.get("/api/settings").json()["token"]
        return client

    def ok(self, method, route="", data=None):
        response = self.client.request(method, BASE + route, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        if not route.endswith("/reveal"):
            self.assert_masked(payload)
        return payload

    def assert_masked(self, value):
        if isinstance(value, dict):
            self.assertFalse({"password", "pin"}.intersection(value))
            for child in value.values():
                self.assert_masked(child)
        elif isinstance(value, list):
            for child in value:
                self.assert_masked(child)
        elif isinstance(value, str):
            self.assertNotIn(self.secret, value)
            self.assertNotIn(self.pin, value)

    def reveal(self, item_id, path_id, field):
        return self.ok("POST", f"/{item_id}/reveal", {"path_id": path_id, "field": field})["value"]

    def test_masked_crud_preserves_omitted_password_replaces_and_removes_paths(self):
        self.assertEqual(self.ok("GET"), {"accounts": [], "options": {"subject": [], "platform": [], "category": []}})
        account = self.ok("POST", data={"title": "  示例账号  ", "paths": [self.path]})
        self.assertEqual((account["title"], account["status"]), ("示例账号", "incomplete"))
        identifier = account["id"]
        self.assertEqual(self.ok("GET")["accounts"], [account])
        public = account["paths"][0]
        self.assertTrue(public["has_password"] and public["has_pin"])
        self.assertNotIn("password", public)
        self.assertNotIn("pin", public)
        reveal_url = f"{BASE}/{identifier}/reveal"
        query = {"path_id": self.path_id, "field": "password"}
        self.assertEqual(self.client.post(reveal_url, json=query, headers={"X-Workboard-Token": ""}).status_code, 403)
        self.assertIn(self.client.get(reveal_url, params=query).status_code, (404, 405))
        self.assertEqual(self.reveal(identifier, self.path_id, "password"), self.secret)
        self.assertEqual(self.reveal(identifier, self.path_id, "pin"), self.pin)

        second = {"id": str(uuid4()), "channel": "agent", "password": "fixture second"}
        edited = {"title": "示例更新", "status": "verified", "paths": [
            second, {"id": self.path_id, "channel": "self", "pin": ""},
        ]}
        saved = self.ok("PUT", f"/{identifier}", edited)
        self.assertEqual([p["id"] for p in saved["paths"]], [second["id"], self.path_id])
        self.assertTrue(saved["paths"][1]["has_password"])
        self.assertFalse(saved["paths"][1]["has_pin"])
        self.assertEqual(self.reveal(identifier, self.path_id, "pin"), "")
        self.assertEqual(self.reveal(identifier, self.path_id, "password"), self.secret)
        self.assertEqual(self.reveal(identifier, second["id"], "password"), "fixture second")

        self.ok("PUT", f"/{identifier}", {"title": "示例更新", "paths": [{**second, "password": "\u0000样本"}]})
        self.assertTrue(self.ok("GET")["accounts"][0]["paths"][0]["has_password"])
        self.assertEqual(self.reveal(identifier, second["id"], "password"), "\u0000样本")
        self.assertEqual(self.client.post(reveal_url, json=query).status_code, 404)
        self.ok("DELETE", f"/{identifier}")
        self.assertEqual(self.ok("GET")["accounts"], [])

    def test_validation_never_echoes_secrets_and_invalid_edits_are_atomic(self):
        account = self.ok("POST", data={"title": "演示", "paths": [self.path]})
        bad = "SYNTHETIC-CREDENTIAL-NOT-TO-ECHO"
        invalid = [
            {"title": "", "paths": [{**self.path, "password": bad}]},
            {"title": "示例", "paths": [{**self.path, "channel": bad, "pin": bad}]},
            {"title": "示例", "paths": [{**self.path, "id": bad}]},
            {"title": "示例", "paths": [{**self.path, "pin": [bad]}]},
            {"title": "示例", "paths": [self.path, self.path]},
            {"title": "示例", "subject_id": 100, "paths": []},
            {"title": "示例", "status": bad, "paths": []},
        ]
        for payload in invalid:
            response = self.client.put(f"{BASE}/{account['id']}", json=payload)
            self.assertTrue(400 <= response.status_code < 500, response.status_code)
            self.assertNotIn(bad, response.text)
        for raw in ('{"title": "' + bad + '",', '{"title":"bad\\udc00", "notes":"' + bad + '"}'):
            response = self.client.post(BASE, content=raw, headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn(bad, response.text)
        self.assertEqual(self.ok("GET")["accounts"], [account])
        wrong_account = self.ok("POST", data={"title": "另一个事项", "paths": []})
        self.assertEqual(self.client.post(f"{BASE}/{wrong_account['id']}/reveal",
                         json={"path_id": self.path_id, "field": "password"}).status_code, 404)

    def test_options_replacement_is_scoped_and_subject_import_is_idempotent(self):
        for _ in range(2):
            resp = self.client.post("/api/settings/subjects", json={"name": "示例主体"})
            self.assertEqual(resp.status_code, 200)
            self.ok("POST", "/options/subject/import")
        catalogs = self.ok("GET")["options"]
        self.assertEqual([item["name"] for item in catalogs["subject"]], ["示例主体"])
        subject = catalogs["subject"][0]["id"]
        portal = "https://example.invalid:8443/portal/demo@workspace?view=work#login"
        first = self.ok("POST", "/options/platform", {"name": "样本 A", "website": portal})
        self.assertEqual(first["website"], portal)
        second = self.ok("POST", "/options/platform", {"name": "样本 B", "mobile_entry": "示例小程序"})
        category = self.ok("POST", "/options/category", {"name": "样本 B"})
        for body in ({"name": "样本 a"}, {"name": "示例 C", "website": "no scheme"},
                     {"name": "示例 C", "website": "javascript:alert(1)"},
                     {"name": "示例 C", "mobile_entry": "ftp://example.invalid"}):
            self.assertTrue(400 <= self.client.post(BASE + "/options/platform", json=body).status_code < 500)
        for field in ("website", "mobile_entry"):
            bad_url = "https://sample:SYNTHETIC-PRIVATE@example.invalid/portal"
            response = self.client.post(BASE + "/options/platform", json={"name": "示例入口", field: bad_url})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("SYNTHETIC-PRIVATE", response.text)
        edited = self.ok("PUT", f"/options/platform/{second['id']}", {"name": "样本新名称", "mobile_entry": "示例 App"})
        self.assertEqual(edited["mobile_entry"], "示例 App")
        account = self.ok("POST", data={"title": "示例入口", "subject_id": subject,
                                       "platform_id": first["id"], "category_id": category["id"]})
        response = self.client.delete(f"{BASE}/options/platform/{first['id']}", params={"replacement_id": subject})
        self.assertTrue(400 <= response.status_code < 500)
        self.assertEqual(self.ok("GET")["accounts"], [account])
        self.ok("DELETE", f"/options/platform/{first['id']}?replacement_id={second['id']}")
        self.ok("DELETE", f"/options/category/{category['id']}")
        self.assertEqual(self.ok("GET")["accounts"], [{**account, "platform_id": second["id"], "category_id": None}])

    def test_backup_restores_test_credentials_without_workspace(self):
        account = self.ok("POST", data={"title": "合成备份记录", "paths": [self.path]})
        archive = self.client.post("/api/backup", json={}).json()["archive"]
        restored = self.client.post("/api/restore", json={"archive": archive, "destination": str(self.root / "恢复")})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.client = self.connect(Path(restored.json()["state_dir"]))
        self.assertEqual(self.ok("GET")["accounts"], [account])
        self.assertEqual(self.reveal(account["id"], self.path_id, "password"), self.secret)
        self.assertEqual(self.reveal(account["id"], self.path_id, "pin"), self.pin)
