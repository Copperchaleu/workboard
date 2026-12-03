"""Identify a pre-handshake workbench by its OS lock and actual startup arguments."""

import ctypes
import errno
import json
import os
from pathlib import Path
import re
import signal
import stat
import struct
import subprocess
import sys


def _matches(argv, executable, cwd, project, state_dir, default_state):
    if len(argv) < 2 or not re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*t?)?(?:\.exe)?",
                                        Path(executable).name, re.I):
        return False

    def absolute(value):
        path = Path(value).expanduser()
        if not path.is_absolute() and cwd is None:
            return None
        return (path if path.is_absolute() else cwd / path).resolve()

    if argv[1].startswith("-") or absolute(argv[1]) != project / "start.py":
        return False
    state = default_state
    args = iter(argv[2:])
    seen = set()
    for arg in args:
        key, equals, value = arg.partition("=")
        if key in seen:
            return False
        seen.add(key)
        if key == "--no-browser" and not equals:
            continue
        if key not in ("--port", "--state-dir"):
            return False
        if not equals:
            value = next(args, "")
        if not value:
            return False
        if key == "--state-dir":
            state = absolute(value)
        elif not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
            return False
    return state == state_dir


def _linux_owner(lock):
    info = lock.stat()
    matches = []
    for line in Path("/proc/locks").read_text().splitlines():
        fields = line.split()
        if len(fields) != 8 or fields[1:4] != ["FLOCK", "ADVISORY", "WRITE"] or fields[6:] != ["0", "EOF"]:
            continue
        major, minor, inode = fields[5].split(":")
        if (int(major, 16), int(minor, 16), int(inode)) == (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino):
            matches.append(int(fields[4]))
    return matches[0] if len(matches) == 1 else None


def _linux_stop(lock, project, state, default):
    pid = _linux_owner(lock)
    if not pid or pid <= 1 or pid == os.getpid():
        return False
    handle = os.pidfd_open(pid)
    try:
        proc = Path("/proc") / str(pid)
        uids = re.search(r"^Uid:\s+(.+)$", (proc / "status").read_text(), re.M)
        if not uids or set(uids.group(1).split()) != {str(os.getuid())}:
            return False
        argv = [os.fsdecode(word) for word in (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")]
        if not _matches(argv, (proc / "exe").readlink(), (proc / "cwd").readlink(), project, state, default):
            return False
        if _linux_owner(lock) != pid:
            return False
        signal.pidfd_send_signal(handle, signal.SIGTERM)
        return True
    finally:
        os.close(handle)


def _conflicting_lock(lock):
    # Probe without creating or removing a lock file. Close the descriptor before
    # enumerating openers, so the probing process isn't reported as a candidate.
    with lock.open("r+b", buffering=0) as file:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as error:
            return error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
    return False


def _lsof(*args):
    output = subprocess.check_output(["/usr/sbin/lsof", "-w", "-nP", "-F0pufaiDn", *args],
                                     stderr=subprocess.DEVNULL, timeout=4)
    return [part.lstrip(b"\n") for part in output.split(b"\0") if part.strip(b"\n")]


def _mac_owner(lock):
    fields = _lsof("--", str(lock))
    pids = [int(field[1:]) for field in fields if field.startswith(b"p")]
    uids = [int(field[1:]) for field in fields if field.startswith(b"u")]
    # The legacy launcher holds a single read/write descriptor on this inode.
    # lsof on Darwin can omit the lock type, so also probe for its exclusive lock.
    info = lock.stat()
    access = [field for field in fields if field[:1] == b"a"]
    devices = [int(field[1:], 16) for field in fields if field[:1] == b"D"]
    inodes = [int(field[1:]) for field in fields if field[:1] == b"i"]
    if (len(pids) == 1 and uids == [os.getuid()] and access == [b"au"]
            and devices == [info.st_dev] and inodes == [info.st_ino] and _conflicting_lock(lock)):
        return pids[0]
    return None


def _mac_argv(lib, pid):
    # Darwin KERN_PROCARGS2 begins with argc, executable, padding, then the
    # NUL-delimited argv. Consume only argc arguments, never environment strings.
    mib = (ctypes.c_int * 3)(1, 49, pid)
    buf = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
    size = ctypes.c_size_t(len(buf))
    if lib.sysctl(mib, 3, buf, ctypes.byref(size), None, 0):
        return []
    raw = buf.raw[:size.value]
    argc = struct.unpack_from("=i", raw)[0]
    if not 2 <= argc <= 12:
        return []
    pos = raw.index(b"\0", 4)
    while pos < len(raw) and raw[pos] == 0:
        pos += 1
    argv = []
    for _ in range(argc):
        end = raw.index(b"\0", pos)
        argv.append(os.fsdecode(raw[pos:end]))
        pos = end + 1
    return argv


def _mac_stop(lock, project, state, default):
    pid = _mac_owner(lock)
    if not pid or pid <= 1 or pid == os.getpid():
        return False
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
    own_task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
    port = ctypes.c_uint()
    if lib.task_name_for_pid(own_task, pid, ctypes.byref(port)):
        return False
    try:
        # A kernel-issued TASK_AUDIT_TOKEN pins this process generation (including
        # across PID reuse or exec); never fall back to signaling a bare PID.
        token = (ctypes.c_uint * 8)()
        count = ctypes.c_uint(len(token))
        if lib.task_info(port.value, 15, token, ctypes.byref(count)) or count.value != len(token):
            return False
        if token[5] != pid or token[1] != os.getuid() or token[3] != os.getuid():
            return False
        exe = ctypes.create_string_buffer(4096)
        if libproc.proc_pidpath(pid, exe, len(exe)) <= 0:
            return False
        cwd = [Path(os.fsdecode(f[1:])) for f in _lsof("-a", "-p", str(pid), "-d", "cwd") if f[:1] == b"n"]
        if len(cwd) != 1 or not _matches(_mac_argv(lib, pid), os.fsdecode(exe.value), cwd[0], project, state, default):
            return False
        return _mac_owner(lock) == pid and libproc.proc_signal_with_audittoken(token, signal.SIGTERM) == 0
    finally:
        lib.mach_port_deallocate(own_task, port.value)


def _windows_owner(lock):
    from ctypes import wintypes as w

    class Unique(ctypes.Structure):
        _fields_ = [("pid", w.DWORD), ("start", w.FILETIME)]

    class Process(ctypes.Structure):
        _fields_ = [("process", Unique), ("app", w.WCHAR * 256), ("service", w.WCHAR * 64),
                    ("type", w.DWORD), ("status", w.DWORD), ("session", w.DWORD), ("restartable", w.BOOL)]

    rm = ctypes.WinDLL("rstrtmgr")
    session = w.DWORD()
    if rm.RmStartSession(ctypes.byref(session), 0, ctypes.create_unicode_buffer(33)):
        return None
    try:
        paths = (w.LPCWSTR * 1)(str(lock))
        if rm.RmRegisterResources(session, 1, paths, 0, None, 0, None):
            return None
        info = Process()
        needed, count, reasons = w.UINT(), w.UINT(1), w.DWORD()
        if rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), ctypes.byref(info), ctypes.byref(reasons)):
            return None  # Includes ERROR_MORE_DATA when multiple processes use this file.
        if count.value == 1 and _conflicting_lock(lock):
            return info.process.pid, bytes(info.process.start)
        return None
    finally:
        rm.RmEndSession(session)


