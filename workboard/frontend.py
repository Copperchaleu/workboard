"""Prepare the browser UI for this checkout. The launcher holds the project build lock."""

import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path


NODE_RELEASE = "24.23.0"
# SHA-256 from the signed release list at https://nodejs.org/en/blog/release/v24.23.0
ARCHIVES = {
    "darwin-arm64.tar.gz": "fceeebf57c1f4f18aa6aa92114e60e3a55fa8a31210fffac52a2886b24a957c6",
    "darwin-x64.tar.gz": "fea7684ed898b204119a840a8283e7062eb61c5a185c1965996d2ebfc36ef666",
    "linux-arm64.tar.gz": "bf65da170e4379961830989f2ae8e56cc537797ff836568da955ea66a267a7fd",
    "linux-x64.tar.gz": "87245483164e626bcc267117435d5642609c53df37a26cc51d9545cc9956b49a",
    "linux-x64-musl.tar.gz": "28d0aaedbfc74d2ffb543d98d6fe1f012d1ffbe3fa42f96761a566c70f566f80",
    "win-arm64.zip": "aae1d7736df4a9ba8d29aa4e15690b067f3444d19c1988ffddc9edfa7e9fc348",
    "win-x64.zip": "7f8cb5585b380e593928948c25f94dedea987f5f5a8d51fbbf3b2a1511cc8772",
}


@dataclass
class Toolchain:
    node: Path
    npm: list[str]
    identity: list[str]

    def env(self):
        return {**os.environ, "PATH": str(self.node.parent) + os.pathsep + os.environ.get("PATH", "")}


def _probe(node, npm):
    if not node.is_file() or not npm:
        return None
    tools = Toolchain(node, npm, [])
    expression = "JSON.stringify([process.versions.node,process.platform,process.arch])"
    try:
        def output(command):
            return subprocess.check_output(command, env=tools.env(), stderr=subprocess.DEVNULL,
                                           timeout=12, text=True, encoding="utf-8").strip()

        version, system, arch = json.loads(output([str(node), "-p", expression]))
        if not re.fullmatch(r"\d+\.\d+\.\d+", version) or tuple(map(int, version.split("."))) < (22, 12, 0):
            return None
        npm_version = output([*npm, "--version"])
        if not re.fullmatch(r"\d+\.\d+\.\d+", npm_version):
            return None
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    tools.identity = [version, npm_version, system, arch, platform.libc_ver()[1] if system == "linux" else ""]
    return tools


def _system_pair(node, path):
    # Windows npm.cmd wraps this JS file. Launching it with node also supports checkout
    # paths containing cmd metacharacters without passing user paths through a shell.
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm", path=path)
    npm_dirs = [node.parent, node.resolve().parent]
    if npm:
        npm_dirs.append(Path(npm).parent)
    for directory in dict.fromkeys(npm_dirs):
        modules = directory / "node_modules" if os.name == "nt" else directory.parent / "lib/node_modules"
        cli = modules / "npm/bin/npm-cli.js"
        if cli.is_file():
            tools = _probe(node, [str(node), str(cli)])
            if tools:
                return tools
    return _probe(node, [npm]) if npm and os.name != "nt" else None


def _system_tools():
    path = os.environ.get("PATH", os.defpath)
    if sys.platform == "darwin":
        path += os.pathsep + "/opt/homebrew/bin" + os.pathsep + "/usr/local/bin"
    visited = set()
    for directory in path.split(os.pathsep):
        if not directory:
            continue
        executable = shutil.which("node", path=directory)
        if executable and Path(executable).resolve() not in visited:
            node = Path(executable).absolute()
            visited.add(node.resolve())
            tools = _system_pair(node, str(node.parent) + os.pathsep + path)
            if tools:
                return tools
    return None


