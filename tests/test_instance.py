import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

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
                  mock.patch.object(start, "select_runtime"), mock.patch("socket.socket") as socket,
                  contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as result):
                start.main()
            self.assertEqual(result.exception.code, 1)
            self.assertIn(str(state_dir), stderr.getvalue())
            self.assertIn("--state-dir", stderr.getvalue())
            socket.assert_not_called()

    def test_ctrl_c_after_shutdown_releases_the_lock_and_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve()
            argv = ["start.py", "--state-dir", str(state_dir), "--no-browser"]
            server = mock.Mock()
            server.run.side_effect = KeyboardInterrupt()
            dependencies = {
                "workboard.app": types.SimpleNamespace(create_app=mock.Mock()),
                "uvicorn": types.SimpleNamespace(Config=mock.Mock(), Server=mock.Mock(return_value=server)),
            }
            with (mock.patch.object(sys, "argv", argv), mock.patch.object(start, "select_runtime"),
                  mock.patch.dict(sys.modules, dependencies), mock.patch("socket.socket"),
                  contextlib.redirect_stdout(io.StringIO())):
                self.assertEqual(start.main(), 0)
            server.run.assert_called_once()
            self.assertEqual(self.probe(state_dir).returncode, 0)
