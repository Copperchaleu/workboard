import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from workboard import instance_control as control
from workboard.app import create_app


class InstanceControlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.app = create_app(self.state, schedule=False)
        self.server = SimpleNamespace(should_exit=False)
        self.port = 9789
        self.owner = self.state / ".workboard-restart/owner.json"
        self.address = "127.0.0.1"

        async def application(scope, receive, send):
            if scope["type"] == "http":
                scope = {**scope, "client": (self.address, 44444)}
            await self.app(scope, receive, send)

        self.client = TestClient(application, base_url=f"http://127.0.0.1:{self.port}")
        self.addCleanup(self.client.close)

    def advertising(self):
        return control.advertise_instance(self.state, self.port, self.app, self.server)

    def test_control_directory_can_be_prepared_before_first_launch(self):
        state = self.state / "new" / "state"
        location = control.control_directory(state)
        self.assertEqual(location, state / ".workboard-restart")
        self.assertTrue(location.is_dir())
        self.assertFalse((location / "owner.json").exists())
        if os.name != "nt":
            self.assertEqual(location.stat().st_uid, os.geteuid())

    @unittest.skipIf(os.name == "nt", "Windows directory symlinks may require special privileges")
    def test_linked_control_directory_is_rejected_without_touching_target(self):
        target = self.state / "elsewhere"
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        self.owner.parent.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(OSError, "普通目录"):
            control.control_directory(self.state)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
        self.assertEqual(list(target.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Uses native Windows ACLs")
    def test_windows_directory_and_file_allow_only_owner_and_system(self):
        command = """
            $acl=Get-Acl -LiteralPath $env:WORKBOARD_TEST_ACL
            $acl.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier]) |
              ForEach-Object { $_.IdentityReference.Value }
        """
        with self.advertising():
            for path in (self.owner.parent, self.owner):
                allowed = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", command],
                                                  env={**os.environ, "WORKBOARD_TEST_ACL": str(path)}, text=True)
                self.assertEqual(set(allowed.splitlines()), {"S-1-3-4", "S-1-5-18"})

    def signed_headers(self):
        owner = json.loads(self.owner.read_bytes())
        nonce = "1" * 32
        return {"X-Workboard-Nonce": nonce, "X-Workboard-State": owner["state_id"],
                "X-Workboard-Proof": control._proof(bytes.fromhex(owner["key"]), "request",
                                                    owner["state_id"], self.port, nonce)}

    def test_signed_handoff_and_cleanup(self):
        # Bridge the stdlib client to ASGI so both ends use their actual protocol in this test.
        connection = Mock()
        def request(method, path, body, headers):
            response = self.client.request(method, path, content=body, headers=headers)
            connection.getresponse.return_value.status = response.status_code
            connection.getresponse.return_value.read.return_value = response.content
        connection.request.side_effect = request
        with self.advertising(), patch.object(control.http.client, "HTTPConnection", return_value=connection) as connect:
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(self.owner.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(self.owner.parent.stat().st_mode), 0o700)
            self.assertTrue(control.request_shutdown(self.state))
            connect.assert_called_once_with("127.0.0.1", self.port, timeout=0.45)
            self.assertTrue(self.server.should_exit)
        self.assertFalse(self.owner.exists())
        self.assertFalse(control.request_shutdown(self.state))

    def test_only_non_browser_loopback_client_with_distinct_secret_can_stop(self):
        with self.advertising():
            settings = self.client.get("/api/settings").json()
            self.assertNotIn(json.loads(self.owner.read_bytes())["key"], json.dumps(settings))
            signed = self.signed_headers()
            for headers in ({}, {"X-Workboard-Token": settings["token"]},
                            {**signed, "Origin": f"http://127.0.0.1:{self.port}"},
                            {**signed, "Sec-Fetch-Site": "same-origin"},
                            {**signed, "Host": "localhost"}, {**signed, "X-Workboard-State": "other"}):
                self.assertEqual(self.client.post(control._ENDPOINT, headers=headers).status_code, 403)
            self.address = "192.0.2.1"
            self.assertEqual(self.client.post(control._ENDPOINT, headers=signed).status_code, 403)
            self.assertFalse(self.server.should_exit)
        self.assertFalse(self.owner.exists())

    def test_stale_wrong_state_and_unverified_ack(self):
        with self.advertising(), tempfile.TemporaryDirectory() as other_dir:
            other = Path(other_dir)
            (other / control._OWNER).parent.mkdir()
            (other / control._OWNER).write_bytes(self.owner.read_bytes())
            with patch.object(control.http.client, "HTTPConnection") as connect:
                self.assertFalse(control.request_shutdown(other))
                connect.assert_not_called()
                connection = connect.return_value
                connection.getresponse.return_value.status = 200
                connection.getresponse.return_value.read.return_value = b'{"status":"shutting-down","ack":"fake"}'
                self.assertFalse(control.request_shutdown(self.state))
                connection.getresponse.return_value.status = 307
                self.assertFalse(control.request_shutdown(self.state))
                self.assertEqual(connect.call_count, 2)
            with patch.object(control.http.client, "HTTPConnection") as connect, patch.object(control.time, "sleep"):
                connect.return_value.request.side_effect = ConnectionRefusedError
                self.assertFalse(control.request_shutdown(self.state))
                self.assertEqual(connect.call_count, 3)

    def test_control_file_and_route_removed_on_exception_and_key_rotates(self):
        with self.assertRaisesRegex(ValueError, "test"), self.advertising():
            original = self.signed_headers()
            raise ValueError("test")
        self.assertFalse(self.owner.exists())
        self.assertFalse(any(getattr(r, "path", "") == control._ENDPOINT for r in self.app.router.routes))
        with self.advertising():
            self.assertEqual(self.client.post(control._ENDPOINT, headers=original).status_code, 403)
            self.assertFalse(self.server.should_exit)
