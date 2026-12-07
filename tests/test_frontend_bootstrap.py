import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from workboard import frontend


class FrontendPreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.web = self.root / "web"
        (self.web / "src").mkdir(parents=True)
        (self.web / "index.html").write_text("<div></div>", encoding="utf-8")
        (self.web / "tsconfig.json").write_text("{}", encoding="utf-8")
        self.source = self.web / "src/main.tsx"
        self.source.write_text("source", encoding="utf-8")
        self.lock = self.root / "package-lock.json"
        self.packages = {"": {}, "node_modules/pkg": {"version": "1.0.0"}}
        self.lock.write_text(json.dumps({"packages": self.packages}), encoding="utf-8")
        (self.root / "package.json").write_text("{}", encoding="utf-8")
        self.tools = frontend.Toolchain(Path("node"), ["npm"], ["24.0.0", "11.0.0", "linux", "x64", ""])
        self.commands = []
        self.fail = False
        self.out = self.web / "dist"
        self.js = self.out / "assets/app.js"
        self.module = self.root / "node_modules/pkg/package.json"
        self.patch("_system_tools", return_value=self.tools)
        self.patch("_npm", side_effect=self.fake_npm)

    def patch(self, name, **kwargs):
        patcher = patch.object(frontend, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def dependencies(self):
        modules = self.root / "node_modules"
        (modules / ".bin").mkdir(parents=True, exist_ok=True)
        self.module.parent.mkdir(exist_ok=True)
        self.module.write_text(json.dumps(self.packages["node_modules/pkg"]), encoding="utf-8")
        (modules / ".package-lock.json").write_text(json.dumps({"packages": {
            "node_modules/pkg": self.packages["node_modules/pkg"],
        }}), encoding="utf-8")
        for cli in ("tsc", "vite"):
            (modules / ".bin" / (cli + (".cmd" if os.name == "nt" else ""))).touch()

    def fake_npm(self, tools, project, args, hint):
        self.commands.append(args[0])
        if args[0] == "ci":
            self.assertEqual(args, ["ci", "--include=dev"])
            self.dependencies()
        else:
            self.assertEqual(args[:3], ["run", "build", "--"])
            output = self.web / args[args.index("--outDir") + 1]
            (output / "assets").mkdir(parents=True)
            (output / "assets/app.js").write_text(self.source.read_text(encoding="utf-8"), encoding="utf-8")
            if self.fail:
                raise RuntimeError("网页构建失败")
            (output / "index.html").write_text("<script></script>", encoding="utf-8")

    def test_skip_unchanged_and_rebuild_source_and_modified_or_missing_assets(self):
        frontend.prepare_frontend(self.root)
        frontend.prepare_frontend(self.root)
        self.assertEqual(self.commands, ["ci", "run"])
        self.js.write_text("modified", encoding="utf-8")
        frontend.prepare_frontend(self.root)
        self.js.unlink()
        frontend.prepare_frontend(self.root)
        self.source.write_text("updated", encoding="utf-8")
        frontend.prepare_frontend(self.root)
        self.assertEqual(self.commands, ["ci", "run", "run", "run", "run"])
        self.assertEqual(self.js.read_text(encoding="utf-8"), "updated")

    def test_changes_to_runtime_lock_or_installed_modules_reinstall(self):
        frontend.prepare_frontend(self.root)
        self.tools.identity[0] = "24.1.0"
        frontend.prepare_frontend(self.root)
        self.lock.write_text(json.dumps({"packages": self.packages}, indent=2), encoding="utf-8")
        frontend.prepare_frontend(self.root)
        self.module.unlink()
        frontend.prepare_frontend(self.root)
        self.assertEqual(self.commands, ["ci", "run"] * 4)

    def test_first_use_adopts_working_matching_tree_and_repairs_broken_native_tree(self):
        self.dependencies()
        probe = self.patch("_native_deps_work", return_value=True)
        frontend.prepare_frontend(self.root)
        probe.assert_called_once()
        self.assertEqual(self.commands, ["run"])
        (self.root / ".workboard-runtime/frontend.json").unlink()
        probe.return_value = False
        frontend.prepare_frontend(self.root)
        self.assertEqual(self.commands, ["run", "ci", "run"])

    def test_reuses_matching_dependencies_installed_before_lock_change_is_seen(self):
        self.dependencies()
        self.patch("_native_deps_work", return_value=True)
        frontend.prepare_frontend(self.root)
        self.packages["node_modules/pkg"]["version"] = "2.0.0"
        self.lock.write_text(json.dumps({"packages": self.packages}), encoding="utf-8")
        self.dependencies()
        frontend.prepare_frontend(self.root)
        assert self.commands == ["run", "run"], self.commands

    def test_failed_build_keeps_existing_dist_and_retry_recovers_interrupted_swap(self):
        frontend.prepare_frontend(self.root)
        self.source.write_text("changed", encoding="utf-8")
        self.fail = True
        with self.assertRaisesRegex(RuntimeError, "构建失败"):
            frontend.prepare_frontend(self.root)
        self.assertEqual(self.js.read_text(encoding="utf-8"), "source")
        self.out.rename(self.root / ".workboard-runtime/previous-dist")
        with self.assertRaisesRegex(RuntimeError, "构建失败"):
            frontend.prepare_frontend(self.root)
        self.assertEqual(self.js.read_text(encoding="utf-8"), "source")
        self.fail = False
        frontend.prepare_frontend(self.root)
        self.assertEqual(self.js.read_text(encoding="utf-8"), "changed")


class PortableNodeTests(unittest.TestCase):
    def test_supported_os_architectures_select_pinned_official_files(self):
        for system, machine, expected in (
            ("win32", "AMD64", "win-x64.zip"), ("win32", "ARM64", "win-arm64.zip"),
            ("darwin", "x86_64", "darwin-x64.tar.gz"), ("darwin", "arm64", "darwin-arm64.tar.gz"),
            ("linux", "x86_64", "linux-x64.tar.gz"), ("linux", "aarch64", "linux-arm64.tar.gz"),
        ):
            with self.subTest(system=system, machine=machine), patch.object(frontend.sys, "platform", system), \
                    patch.object(frontend.platform, "machine", return_value=machine), \
                    patch.object(frontend.platform, "libc_ver", return_value=("glibc", "2.36")):
                self.assertEqual(frontend._archive_suffix(), expected)
                self.assertRegex(frontend.ARCHIVES[expected], r"^[0-9a-f]{64}$")
        with patch.object(frontend.sys, "platform", "linux"), \
                patch.object(frontend.platform, "libc_ver", return_value=("musl", "1.2")):
            with patch.object(frontend.platform, "machine", return_value="x86_64"):
                self.assertEqual(frontend._archive_suffix(), "linux-x64-musl.tar.gz")
            with patch.object(frontend.platform, "machine", return_value="aarch64"), \
                    self.assertRaisesRegex(RuntimeError, "请安装 Node.js"):
                frontend._archive_suffix()

    def test_zip_tar_verification_and_cached_reuse(self):
        def probe(node, npm):
            if node.is_file() and Path(npm[-1]).is_file():
                return frontend.Toolchain(node, npm, [frontend.NODE_RELEASE])

        for suffix in ("win-arm64.zip", "linux-x64.tar.gz", "darwin-arm64.tar.gz"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                stem = f"node-v{frontend.NODE_RELEASE}-" + suffix.split(".", 1)[0]
                data = io.BytesIO()
                if suffix.endswith(".zip"):
                    with zipfile.ZipFile(data, "w") as archive:
                        archive.writestr(stem + "/node.exe", b"node")
                        archive.writestr(stem + "/node_modules/npm/bin/npm-cli.js", b"npm")
                else:
                    with tarfile.open(fileobj=data, mode="w:gz") as archive:
                        for name in ("/bin/node", "/lib/node_modules/npm/bin/npm-cli.js"):
                            item = tarfile.TarInfo(stem + name)
                            item.size = 3
                            archive.addfile(item, io.BytesIO(b"bin"))
                payload = data.getvalue()
                with patch.object(frontend, "_probe", side_effect=probe), patch.object(
                    frontend.urllib.request, "urlopen", side_effect=lambda *_args, **_kwargs: io.BytesIO(payload)
                ) as download:
                    with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                        frontend._install_node(root, suffix)
                    self.assertFalse((root / "node" / stem).exists())
                    with patch.dict(frontend.ARCHIVES, {suffix: hashlib.sha256(payload).hexdigest()}):
                        tool = frontend._install_node(root, suffix)
                        self.assertTrue(tool.node.is_file())
                        frontend._install_node(root, suffix)
                    self.assertEqual(download.call_count, 2)
                    self.assertIn("https://nodejs.org/dist/v", download.call_args.args[0])

    def test_invalid_toolchain_is_rejected_before_use(self):
        with tempfile.TemporaryDirectory() as temp:
            node = Path(temp) / "node"
            node.touch()
            with patch("workboard.frontend.subprocess.check_output", side_effect=['["22.11.9","linux","x64"]']):
                self.assertIsNone(frontend._probe(node, ["npm"]))
            with patch("workboard.frontend.subprocess.check_output",
                       side_effect=['["22.12.0","linux","x64"]', '10.9.0']):
                self.assertEqual(frontend._probe(node, ["npm"]).identity[:2], ["22.12.0", "10.9.0"])