def _archive_suffix():
    os_tag = {"win32": "win", "darwin": "darwin", "linux": "linux"}.get(sys.platform)
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    libc = platform.libc_ver()[0].lower()
    musl = os_tag == "linux" and (libc == "musl" or (not libc and any(Path("/lib").glob("ld-musl-*.so.1"))))
    suffix = f"{os_tag}-{arch}" + ("-musl" if musl else "") + (".zip" if os_tag == "win" else ".tar.gz")
    if suffix not in ARCHIVES:
        raise RuntimeError(f"当前平台 {sys.platform}/{machine} 没有匹配的内置发行包。请安装 Node.js 22.12 或更高版本（含 npm）后重试。")
    return suffix


def _portable_tools(root, windows):
    node = root / ("node.exe" if windows else "bin/node")
    cli = root / ("node_modules" if windows else "lib/node_modules") / "npm/bin/npm-cli.js"
    return _probe(node, [str(node), str(cli)]) if cli.is_file() else None


def _install_node(cache, suffix):
    windows = suffix.endswith(".zip")
    stem = f"node-v{NODE_RELEASE}-" + suffix.split(".", 1)[0]
    root = cache / "node" / stem
    tools = _portable_tools(root, windows)
    if tools and tools.identity[0] == NODE_RELEASE:
        return tools
    filename = f"node-v{NODE_RELEASE}-{suffix}"
    url = f"https://nodejs.org/dist/v{NODE_RELEASE}/{filename}"
    print(f"正在下载并校验 Node.js {NODE_RELEASE}（{suffix.split('.', 1)[0]}）…", flush=True)
    root.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=root.parent) as working:
            tmp = Path(working)
            archive = tmp / filename
            digest = hashlib.sha256()
            with urllib.request.urlopen(url, timeout=45) as response, archive.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest() != ARCHIVES[suffix]:
                raise RuntimeError("Node.js 下载文件未通过官方 SHA-256 校验。请检查网络后重新启动。")
            # Only the byte-for-byte pinned official archive reaches extraction. POSIX
            # tar preserves npm's relative links; filter='data' is available on newer Python.
            if windows:
                with zipfile.ZipFile(archive) as zf:
                    zf.extractall(tmp)
            else:
                with tarfile.open(archive, "r:gz") as tf:
                    tf.extractall(tmp, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            candidate = _portable_tools(tmp / stem, windows)
            if not candidate or candidate.identity[0] != NODE_RELEASE:
                raise RuntimeError("下载的 Node.js 或 npm 无法在本机运行。请安装兼容的 Node.js 22.12 或更高版本后重试。")
            if root.exists():
                root.rename(tmp / "replaced")
            (tmp / stem).rename(root)
            # Absolute npm paths change when the verified runtime is moved into place.
            tools = _portable_tools(root, windows)
            if not tools:
                raise RuntimeError("本机 Node.js 工具未能启动。请检查项目目录的执行权限后重试。")
            return tools
    except (OSError, http.client.HTTPException, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise RuntimeError(f"无法准备 Node.js。请检查到 nodejs.org 的网络连接和项目目录写入权限，或安装 Node.js 22.12+ 后重试。{exc}") from exc


def _fingerprint(base, paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(base).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _tree_files(directory):
    return [path for path in directory.rglob("*") if path.is_file()]


def _dist_hash(directory):
    if not (directory / "index.html").is_file() or not any((directory / "assets").glob("*.js")):
        return None
    return _fingerprint(directory, _tree_files(directory))


def _deps_ready(project, locked):
    """Check installed package metadata, including the native packages chosen by npm."""
    modules = project / "node_modules"
    try:
        installed = json.loads((modules / ".package-lock.json").read_bytes())["packages"]
        if not isinstance(installed, dict) or not installed or set(installed) - set(locked):
            return False
        declared = json.loads((project / "package.json").read_bytes())
        if any(declared.get(group) != locked.get("", {}).get(group)
               for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")):
            return False
        for key, package in locked.items():
            if not key or (package.get("optional") and key not in installed):
                continue
            if key not in installed or any(installed[key].get(field) != package.get(field)
                                           for field in ("version", "resolved", "integrity")):
                return False
            root = project / key
            manifest = json.loads((root / "package.json").read_bytes())
            if manifest.get("version") != package.get("version"):
                return False
            bins = manifest.get("bin", {})
            for executable in ([bins] if isinstance(bins, str) else bins.values()):
                if not (root / executable).is_file():
                    return False
        suffix = ".cmd" if os.name == "nt" else ""
        return all((modules / ".bin" / (name + suffix)).is_file() for name in ("tsc", "vite"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _native_deps_work(tools, project):
    # An installation made before the launcher had a stamp can be reused offline.
    # Both tools must actually load their platform-specific binaries with this node.
    script = "require('rollup');require('esbuild').transformSync('let x=0');require('vite');require('typescript')"
    try:
        return subprocess.run([str(tools.node), "-e", script], cwd=project, env=tools.env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _read_stamp(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _write_stamp(path, data):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)


def _npm(tools, project, args, hint):
    try:
        subprocess.run([*tools.npm, *args], cwd=project, env=tools.env(), check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(hint) from exc


def _prepare(project):
    cache = project / ".workboard-runtime"
    cache.mkdir(exist_ok=True)
    web = project / "web"
    output = web / "dist"
    previous = cache / "previous-dist"
    # Recover the previous build if the launcher was interrupted between renames.
    if previous.is_dir() and not output.exists():
        previous.rename(output)
    tools = _system_tools() or _install_node(cache, _archive_suffix())
    stamp_path = cache / "frontend.json"
    stamp = _read_stamp(stamp_path)
    lock = project / "package-lock.json"
    deps = [_fingerprint(project, [project / "package.json", lock]), *tools.identity]
    packages = json.loads(lock.read_bytes())["packages"]
    ready = _deps_ready(project, packages)
    stamped_dependencies = stamp.get("dependencies")
    if deps != stamped_dependencies or not ready:
        same_toolchain = isinstance(stamped_dependencies, list) and stamped_dependencies[1:] == tools.identity
        adopting = (stamped_dependencies is None or same_toolchain) and ready and _native_deps_work(tools, project)
        if not adopting:
            print("正在按锁文件安装前端依赖…", flush=True)
            _npm(tools, project, ["ci", "--include=dev"], "前端依赖安装失败。请检查 npm 网络连接、磁盘空间及上方日志，然后重新启动。")
        stamp = {"dependencies": deps}
        _write_stamp(stamp_path, stamp)
    sources = [web / "index.html", web / "tsconfig.json"]
    sources += _tree_files(web / "src") + _tree_files(web / "public")
    for directory in (project, web):
        sources.extend(directory.glob("vite.config.*"))
    source_hash = _fingerprint(project, sources)
    if stamp.get("sources") == source_hash and stamp.get("output") and _dist_hash(output) == stamp["output"]:
        return
    print("正在构建工作台网页…", flush=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as working:
        staged = Path(working) / "dist"
        # A relative path lets npm run the same script on Windows and POSIX.
        _npm(tools, project, ["run", "build", "--", "--emptyOutDir", "--outDir", os.path.relpath(staged, web)],
             "网页构建失败。请查看上方构建日志，修复错误后重新启动。")
        built = _dist_hash(staged)
        if not built:
            raise RuntimeError("网页构建未产生完整文件。请检查上方日志和项目写入权限后重试。")
        if previous.exists():
            shutil.rmtree(previous)
        if output.exists():
            output.rename(previous)
        try:
            staged.rename(output)
        except OSError:
            if previous.exists():
                previous.rename(output)
            raise
        _write_stamp(stamp_path, {**stamp, "sources": source_hash, "output": built})
        if previous.exists():
            shutil.rmtree(previous)


def prepare_frontend(project: Path) -> None:
    try:
        _prepare(project.resolve())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(f"无法准备工作台网页。请检查源码、锁文件及项目目录的读写权限后重试。{exc}") from exc
