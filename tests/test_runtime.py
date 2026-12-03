import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import start
from workboard import runtime


class RuntimeTests(unittest.TestCase):
    def test_compatible_python_is_reused_without_installing(self):
        with (mock.patch.object(start, "find_python", return_value=Path(sys.executable).absolute()),
              mock.patch.object(start, "create_python_environment") as create,
              mock.patch.object(start, "_restart") as restart):
            self.assertIsNone(start.select_runtime())
        create.assert_not_called()
        restart.assert_not_called()

    def test_missing_packages_are_installed_in_a_project_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            base = Path(sys.executable)
            with (mock.patch.object(runtime, "python_candidates", return_value=[base]),
                  mock.patch.object(runtime, "_probe", side_effect=[True, False, True]),
                  mock.patch.object(runtime.subprocess, "run") as run):
                python = runtime.create_python_environment(project, testing=True)
            venv = python.parent.parent
            self.assertEqual(venv.parent, project / ".workboard-runtime")
            self.assertEqual(run.call_args_list, [
                mock.call([str(base), "-m", "venv", str(venv)], cwd=project, check=True),
                mock.call([str(python), "-m", "pip", "--disable-pip-version-check", "install", "--no-input",
                           "-r", str(project / "requirements-dev.txt")], cwd=project, check=True),
            ])

    def test_virtual_environment_retry_seeds_pip_again(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            base = Path(sys.executable)
            with (mock.patch.object(runtime, "python_candidates", return_value=[base]),
                  mock.patch.object(runtime, "_probe", side_effect=[True, False, True, False, True]),
                  mock.patch.object(runtime.subprocess, "run", side_effect=[
                      subprocess.CalledProcessError(1, "venv"), None, None,
                  ]) as run):
                with self.assertRaises(runtime.PythonUnavailable):
                    runtime.create_python_environment(project)
                python = runtime.create_python_environment(project)
            self.assertEqual(run.call_args_list[0], run.call_args_list[1])
            self.assertEqual(run.call_args_list[2].args[0][0], str(python))

    def test_missing_foundation_restarts_once_with_managed_python_and_original_arguments(self):
        argv = ["start.py", "--port", "8888", "--state-dir", "个人台账 数据", "--no-browser"]
        with (tempfile.TemporaryDirectory() as directory, mock.patch.object(start, "PROJECT", Path(directory)),
              mock.patch.object(sys, "argv", argv), mock.patch.dict(os.environ, {"WORKBOARD_MANAGED_PYTHON": "0"}),
              mock.patch.object(start, "find_python", return_value=None),
              mock.patch.object(start, "create_python_environment", side_effect=runtime.PythonUnavailable("缺少环境")),
              mock.patch.object(start, "_restart", return_value=23) as restart):
            self.assertEqual(start.select_runtime(), 23)
            command, env = restart.call_args.args
            self.assertEqual(command[-len(argv[1:]):], argv[1:])
            self.assertEqual(env["WORKBOARD_MANAGED_PYTHON"], "1")
            with mock.patch.dict(os.environ, {"WORKBOARD_MANAGED_PYTHON": "1"}):
                with self.assertRaises(runtime.PythonUnavailable):
                    start.select_runtime()
            restart.assert_called_once()