def _windows_command(pid):
    from ctypes import wintypes as w
    # Only query the candidate. The process handle remains open while CIM runs.
    script = (
        "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId={pid}';"
        "$s=Invoke-CimMethod -InputObject $p -MethodName GetOwnerSid;"
        "if($s.ReturnValue -ne 0 -or $s.Sid -ne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value){exit 1};"
        "@{command=$p.CommandLine;exe=$p.ExecutablePath}|ConvertTo-Json -Compress"
    )
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    output = subprocess.check_output([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                                     stderr=subprocess.DEVNULL, timeout=8)
    data = json.loads(output.decode("utf-8-sig"))
    if not data.get("exe") or not data.get("command"):
        return [], ""
    parser = ctypes.windll.shell32.CommandLineToArgvW
    parser.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parser.restype = ctypes.POINTER(w.LPWSTR)
    n = ctypes.c_int()
    argv = parser(data["command"], ctypes.byref(n))
    if not argv:
        return [], ""
    try:
        return list(argv[:n.value]), data["exe"]
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


def _windows_stop(lock, project, state, default):
    from ctypes import wintypes as w
    owner = _windows_owner(lock)
    if not owner or owner[0] <= 1 or owner[0] == os.getpid():
        return False
    pid, birth = owner
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = w.HANDLE
    handle = w.HANDLE(kernel.OpenProcess(0x1000 | 0x0001, False, pid))  # QUERY_LIMITED_INFORMATION | TERMINATE
    if not handle:
        return False
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)) or bytes(times[0]) != birth:
            return False
        argv, exe = _windows_command(pid)
        # CIM doesn't expose a trustworthy cwd: accept only absolute script/state arguments.
        if not _matches(argv, exe, None, project, state, default) or _windows_owner(lock) != owner:
            return False
        return bool(kernel.TerminateProcess(handle, 0))
    finally:
        kernel.CloseHandle(handle)


def stop_legacy(project: Path, state_dir: Path, default_state: Path) -> bool:
    """Request exit only for a verified sole owner of the old workbench instance lock."""
    try:
        project, state, default = project.resolve(strict=True), state_dir.resolve(strict=True), default_state.resolve()
        lock = state / ".workboard-instance.lock"
        info = lock.lstat()
        if not stat.S_ISREG(info.st_mode) or lock.is_symlink() or info.st_nlink != 1:
            return False
        if os.name == "nt":
            return _windows_stop(lock, project, state, default)
        if info.st_uid != os.getuid():
            return False
        if sys.platform == "darwin":
            return _mac_stop(lock, project, state, default)
        if sys.platform.startswith("linux"):
            return _linux_stop(lock, project, state, default)
    except (OSError, ValueError, RuntimeError, AttributeError, KeyError, subprocess.SubprocessError, struct.error):
        pass  # Missing platform APIs, restricted process visibility, or an already-exited owner.
    return False
