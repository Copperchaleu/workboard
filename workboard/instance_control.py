"""Authenticated restart handoff between launchers for one local state directory."""

import contextlib
import hashlib
import hmac
import http.client
import json
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path


_HOST = "127.0.0.1"
_ENDPOINT = "/.workboard-restart/shutdown"
_OWNER = Path(".workboard-restart") / "owner.json"


def _state_id(state_dir):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(state_dir.resolve())))).hexdigest()


def _proof(key, action, state, port, nonce):
    message = f"workboard-restart-v1/{action}/{state}/{port}/{nonce}".encode("ascii")
    return hmac.digest(key, message, "sha256").hex()


def _is_link(path):
    entry = path.lstat()
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, "st_file_attributes", 0)
                                               & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def control_directory(state_dir: Path) -> Path:
    """Prepare the private directory before creating any ownership or launcher lock file."""
    directory = state_dir / _OWNER.parent
    try:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
        if _is_link(directory) or not directory.is_dir():
            raise OSError("此位置必须是普通目录，不能使用目录链接。")
        if os.name == "nt":
            _windows_directory_acl(directory)
        else:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if os.fstat(fd).st_uid != os.geteuid():
                    raise OSError("控制目录必须由当前用户拥有。")
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)
        return directory
    except OSError as exc:
        raise OSError(f"无法保护工作台实例控制目录 {directory}。请检查该目录的所有者和访问权限。{exc}") from exc


def _windows_directory_acl(directory):
    # Windows chmod only toggles the read-only attribute. Set an owner/system-only
    # protected DACL inherited by the temporary file before its atomic publication.
    import ctypes
    from ctypes import wintypes

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    descriptor = ctypes.c_void_p()
    convert = security.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                        ctypes.POINTER(wintypes.ULONG)]
    convert.restype = wintypes.BOOL
    set_security = security.SetFileSecurityW
    set_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    set_security.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not convert("D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not set_security(str(directory), 0x80000004, descriptor):  # Protected DACL
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def _publish(path, value):
    fd, name = tempfile.mkstemp(prefix=".owner-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if os.name != "nt":
                os.fchmod(handle.fileno(), 0o600)
            json.dump(value, handle)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextlib.contextmanager
def advertise_instance(state_dir: Path, port: int, app, server):
    """Publish only while the caller holds the state lock and is serving this app."""
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    owner = control_directory(state_dir) / _OWNER.name
    state = _state_id(state_dir)
    key = secrets.token_bytes(32)

    async def shutdown(request):
        headers = request.headers
        nonce = headers.get("x-workboard-nonce", "")
        # A normal browser request and a browser settings token cannot authorize handoff.
        valid = (request.client is not None and request.client.host == _HOST
                 and headers.get("host") == f"{_HOST}:{port}" and "origin" not in headers
                 and "sec-fetch-site" not in headers and headers.get("x-workboard-state") == state
                 and len(nonce) == 32 and all(c in "0123456789abcdef" for c in nonce))
        if valid:
            expected = _proof(key, "request", state, port, nonce)
            valid = hmac.compare_digest(expected.encode(), headers.get("x-workboard-proof", "").encode())
        if not valid:
            return JSONResponse({"detail": "实例控制请求无效。"}, status_code=403)
        server.should_exit = True
        return JSONResponse({"status": "shutting-down", "ack": _proof(key, "ack", state, port, nonce)},
                            headers={"Cache-Control": "no-store"})

    route = Route(_ENDPOINT, shutdown, methods=["POST"], include_in_schema=False)
    # StaticFiles is mounted at "/" and would otherwise handle this internal path.
    app.router.routes.insert(0, route)
    try:
        _publish(owner, {"version": 1, "state_id": state, "port": port, "key": key.hex()})
        try:
            yield
        finally:
            owner.unlink(missing_ok=True)
    finally:
        app.router.routes.remove(route)


def request_shutdown(state_dir: Path) -> bool:
    """Return True only on a signed acknowledgement for this directory and request."""
    path = state_dir / _OWNER
    try:
        if _is_link(path.parent) or _is_link(path) or not path.is_file():
            return False
        with path.open("rb") as handle:
            payload = handle.read(2049)
        if len(payload) > 2048:
            return False
        data = json.loads(payload)
        state = _state_id(state_dir)
        if not isinstance(data, dict) or data.get("version") != 1 or data.get("state_id") != state:
            return False
        port = data.get("port")
        if type(port) is not int or not 1 <= port <= 65535:
            return False
        key = bytes.fromhex(data["key"])
        if len(key) != 32:
            return False
    except (OSError, ValueError, KeyError, TypeError):
        return False

    nonce = secrets.token_hex(16)
    headers = {"Host": f"{_HOST}:{port}", "X-Workboard-Nonce": nonce, "X-Workboard-State": state,
               "X-Workboard-Proof": _proof(key, "request", state, port, nonce)}
    expected = _proof(key, "ack", state, port, nonce)
    for attempt in range(3):
        # A literal loopback address, direct connection and fixed path bypass both
        # environment proxies and redirects from unrelated services reusing the port.
        connection = http.client.HTTPConnection(_HOST, port, timeout=0.45)
        try:
            connection.request("POST", _ENDPOINT, body=b"", headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                return False
            reply = json.loads(response.read(1025))
            if not isinstance(reply, dict) or reply.get("status") != "shutting-down":
                return False
            ack = reply.get("ack")
            return isinstance(ack, str) and hmac.compare_digest(expected.encode(), ack.encode())
        except (OSError, http.client.HTTPException):
            if attempt < 2:
                time.sleep(0.1)
        except (ValueError, TypeError):
            return False
        finally:
            connection.close()
    return False


def has_owner_record(state_dir: Path) -> bool:
    return (state_dir / _OWNER).exists()
