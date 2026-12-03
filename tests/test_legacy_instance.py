import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workboard.legacy_instance import _linux_owner, _matches, stop_legacy


_PROBE = """
import os, signal, sys, time
from pathlib import Path
lock = (Path(os.environ['TEST_LOCK_DIRECTORY']) / '.workboard-instance.lock').open('a+b')
if os.environ.get('TEST_OPEN_ONLY') != '1':
    if os.name == 'nt':
        import msvcrt
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)
print('READY', flush=True)
sys.stdin.readline()
"""


class LegacyInstanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "项目 甲"
        self.project.mkdir()
        self.state = self.root / "状态 甲"
        self.state.mkdir()
        self.default = self.root / "默认"

    def launch(self, project=None, args=None, open_only=False):
        project = project or self.project
        script = project / "start.py"
        script.write_text(_PROBE, encoding="utf-8")
        process = subprocess.Popen([sys.executable, str(script),
                                    *(args if args is not None else ["--state-dir", str(self.state)])],
                                   cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   env={**os.environ, "TEST_LOCK_DIRECTORY": str(self.state),
                                        "TEST_OPEN_ONLY": str(int(open_only))})
        def finish():
            process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()
        self.addCleanup(finish)
        self.assertEqual(process.stdout.readline().strip(), b"READY")
        return process

    def test_verified_owner_receives_signal(self):
        proc = self.launch()
        if sys.platform == "darwin":
            # Restricted sandboxes prohibit obtaining even a child process's identity.
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            self_task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
            port = ctypes.c_uint()
            if lib.task_name_for_pid(self_task, proc.pid, ctypes.byref(port)):
                self.assertFalse(stop_legacy(self.project, self.state, self.default))
                self.skipTest("sandbox denies macOS process identity tokens")
            lib.mach_port_deallocate(self_task, port.value)
        self.assertTrue(stop_legacy(self.project, self.state, self.default))
        proc.wait(timeout=3)

    def test_an_open_file_without_a_lease_is_insufficient(self):
        proc = self.launch(open_only=True)
        self.assertFalse(stop_legacy(self.project, self.state, self.default))
        self.assertIsNone(proc.poll())

    @unittest.skipUnless(sys.platform == "darwin" or os.name == "nt", "Linux identifies the locking PID directly")
    def test_ambiguous_openers_are_left_running(self):
        owner = self.launch()
        reader = self.launch(open_only=True)
        self.assertFalse(stop_legacy(self.project, self.state, self.default))
        self.assertIsNone(owner.poll())
        self.assertIsNone(reader.poll())

    @unittest.skipIf(os.name == "nt", "requires POSIX device numbers")
    def test_linux_lock_table_uses_the_actual_exclusive_file_lock(self):
        lock = self.state / ".workboard-instance.lock"
        lock.touch()
        info = lock.stat()
        device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}"
        inode = f"{device}:{info.st_ino}"
        lines = [f"2: -> FLOCK ADVISORY WRITE 88 {inode} 0 EOF",
                 f"3: POSIX ADVISORY WRITE 89 {inode} 0 EOF",
                 f"4: FLOCK ADVISORY READ 90 {inode} 0 EOF",
                 f"5: FLOCK ADVISORY WRITE 91 {device}:{info.st_ino + 1} 0 EOF"]
        with patch.object(Path, "read_text", return_value="\n".join(lines)):
            self.assertIsNone(_linux_owner(lock))
        lines.append(f"1: FLOCK ADVISORY WRITE 92 {inode} 0 EOF")
        with patch.object(Path, "read_text", return_value="\n".join(lines)):
            self.assertEqual(_linux_owner(lock), 92)

    def test_other_checkout_cannot_be_stopped_even_with_exact_state_lock(self):
        other = self.root / "不同程序"
        other.mkdir()
        proc = self.launch(project=other)
        self.assertFalse(stop_legacy(self.project, self.state, self.default))
        self.assertIsNone(proc.poll())

    def test_owner_command_must_name_the_same_state(self):
        proc = self.launch(args=["--state-dir", str(self.default)])
        self.assertFalse(stop_legacy(self.project, self.state, self.default))
        self.assertIsNone(proc.poll())

    def test_exact_arguments_and_paths(self):
        python = Path(sys.executable)
        base = [str(python), "start.py", "--no-browser", "--port=8765"]
        def match(args, cwd=self.project, state=self.state):
            return _matches(args, python, cwd, self.project, state, self.default)
        self.assertTrue(match(base, state=self.default))
        self.assertTrue(match([*base, "--state-dir=../状态 甲"]))
        self.assertTrue(match([str(python), str(self.project / "start.py"), "--state-dir", str(self.state)], None))
        self.assertFalse(match(base))
        self.assertFalse(match(base, None, self.default))
        self.assertFalse(match([*base, "--state-dir", str(self.state), "--test"]))
        self.assertFalse(match([str(python), "-c", str(self.project / "start.py")], state=self.default))
        self.assertFalse(match([str(python), str(self.project / "start.py --port=8765")], state=self.default))
