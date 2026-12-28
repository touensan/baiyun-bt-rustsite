"""Cargo import, the worker trust boundary and transactional handoff to Manager."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import manager as m
import cargo_job as job
from test_sites import Panel, Process

if sys.version_info < (3, 11):
    import tomli
    sys.modules["tomllib"] = tomli


class Cargo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getcwd())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.panel = Panel(self.base)
        self.state = self.base / "state"
        self.process = Process(self.base / m.key_for("worker"))
        self.app = m.Manager(self.panel, self.state, lambda d: self.process)
        self.src = self.panel.webroot / "worker"
        self.put("Cargo.toml", '[package]\nname="worker"\nversion="0.1.0"\nedition="2021"\n')
        self.put("src/main.rs", "fn main() {}")
        roots = patch.object(m, "PROJECT_ROOTS", (self.panel.webroot,))
        roots.start()
        self.addCleanup(roots.stop)
        self.app.dispatch({"op": "overview"})
        m.write(self.state / "builder.json", '{"sshAlias":"local-test"}')

    def put(self, name, data):
        file = self.src / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data)

    def scan(self):
        return self.app.dispatch(dict(op="inspect", sourceDir=str(self.src)))

    def opts(self, **kw):
        info = self.scan()
        return dict(dict(op="create", domain="worker", sourceDir=str(self.src), fingerprint=info["fingerprint"],
                         trusted=True, allowBuild=True, cargo=True, kind="project", entry=info["entry"]), **kw)

    def test_select_targets_and_files(self):
        for name in (".env", ".git/config", "target/release/x", "key.pem", "data.db", ".cargo/config.toml",
                     "node_modules/foo/a.rs", "secrets.json", "dist/config.json"):
            self.put(name, "ignored")
        self.put("dist/index.html", "page")
        one = self.scan()
        self.assertEqual(one["entry"], "worker/worker")
        self.assertTrue(one["cargo"] and one["builder"] and not one["locked"])
        self.assertEqual(one["fronts"], ["dist"])
        self.assertEqual(one["files"], ["Cargo.toml", "dist/index.html", "src/main.rs"])
        self.put("src/bin/api/main.rs", "fn main() {}")
        self.put("src/bin/task.rs", "fn main() {}")
        many = self.scan()
        self.assertEqual(many["entry"], "")
        self.assertEqual(many["entries"], ["worker/api", "worker/task", "worker/worker"])
        self.assertNotEqual(many["fingerprint"], one["fingerprint"])

    def test_workspace(self):
        self.put("Cargo.toml", '[workspace]\nmembers=["crates/*"]\nexclude=["crates/no"]')
        for p in ("no", "api"):
            self.put("crates/" + p + "/Cargo.toml", '[package]\nname="' + p + '"\nautobins=false\n'
                     '[[bin]]\nname="web"\npath="app.rs"')
            self.put("crates/" + p + "/app.rs", "fn main() {}")
        self.put("Cargo.lock", "version=4")
        info = self.scan()
        self.assertTrue(info["locked"])
        self.assertEqual(info["targets"], {"api/web": "crates/api/app.rs"})

    def test_reject_unsafe_or_unrunnable(self):
        orig = (self.src / "Cargo.toml").read_text()
        for data in ("Bad!", orig+'[dependencies]\nx={git="https://example.invalid/x"}',
                     orig+'[[bin]]\nname="bad"\npath="../bad.rs"', orig+'autobins=false'):
            self.put("Cargo.toml", data)
            with self.assertRaises(m.Problem):
                self.scan()
        self.put("Cargo.toml", orig)
        self.put("src/a.rs", 'const PASSWORD: &str = "placeholder";\n// password="placeholder"')
        with self.assertRaises(m.Problem):
            self.scan()
        (self.src / "src/a.rs").unlink()
        (self.src / "src/b.rs").symlink_to(self.src / "src/main.rs")
        with self.assertRaises(m.Problem):
            self.scan()

    def test_queue_and_trust(self):
        with patch.object(m, "run") as call:
            for kw in (dict(allowBuild=False), dict(trusted=False), dict(features=["-p"]),
                       dict(entry="../test"), dict(cargo=False), dict(noDefault="yes")):
                with self.assertRaises(m.Problem):
                    self.app.dispatch(self.opts(**kw))
            call.assert_not_called()
            opts = self.opts(env={"SECRET": "runtime-only"})
            task = self.app.dispatch(opts)["build"]
            self.assertNotIn("runtime-only", str(task) + str(call.call_args))
            self.assertEqual(task, self.app.dispatch(dict(op="buildStatus", id=task["id"])))
            with self.assertRaisesRegex(m.Problem, "已有源码任务"):
                self.app.dispatch(opts)
            self.assertFalse(any(self.app.records()))
            call.assert_called_once()

    def test_no_transfer_after_change(self):
        opts = self.opts()
        self.put("src/main.rs", "// new")
        with patch.object(job, "transfer") as transfer, self.assertRaisesRegex(m.Problem, "变化"):
            job.execute(self.app, opts, self.base, lambda *a, **k: None)
        transfer.assert_not_called()

    def test_publish_assets_and_stale_build(self):
        self.put("static/index.html", "body")
        self.put("build.rs", "fn main() {}")
        def transfer(host, work, source, info, options, report):
            return dict(target=options["entry"], sha256=m.sha_file(m.SAMPLE),
                        source=info["fingerprint"], cache=True, compiler="rustc")
        def unpack(work, binary, digest):
            shutil.copyfile(m.SAMPLE, binary)
        with patch.object(job, "transfer", transfer), patch.object(job, "unpack_artifact", unpack):
            for i in (0, 1):
                work = self.base / ("tmp" + str(i))
                work.mkdir()
                if not i:
                    job.execute(self.app, self.opts(), work, lambda *a, **k: None)
                    delivered = self.process.active
                    web = self.state / m.key_for("worker") / "releases" / delivered["id"] / "web"
                    self.assertEqual(delivered["entry"], "worker")
                    self.assertEqual({p.relative_to(web).as_posix() for p in web.rglob("*") if p.is_file()},
                                     {"static/index.html", "worker"})
                else:
                    with self.assertRaisesRegex(m.Problem, "其他窗口"):
                        job.execute(self.app, self.opts(op="publish", revision="stale"), work, lambda *a, **k: None)
                    self.assertEqual(delivered, self.process.active)

