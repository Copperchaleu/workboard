"""Find or create a Python environment for the launcher without system installs."""

import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path


_DEPENDENCY_PROBE = """
import sys
if sys.version_info < (3, 10):
    sys.exit(1)
from importlib.metadata import version
from pathlib import Path
try:
    from packaging.requirements import Requirement
except ImportError:
    from pip._vendor.packaging.requirements import Requirement

def check(path):
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('-r '):
            check(path.parent / line[3:].strip())
        elif line:
            requirement = Requirement(line)
            if requirement.marker is not None and not requirement.marker.evaluate():
                continue
            if version(requirement.name) not in requirement.specifier:
                sys.exit(1)

check(Path(sys.argv[1]))
import sqlite3, fastapi, pydantic, uvicorn
if sys.argv[2] == 'test':
    import httpx
"""
_BASE_PROBE = "import sys, sqlite3, venv, ensurepip; sys.exit(sys.version_info < (3, 10))"
_VENV_PROBE = "import sys, pip; sys.exit(sys.version_info < (3, 10) or sys.prefix == sys.base_prefix)"


class PythonUnavailable(RuntimeError):
    """There is no Python that can create a local virtual environment."""


def _python(venv):
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python3"


def _environment_prefix():
    return f"venv-{sys.platform}-{platform.machine().lower()}-"


def python_candidates(project):
    runtime = project / ".workboard-runtime"
    candidates = [Path(sys.executable), _python(project / ".venv")]
    candidates.extend(_python(path) for path in sorted(runtime.glob(_environment_prefix() + "*")))
    names = ["python.exe", "python3.exe"] if os.name == "nt" else ["python3", "python"]
    candidates.extend(Path(parent) / name for parent in os.get_exec_path() for name in names)
    seen = set()
    for path in candidates:
        path = path.absolute()
        key = os.path.normcase(str(path))
        if key not in seen and path.parent.name.casefold() != "windowsapps" and path.is_file():
            seen.add(key)
            yield path


def _probe(python, code, *arguments):
    try:
        result = subprocess.run([str(python), "-c", code, *arguments], timeout=12,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def find_python(project, testing=False):
    requirements = project / ("requirements-dev.txt" if testing else "requirements.txt")
    mode = "test" if testing else "serve"
    return next((path for path in python_candidates(project)
                 if _probe(path, _DEPENDENCY_PROBE, str(requirements), mode)), None)


def create_python_environment(project, testing=False):
    base = next((path for path in python_candidates(project) if _probe(path, _BASE_PROBE)), None)
    if base is None:
        raise PythonUnavailable("需要可创建虚拟环境的 Python 3.10 或更高版本。")
    runtime = project / ".workboard-runtime"
    base_key = hashlib.sha256(os.fsencode(base)).hexdigest()[:10]
    venv = runtime / (_environment_prefix() + base_key)
    python = _python(venv)
    requirements = project / ("requirements-dev.txt" if testing else "requirements.txt")
    repair = _probe(python, _VENV_PROBE)
    if not repair:
        print("正在创建工作台专用 Python 环境…", flush=True)
        try:
            subprocess.run([str(base), "-m", "venv", str(venv)], cwd=project, check=True)
        except subprocess.CalledProcessError as exc:
            raise PythonUnavailable("当前 Python 无法创建虚拟环境。") from exc
    print("正在安装工作台 Python 依赖…", flush=True)
    try:
        options = ["--force-reinstall"] if repair else []
        subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", "install", "--no-input",
                        *options, "-r", str(requirements)], cwd=project, check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Python 依赖安装失败。请检查网络或软件源后重新启动。") from exc
    if not _probe(python, _DEPENDENCY_PROBE, str(requirements), "test" if testing else "serve"):
        raise RuntimeError("Python 依赖安装后仍无法加载。请查看启动日志并检查 Python 环境。")
    return python
