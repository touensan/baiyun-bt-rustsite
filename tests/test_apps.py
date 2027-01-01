"""Independent application manifests, version gates and isolated source handoff."""
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

import manager as m
import cargo_job as job
from test_sites import Panel, Process, package


class UpdatePolicy(unittest.TestCase):
    def validate(self, **fields):
        return m.quick.validate(dict(entry="demo", version="1.5.0", app=dict(schema=1, id="demo", **fields)))

    def test_manifest(self):
        old = self.validate()
        self.assertEqual(old, dict(id="demo", schema=1, name="demo", minManager="3.0.0",
                                   fields=[], check="http", access="both"))
        self.assertEqual(self.validate(update={})["update"], dict(mode="restart", drainSeconds=60))
        new = self.validate(minManager="3.3.0", update={"mode": "smooth", "from": "1.4.0"})
        self.assertEqual(new["update"], {"mode": "smooth", "from": "1.4.0", "drainSeconds": 60})
        m.quick.upgrade(dict(app=old, env={}, version="1.4.0"), new, "1.5.0")
        for seconds in (5, 600):
            policy = dict(mode="smooth", drainSeconds=seconds)
            self.assertEqual(self.validate(minManager="3.3.0", update=policy)["update"], policy)
        with self.assertRaisesRegex(m.Problem, "要求管理器至少 999"):
            self.validate(minManager="999.0.0", future=True)
        with self.assertRaisesRegex(m.Problem, "未知字段"):
            self.validate(future=True)

    def test_invalid_policy(self):
        for bad in (None, [], "smooth", {"unknown": 1}, {"mode": "auto"}, {"from": "1.0"},
                    {"from": None}, {"from": "01.2.3"}):
            with self.subTest(bad=bad), self.assertRaises(m.Problem):
                self.validate(minManager="3.3.0", update=bad)
        for seconds in (True, 4, 601, 60.0, "60", None):
            with self.subTest(seconds=seconds), self.assertRaisesRegex(m.Problem, "drainSeconds"):
                self.validate(minManager="3.3.0", update=dict(mode="smooth", drainSeconds=seconds))
        for fields in ({}, dict(minManager="3.2.1")):
            with self.assertRaisesRegex(m.Problem, "minManager"):
                self.validate(update=dict(mode="smooth"), **fields)
        for check in ("tcp", "worker"):
            with self.assertRaisesRegex(m.Problem, "HTTP"):
                self.validate(minManager="3.3.0", check=check, update=dict(mode="smooth"))

    def test_overlap(self):
        overlap = m.quick.can_overlap
        policy = dict(mode="smooth")
        manual = dict(update=policy)
        self.assertEqual(m.quick.update_policy(manual), dict(mode="smooth", drainSeconds=60))
        self.assertIsNone(m.quick.update_policy(dict(app={"id": "demo"}, update=policy)))
        self.assertIsNone(m.quick.update_policy(dict(update=dict(mode="restart"))))
        for a in ({}, manual):
            for b in ({}, manual):
                self.assertEqual(overlap(a, b), bool(b))
        old = dict(app={"id": "demo"}, version="1.9.0")
        smooth = dict(app=dict(id="demo", update=policy), version="1.10.0")
        compat = dict(smooth, app=dict(id="demo", update={"mode": "smooth", "from": "1.9.0"}))
        for a, b, expected in (
                (old, old, False), (old, smooth, False), (smooth, compat, True),
                (old, compat, True), (dict(old, version="1.9.1"), compat, True),
                (dict(old, version="1.8.9"), compat, False), (dict(old, version="1.10.0"), compat, False),
                (dict(old, version="1.11.0"), compat, False), (manual, compat, False),
                (dict(old, app={"id": "other"}), compat, False)):
            with self.subTest(a=a, b=b):
                self.assertEqual(overlap(a, b), expected)
                self.assertEqual(overlap(b, a), expected)


