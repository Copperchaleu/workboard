"""Cross-platform launcher for the local workbench."""

import argparse
import contextlib
import errno
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

from workboard.runtime import PythonUnavailable, create_python_environment, find_python


PROJECT = Path(__file__).resolve().parent


class StateLockError(Exception):
    pass


class StateLockBusy(StateLockError):
    pass


@contextlib.contextmanager
def lock_state(state_dir, *, busy_message=None):
    """Keep one scheduler and settings writer per data directory across processes."""
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(state_dir / ".workboard-instance.lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise StateLockError(f"无法打开工作台数据目录 {state_dir}，请检查路径和写入权限：{exc}") from exc
    # Never unlink the file. Unlinking it can let another process lock a new inode.
    # Closing the descriptor releases this OS lock, including after a process crash.
    try:
        try:
            if os.name == "nt":
                import msvcrt
                # Windows permits a lock beyond EOF. All processes lock byte zero.
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise StateLockBusy(
                    busy_message or (f"另一个工作台正在使用数据目录 {state_dir}。请返回已启动的工作台，"
                                     "或用 --state-dir 指定不同的数据目录。")
                ) from exc
            raise StateLockError(f"无法锁定数据目录 {state_dir}：{exc}") from exc
        yield
    finally:
        os.close(fd)


def _restart(command, env=None):
    if os.name != "nt":
        os.execve(command[0], command, os.environ if env is None else env)
    with contextlib.suppress(KeyboardInterrupt):
        return subprocess.run(command, env=env).returncode
    return 0


def select_runtime(testing=False):
    """Reuse a compatible interpreter, or start again in a project-local environment."""
    python = find_python(PROJECT, testing)
    if python is None:
        try:
            with lock_state(PROJECT / ".workboard-runtime" / "python-lock"):
                python = find_python(PROJECT, testing) or create_python_environment(PROJECT, testing)
        except PythonUnavailable:
            if os.environ.get("WORKBOARD_MANAGED_PYTHON") == "1":
                raise
            if os.name == "nt":
                command = ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(PROJECT / "scripts" / "start-windows.ps1")]
            else:
                command = ["/bin/sh", str(PROJECT / "启动工作台.sh")]
            env = {**os.environ, "WORKBOARD_MANAGED_PYTHON": "1"}
            return _restart([*command, *sys.argv[1:]], env)
        except StateLockError as exc:
            raise RuntimeError(f"无法准备工作台 Python 环境：{exc}") from exc
    if python != Path(sys.executable).absolute():
        return _restart([str(python), str(PROJECT / "start.py"), *sys.argv[1:]])
    return None


def prepare_web(resources):
    from workboard.frontend import prepare_frontend

    runtime = PROJECT / ".workboard-runtime"
    with lock_state(runtime / "frontend-lock"):
        prepare_frontend(PROJECT)
        snapshot = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="interface-", dir=runtime))) / "dist"
        # Serve the build that ships with this process even if another build replaces web/dist.
        return shutil.copytree(PROJECT / "web" / "dist", snapshot)


def default_state():
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "LegalWorkboard"


def request_previous_stop(state_dir):
    from workboard.instance_control import has_owner_record, request_shutdown

    if request_shutdown(state_dir):
        return True
    if has_owner_record(state_dir):
        raise StateLockError("已运行的工作台没有确认退出。请在原启动窗口退出后重试。")

    from workboard.legacy_instance import stop_legacy
    return stop_legacy(PROJECT, state_dir, default_state().resolve())


def acquire_service_lock(resources, state_dir):
    try:
        resources.enter_context(lock_state(state_dir))
        return
    except StateLockBusy:
        stopping = request_previous_stop(state_dir)
    if stopping:
        print("正在等待旧工作台退出并释放数据锁…", flush=True)
    deadline = time.monotonic() + (45 if stopping else 0)
    while True:
        try:
            resources.enter_context(lock_state(state_dir))
            return
        except StateLockBusy as exc:
            if time.monotonic() >= deadline:
                if stopping:
                    raise StateLockError("旧工作台仍在退出，请等它完成后重试启动。") from exc
                raise
        time.sleep(0.2)


def prepare_service(resources, state_dir, port):
    try:
        assets = prepare_web(resources)
    except (RuntimeError, OSError, StateLockError) as exc:
        raise RuntimeError(f"无法准备前端环境：{exc}") from exc

    # Bind before opening a browser or starting scheduled jobs.
    sock = resources.enter_context(socket.socket())
    try:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen()
    except OSError as exc:
        raise RuntimeError(f"无法监听本机端口 {port}：{exc}") from exc

    import uvicorn
    from workboard.app import create_app
    from workboard.instance_control import advertise_instance

    app = create_app(state_dir, assets=assets)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, proxy_headers=False)
    server = uvicorn.Server(config)
    resources.enter_context(advertise_instance(state_dir, port, app, server))
    return server, sock


def main():
    parser = argparse.ArgumentParser(description="企业法务个人工作台")
    parser.add_argument("--port", type=int, default=8765, help="本机 HTTP 端口，默认 8765")
    parser.add_argument("--state-dir", type=Path, default=default_state(), help="SQLite 和工作台设置位置")
    parser.add_argument("--no-browser", action="store_true", help="启动服务后不自动打开浏览器")
    parser.add_argument("--test", action="store_true", help="运行自动化测试")
    args = parser.parse_args()
    if not args.test and not 1 <= args.port <= 65535:
        parser.error("端口须在 1 至 65535 之间")
    try:
        restarted = select_runtime(args.test)
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    if restarted is not None:
        return restarted
    if args.test:
        import unittest
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.discover(str(PROJECT / "tests"))
        )
        return int(not result.wasSuccessful())
    state_dir = args.state_dir.expanduser().resolve()
    from workboard.instance_control import control_directory

    # Uvicorn re-raises Ctrl+C after its normal lifespan shutdown.
    with contextlib.suppress(KeyboardInterrupt), contextlib.ExitStack() as resources:
        try:
            # Serialize replacement separately from the lock the server holds for its lifetime.
            with lock_state(control_directory(state_dir), busy_message="另一个启动脚本正在启动此工作台，请稍候再试。"):
                acquire_service_lock(resources, state_dir)
                server, sock = prepare_service(resources, state_dir, args.port)
        except (StateLockError, RuntimeError) as exc:
            parser.exit(1, f"{exc}\n")
        except OSError as exc:
            parser.exit(1, f"无法准备工作台实例：{exc}\n")

        url = f"http://127.0.0.1:{args.port}"
        print(f"法务工作台  {url}\n数据目录  {state_dir}", flush=True)
        if not args.no_browser:
            timer = threading.Timer(0.8, webbrowser.open, (url,))
            timer.daemon = True
            timer.start()
        server.run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
