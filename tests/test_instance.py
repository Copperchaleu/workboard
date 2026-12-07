import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import start


_PROBE = """
import os, sys
from pathlib import Path
from start import lock_state, StateLockError
try:
    with lock_state(Path(sys.argv[1])):
        if sys.argv[2] == 'crash':
            os._exit(7)
except StateLockError as error:
    print(error, file=sys.stderr)
    sys.exit(2)
"""


class InstanceLockTests(unittest.TestCase):
    def probe(self, state_dir, mode="normal"):
        return subprocess.run([sys.executable, "-X", "utf8", "-c", _PROBE, str(state_dir), mode],
                              cwd=start.PROJECT, capture_output=True, encoding="utf-8", timeout=5)

    def test_another_process_needs_its_own_state_and_lock_is_reusable(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "个人台账"
            with start.lock_state(state_dir):
                second = self.probe(state_dir)
                self.assertEqual(second.returncode, 2, second.stderr)
                self.assertIn("另一个工作台", second.stderr)
                isolated = self.probe(Path(tmp) / "恢复的副本")
                self.assertEqual(isolated.returncode, 0, isolated.stderr)
            self.assertEqual(self.probe(state_dir, "crash").returncode, 7)
            self.assertEqual(self.probe(state_dir).returncode, 0)

    def test_launcher_rejects_busy_state_before_binding_any_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve()
            stderr = io.StringIO()
            argv = ["start.py", "--state-dir", str(state_dir), "--port", "8998", "--no-browser"]
            with (start.lock_state(state_dir), mock.patch.object(sys, "argv", argv),
                  mock.patch.object(start, "select_runtime", return_value=None),
                  mock.patch.object(start, "request_previous_stop", return_value=False) as request_stop,
                  mock.patch.object(start, "prepare_web") as prepare_web, mock.patch("socket.socket") as socket,
                  contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as result):
                start.main()
            self.assertEqual(result.exception.code, 1)
            self.assertIn(str(state_dir), stderr.getvalue())
            self.assertIn("--state-dir", stderr.getvalue())
            request_stop.assert_called_once_with(state_dir)
            prepare_web.assert_not_called()
            socket.assert_not_called()

    def test_acknowledged_shutdown_waits_for_release_before_taking_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as old_instance:
            state_dir = Path(tmp).resolve()
            old_instance.enter_context(start.lock_state(state_dir))
            with (contextlib.ExitStack() as new_instance,
                  mock.patch.object(start, "request_previous_stop", return_value=True) as request_stop,
                  mock.patch.object(start.time, "sleep", side_effect=lambda _: old_instance.close()) as wait,
                  contextlib.redirect_stdout(io.StringIO())):
                start.acquire_service_lock(new_instance, state_dir)
                self.assertEqual(self.probe(state_dir).returncode, 2)
            request_stop.assert_called_once_with(state_dir)
            wait.assert_called_once()
            self.assertEqual(self.probe(state_dir).returncode, 0)

    def test_concurrent_start_does_not_signal_the_running_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve()
            argv = ["start.py", "--state-dir", str(state_dir), "--no-browser"]
            with (start.lock_state(state_dir / ".workboard-restart"), mock.patch.object(sys, "argv", argv),
                  mock.patch.object(start, "select_runtime", return_value=None),
                  mock.patch.object(start, "request_previous_stop") as request_stop,
                  contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result):
                start.main()
            self.assertEqual(result.exception.code, 1)
            request_stop.assert_not_called()

    def test_unanswered_managed_request_is_not_forced_through_legacy_termination(self):
        with (mock.patch("workboard.instance_control.request_shutdown", return_value=False),
              mock.patch("workboard.instance_control.has_owner_record", return_value=True),
              mock.patch("workboard.legacy_instance.stop_legacy") as stop_legacy,
              self.assertRaises(start.StateLockError)):
            start.request_previous_stop(Path("workboard-test-state"))
        stop_legacy.assert_not_called()

    def test_ctrl_c_after_shutdown_releases_the_lock_and_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve()
            argv = ["start.py", "--state-dir", str(state_dir), "--no-browser"]
            server = mock.Mock()
            server.run.side_effect = KeyboardInterrupt()
            dependencies = {
                "workboard.app": types.SimpleNamespace(create_app=mock.Mock(return_value=FastAPI())),
                "uvicorn": types.SimpleNamespace(Config=mock.Mock(), Server=mock.Mock(return_value=server)),
            }
            with (mock.patch.object(sys, "argv", argv), mock.patch.object(start, "select_runtime", return_value=None),
                  mock.patch.object(start, "prepare_web") as prepare_web,
                  mock.patch.dict(sys.modules, dependencies), mock.patch("socket.socket"),
                  contextlib.redirect_stdout(io.StringIO())):
                self.assertEqual(start.main(), 0)
            prepare_web.assert_called_once_with(mock.ANY)
            server.run.assert_called_once()
            self.assertFalse((state_dir / ".workboard-restart" / "owner.json").exists())
            self.assertEqual(self.probe(state_dir).returncode, 0)

    def test_build_failure_does_not_start_the_service_or_touch_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve()
            database = state_dir / "workboard.sqlite3"
            database.write_bytes(b"existing state")
            argv = ["start.py", "--state-dir", str(state_dir), "--no-browser"]
            stderr = io.StringIO()
            with (mock.patch.object(sys, "argv", argv), mock.patch.object(start, "select_runtime", return_value=None),
                  mock.patch.object(start, "prepare_web", side_effect=RuntimeError("构建失败")),
                  mock.patch("socket.socket") as socket, contextlib.redirect_stderr(stderr),
                  self.assertRaises(SystemExit) as result):
                start.main()
            self.assertEqual(result.exception.code, 1)
            self.assertIn("构建失败", stderr.getvalue())
            self.assertEqual(database.read_bytes(), b"existing state")
            socket.assert_not_called()
            self.assertEqual(self.probe(state_dir).returncode, 0)

    def test_running_service_keeps_serving_its_own_build_after_dist_is_replaced(self):
        from workboard.app import create_app

        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as old_service:
            root = Path(tmp)
            dist = root / "web" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("first interface", encoding="utf-8")
            with (mock.patch.object(start, "PROJECT", root),
                  mock.patch("workboard.frontend.prepare_frontend")):
                assets = start.prepare_web(old_service)
                app = create_app(root / "old-state", schedule=False, assets=assets)
                with TestClient(app, base_url="http://127.0.0.1") as client:
                    (dist / "index.html").write_text("second interface", encoding="utf-8")
                    response = client.get("/")
                    self.assertEqual(response.text, "first interface")
                    self.assertEqual(response.headers["Cache-Control"], "no-cache")
                    self.assertEqual(client.get("/api/settings").json()["project_api_version"], 1)
                    with contextlib.ExitStack() as new_service:
                        updated = start.prepare_web(new_service)
                        state = root / "new-state"
                        with TestClient(create_app(state, schedule=False, assets=updated),
                                        base_url="http://127.0.0.1") as new_client:
                            self.assertEqual(new_client.get("/").text, "second interface")
                    self.assertFalse(updated.exists())
            self.assertTrue(assets.exists())
        self.assertFalse(assets.exists())