class Applications(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.panel = Panel(self.base)
        self.process = Process(self.base / m.key_for("app.example.com"))
        self.app = m.Manager(self.panel, self.base / "state", lambda _: self.process)
        self.db = self.panel.public.get_mysql_obj_by_sid.return_value
        self.db.query.side_effect = lambda sql: [["8.4.13", 3306, "InnoDB", str(self.base)]] if "VERSION" in sql else [[0]]
        self.panel.public.to_dict_obj.side_effect = lambda d: d
        self.creator = Mock()
        self.creator.database.return_value.AddDatabase.return_value = {"status": True}
        plugin = patch.dict(sys.modules, database=self.creator)
        plugin.start()
        self.addCleanup(plugin.stop)
        self.spec = dict(schema=1, id="demo", name="Example", originEnv="SITE_URL",
                         mysql=dict(name="DB_NAME", user="DB_USER", password="DB_PASS"),
                         fields=[dict(env="EMAIL", type="email", label="邮箱", firstBoot=True),
                                 dict(env="INIT", type="password", label="密码", firstBoot=True)])
        self.form = dict(op="appInstall", domain="app.example.com", kind="website", consent=True,
                         database={"mode": "auto"}, inputs=dict(EMAIL="me@example.com", INIT="fixture-pass-111"))
        self.root = self.app.root
        self.call = self.app.dispatch

    def send(self, raw):
        n = len(raw)
        upload = self.call(dict(op="upload", size=n, offset=0), io.BytesIO(raw))
        return dict(ticket=upload["ticket"], size=n)

    def upload(self, spec=None, version="1.0.0"):
        meta = dict(entry="demo", version=version, app=self.spec if spec is None else spec)
        return self.send(package([("demo", m.SAMPLE.read_bytes()), ("rustsite.json", json.dumps(meta))]))

    def preview(self, params):
        info = self.call(dict(params, op="appInspect"))
        return dict(params, fingerprint=info["fingerprint"])

    def test_optional_http(self):
        params = dict(self.form, **self.preview(self.upload()))
        with self.assertRaises(m.Problem):
            self.call(dict(params, enableHttps="false"))
        out = self.call(dict(params, enableHttps=False))
        self.assertFalse(out["httpsOnly"])
        record = next(self.app.records())
        self.assertEqual(record["current"]["env"]["SITE_URL"], "http://" + out["domain"])
        self.assertNotIn("return 403", self.panel.check(out["domain"], 12, self.process.key).read_text())

    def test_isolated_boot_and_https_resume(self):
        phases = []
        self.process.start = lambda r: phases.append(r["env"].copy())
        params = dict(self.form, **self.preview(self.upload()))
        out = self.call(dict(params, enableHttps=True))
        self.assertTrue(out["httpsOnly"])
        self.assertEqual(len(phases), 2)
        self.assertEqual(phases[0]["INIT"], self.form["inputs"]["INIT"])
        record = next(self.app.records())
        final = record["current"]["env"]
        self.assertEqual(len(final), 4)
        self.assertEqual(phases[1], final)
        self.assertEqual(final["SITE_URL"], "https://" + self.form["domain"])
        args = self.creator.database.return_value.AddDatabase.call_args[0][0]
        self.assertEqual(args["address"], "127.0.0.1")
        self.assertEqual(args["password"], final["DB_PASS"])
        folder = self.root / self.process.key
        for data in ((folder / "environment").read_text(), json.dumps(record), json.dumps(out)):
            self.assertNotIn(self.form["inputs"]["INIT"], data)
        self.assertNotIn(args["password"], json.dumps(out))
        domain = self.form["domain"]
        self.assertIn("return 403", self.panel.check(domain, 12, self.process.key).read_text())
        with self.assertRaises(m.Problem):
            self.call(params)
        ssl = dict(op="appHttps", domain=domain, consent=True, confirm=domain, revision=out["revision"])
        for bad in (dict(revision="wrong"), dict(consent=False), dict(confirm="other.example.com")):
            with self.assertRaises(m.Problem):
                self.call(dict(ssl, **bad))
        state = dict(domains=[{"name": domain}], enabled=False, forced=False, valid=False, covered=[])
        self.panel.web_info = lambda _: state.copy()
        calls = []

        def action(record, op, options):
            calls.append(op)
            if len(calls) == 1:
                raise m.Problem("模拟证书申请失败")
            if op == "issue":
                state.update(enabled=True, valid=True, covered=[domain])
            elif op == "https":
                state.update(forced=True)
        self.panel.website_action = action
        with self.assertRaises(m.Problem):
            self.call(ssl)
        self.assertEqual(next(self.app.records()), record)
        self.assertTrue(self.call(ssl)["https"])
        self.assertTrue(self.call(ssl)["https"])
        self.assertEqual(calls, ["issue", "issue", "https"])
        self.creator.database.return_value.AddDatabase.assert_called_once()

    def test_catalog_and_portable_transfer(self):
        import remote_cargo as remote
        catalog = self.call({"op": "appCatalog"})
        self.assertEqual(len(set(x["id"] for x in catalog)), len(catalog))
        self.assertTrue(all(x["project"].startswith("https://github.com/")
                            and "version" not in x for x in catalog))
        apps = {item["id"]: item for item in catalog}
        self.assertTrue({"rustidc", "rustpan", "baiyun-browser", "pulse"}.issubset(apps))
        self.assertEqual(apps["rustpan"]["project"], "https://github.com/touensan/RustPan")
        self.assertEqual(apps["rustpan"]["packages"], "https://github.com/touensan/RustPan/releases/latest")
        with tempfile.TemporaryDirectory(dir=self.base) as tmp:
            work = Path(tmp)
            out = work / "output"
            out.mkdir()
            shutil.copyfile(m.SAMPLE, out / "program")
            stdout = Mock(buffer=io.BytesIO())
            with patch.object(remote.sys, "stdout", stdout), patch.object(remote, "notice") as notice:
                remote.send_portable(work, out, "k", "lock", "rustc")
            fields = notice.call_args.kwargs
            self.assertEqual(fields["size"], len(stdout.buffer.getvalue()))
            self.assertEqual(fields["bundle"], m.sha_file(work / "artifact.tar.zst"))
            job.unpack_artifact(work, work / "bin", fields["sha256"])
            self.assertEqual(m.sha_file(work / "bin"), m.sha_file(m.SAMPLE))

    def test_internal_http_tcp_and_worker(self):
        self.panel.platform = lambda: dict(nginx=False, systemd=True, arch="x86_64", panel="13.0.0")
        for mode in ("http", "tcp", "worker"):
            spec = dict(schema=1, id="test", check=mode)
            if mode == "http":
                spec["originEnv"] = "SITE"
            params = self.preview(self.upload(spec))
            out = self.call(dict(params, op="appInstall", domain=mode, kind="project", consent=True))
            self.assertEqual(out["port"] == 0, mode == "worker")
            self.assertEqual(self.process.active["check"], mode)
            if mode == "http":
                self.assertEqual(self.process.active["env"]["SITE"], "http://127.0.0.1:%s" % out["port"])
        self.assertFalse(any(self.panel.webroot.iterdir()))
        self.db.query.assert_not_called()

    def test_browser_sandbox_requires_operator_opt_in(self):
        spec = dict(schema=1, id="baiyun-browser", access="internal")
        form = dict(op="appInstall", domain="browser", kind="project", consent=True)
        for override in (dict(browserSandbox="true"), dict(browserSandbox=1)):
            with self.assertRaises(m.Problem):
                self.call(dict(form, **override, **self.preview(self.upload(spec))))
        with self.assertRaises(m.Problem):
            self.preview(self.upload(dict(spec, browserSandbox=True)))
        with self.assertRaises(m.Problem):
            self.call(dict(form, browserSandbox=True, **self.preview(self.upload(dict(spec, id="other")))))
        for domain, consent in (("locked", {}), ("off", dict(browserSandbox=False)),
                                ("enabled", dict(browserSandbox=True))):
            request = dict(form, domain=domain, **consent, **self.preview(self.upload(spec)))
            out = self.call(request)
            expected = "user pid net" if domain == "enabled" else "yes"
            for version in ("1.0.0", "1.1.0"):
                if version == "1.1.0":
                    update = dict(op="appUpdate", kind="project", domain=domain, consent=True,
                                  revision=out["revision"], **self.preview(self.upload(spec, version)))
                    with self.assertRaises(m.Problem):
                        self.call(dict(update, browserSandbox=True))
                    self.call(update)
                key = m.key_for(domain)
                unit = m.service(key, self.root / key, self.process.active)
                self.assertIn("RestrictNamespaces=" + expected, unit.splitlines())
                for guard in ("NoNewPrivileges=yes", "ProtectSystem=strict", "CapabilityBoundingSet="):
                    self.assertIn(guard, unit.splitlines())

    def test_versions_update_restore_and_record_compatibility(self):
        out = self.call(dict(self.form, **self.preview(self.upload(version="1.9.9"))))
        old = next(self.app.records())
        target = dict(op="appUpdate", kind="website", revision=out["revision"],
                      domain=out["domain"], consent=True)
        for slug, version in (("other", "2.0.0"), ("demo", "1.9.9"), ("demo", "1.2.0")):
            with self.assertRaises(m.Problem):
                self.call(dict(target, **self.preview(self.upload(dict(self.spec, id=slug), version))))
        with self.assertRaises(m.Problem):
            self.call(dict(target, op="publish", **self.upload()))
        self.assertEqual(old, next(self.app.records()))
        out = self.call(dict(target, **self.preview(self.upload(version="1.10.0"))))
        self.assertEqual(out["version"], "1.10.0")
        self.assertEqual(self.process.active["env"], old["current"]["env"])
        self.call(dict(target, op="rollback", revision=out["revision"]))
        self.assertEqual(self.process.active["version"], "1.9.9")
        self.creator.database.return_value.AddDatabase.assert_called_once()
        self.assertEqual(m.app_summary({"rustidc": True, "current": {}})["id"], "rustidc")
        m.quick.upgrade({"version": "0.1.0", "env": {}}, {"id": "rustidc", "fields": []}, "0.1.1", True)

    def test_reject_incompatible_or_unsafe(self):
        for bad in [dict(schema=2), dict(minManager="999.0.0"), dict(install="shell"), dict(adminPath="//other"),
                    dict(originEnv="PATH"), dict(originEnv="LD_PRELOAD"), dict(originEnv="DB_PASS"),
                    dict(check="tcp", access="website"), dict(fields=[{"env": "APP", "label": "a", "secret": "x"}])]:
            with self.assertRaises(m.Problem):
                self.preview(self.upload(dict(self.spec, **bad)))
        for bad in (package([("rustsite/info.json", "{}")]), package([("../rustsite.json", "{}")]),
                    package([("rustsite.json", '{"app":1,"app":2}')])):
            with self.assertRaises(m.Problem):
                self.preview(self.send(bad))
        opts = dict(self.form, **self.preview(self.upload()))
        for bad in (dict(inputs={}), dict(consent=False), dict(env={}), dict(sourceDir="/tmp"),
                    dict(fingerprint="0" * 64), dict(domain="https://broken"), dict(entry="evil")):
            with self.assertRaises(m.Problem):
                self.call(dict(opts, **bad))
        for version in ("10.11.3-MariaDB", "5.6.1", "5.7.30", "9.0.1"):
            self.db.query.side_effect = lambda _: [[version, 3306, "InnoDB", str(self.base)]]
            with self.assertRaises(m.Problem):
                self.preview(self.upload())
        self.creator.database.return_value.AddDatabase.assert_not_called()
        self.assertFalse(list(self.app.records()))

    def test_existing_database_must_be_empty(self):
        params = dict(self.form, **self.preview(self.upload()))
        params["database"] = dict(mode="existing", name="demo", user="demo", password="example-pass")
        self.db.query.side_effect = lambda sql: [["8.4.13", 3306, "InnoDB", str(self.base)]] if "VERSION" in sql else [[1]]
        with self.assertRaisesRegex(m.Problem, "空数据库"):
            self.call(params)
        self.db.query.side_effect = lambda sql: [["8.4.13", 3306, "InnoDB", str(self.base)]] if "VERSION" in sql else [[0]]
        params.update(self.preview(self.upload()))
        with patch.dict(sys.modules, pymysql=Mock()):
            self.call(params)
        self.assertEqual(self.process.active["env"]["DB_NAME"], "demo")
        self.creator.database.return_value.AddDatabase.assert_not_called()

    def test_failure_retains_database_and_discards_admin(self):
        self.process.fail_health = 1
        with self.assertRaisesRegex(m.Problem, "已保留本次数据库"):
            self.call(dict(self.form, **self.preview(self.upload())))
        self.assertFalse(list(self.app.records()))
        self.assertFalse(self.process.active)
        self.assertNotIn("INIT", (self.root / self.process.key / "environment").read_text())
        self.creator.database.return_value.DeleteDatabase.assert_not_called()

    def test_cargo_zip_and_directory(self):
        src = Path("examples/pulse")
        raw = package([(p.relative_to(src).as_posix(), p.read_bytes()) for p in src.rglob("*") if p.is_file()])
        opts = self.send(raw)
        info = self.call(dict(opts, op="appInspect"))
        self.assertTrue(info["cargo"] and info["locked"])
        self.assertFalse(info["builder"])
        with patch.object(m, "PROJECT_ROOTS", (src.absolute().parent,)):
            other = self.call({"op": "appInspect", "sourceDir": str(src.absolute())})
            self.assertEqual(other["fingerprint"], info["fingerprint"])
        self.assertEqual(info["entry"], "pulse/pulse")
        params = dict(opts, op="appInstall", kind="project", domain="pulse", consent=True, fingerprint=info["fingerprint"])
        with self.assertRaises(m.Problem):
            self.call(params)
        m.write(self.root / "builder.json", '{"sshAlias":"local-test"}')
        with patch.object(m, "run"):
            status = self.call(dict(params, allowBuild=True))["build"]
        work = self.root / ("job-" + status["id"])
        request = json.loads((work / "request.json").read_text())
        with patch.object(job, "transfer", return_value=dict(source=info["fingerprint"], target=info["entry"],
                   cache=False, compiler="rustc", sha256=m.sha_file(m.SAMPLE))), patch.object(job, "unpack_artifact",
                   lambda work, path, digest: shutil.copyfile(m.SAMPLE, path)):
            job.execute(self.app, request, work, lambda *args, **kw: None)
        self.assertEqual(self.process.active["app"]["id"], "pulse")
        self.assertFalse((self.root / "uploads" / opts["ticket"]).exists())


if __name__ == "__main__":
    unittest.main()
