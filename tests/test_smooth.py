"""Transactional handover tests. No real service, nginx, compiler or panel."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import socket
import unittest
from unittest.mock import Mock, patch

import cargo_job
import manager as m
import test_sites
from test_sites import Process, package


class Killed(BaseException):
    pass


class Slot(Process):
    def __init__(self, directory, slot):
        super().__init__(directory)
        self.slot = slot
        self.starts = self.stops = 0

    def start(self, release):
        self.starts += 1
        super().start(release)

    def disable(self):
        self.enabled = False

    def stop(self, remove=False):
        if self.active:
            self.stops += 1
        super().stop(remove)

    def stop_async(self):
        self.stop()


class Smooth(unittest.TestCase):
    call, record, upload = test_sites.Tests.call, test_sites.Tests.record, test_sites.Tests.upload

    def setUp(self):
        test_sites.Tests.setUp(self)
        self.a, self.b = (Slot(self.site, slot) for slot in "ab")
        self.manager.system = lambda d, slot="a": self.a if slot == "a" else self.b
        self.manager.start_drain = Mock()
        self.panel.workers = Mock(return_value={"1"})
        self.panel.reloaded = Mock(return_value=True)
        self.panel.proxy_health = Mock()
        def checked(system, domain, release):
            return dict(healthy=system.active == release, code=200, pid=system.slot)
        mocks = patch.multiple(m, SAMPLE=Path("/usr/bin/true"), run=Mock(side_effect=AssertionError),
                               check_running=Mock(side_effect=checked), READY_TIMEOUT=.05,
                               DRAIN_MIN=0, DRAIN_IDLE=0, POLL=.001, STOP_TIMEOUT=.01)
        mocks.start()
        self.addCleanup(mocks.stop)
        self.pending = self.site / "pending.json"

    def create(self):
        self.call("create", sample=True, smooth=True, version="1", drainSeconds=7)

    def finish(self):
        record = self.record()
        self.manager.drain(self.site, record["retiring"]["token"])
        self.assertNotIn("retiring", self.record())
        self.assertEqual(self.record()["revision"], record["revision"])

    def test_roundtrip(self):
        self.create()
        port = self.record()["current"]["port"]
        self.assertTrue(self.call("publish", sample=True, version="2")["smooth"])
        self.assertEqual(self.record()["slot"], "b")
        self.assertFalse(self.a.enabled)
        self.assertTrue(self.b.enabled)
        self.assertEqual(self.a.starts, 1)
        item = self.call("overview")["sites"][0]
        self.assertEqual((item["slot"], item["smooth"], item["drainSeconds"], item["update"]),
                         ("b", True, 7, "manual"))
        self.assertEqual(item["retiring"]["version"], "1")
        ports = self.record()["ports"]
        self.finish()
        self.assertTrue(self.call("rollback")["smooth"])
        self.assertEqual(self.record()["current"]["port"], port)
        self.finish()
        self.call("restart")
        self.assertEqual(self.record()["ports"], ports)
        self.finish()
        other = m.choose_port(0, set(ports.values()))
        self.call("settings", port=other, boot=False, drainSeconds=10)
        self.assertEqual(self.record()["current"]["port"], other)
        self.assertFalse(self.a.enabled)
        self.assertEqual(self.record()["retiring"]["limit"], 10)
        self.finish()
        self.call("settings", smooth=False)
        self.assertNotIn("update", self.record()["current"])

    def test_direct_and_legacy(self):
        self.call("create", sample=True)
        self.assertNotIn("slot", self.record())
        self.assertNotIn("ports", self.record())
        self.call("settings", smooth=True)
        self.finish()
        for op, kwargs in (("restart", {}), ("settings", {"memory": 128}),
                           ("publish", {"sample": True}), ("rollback", {})):
            self.assertNotIn("smooth", self.call(op, direct=True, **kwargs))
            self.assertEqual(self.record()["slot"], "b")
            self.assertEqual(self.b.active, self.record()["current"])
        self.call("stop")
        self.call("start")
        self.assertTrue(self.b.active)
        self.call("detach", confirm=self.domain)
        self.call("restore")
        self.assertEqual(self.record()["slot"], "a")
        self.assertTrue(self.a.active)
        self.assertFalse(self.b.active)

    def app(self, version, **kw):
        app = dict(schema=1, id="demo", **kw)
        raw = package([("server", m.SAMPLE.read_bytes()), ("rustsite.json",
                       json.dumps(dict(entry="server", app=app, version=version)))])
        opts = self.upload(raw)
        return dict(opts, fingerprint=self.call("appInspect", **opts)["fingerprint"], consent=True, kind="website")

    def test_app_from(self):
        self.call("appInstall", **self.app("1.0.0"))
        before = self.record()
        self.assertNotIn("update", before["current"]["app"])
        self.assertNotIn("smooth", self.call("restart"))
        self.assertEqual(self.b.starts, 0)
        self.panel.workers.assert_not_called()
        with self.assertRaises(m.Problem):
            self.call("settings", smooth=True)
        policy = {"mode": "smooth", "from": "1.0.0", "drainSeconds": 8}
        opts = self.app("2.0.0", minManager="3.3.0", update=policy)
        with self.assertRaises(m.Problem):
            self.call("appUpdate", smooth=False, **opts)
        result = self.call("appUpdate", **opts)
        self.assertTrue(result["smooth"] and result["updated"])
        self.assertEqual(result["port"], self.b.active["port"])
        self.finish()
        self.assertTrue(self.call("rollback")["smooth"])
        self.finish()
        self.assertNotIn("smooth", self.call("appUpdate", direct=True,
                         **self.app("3.0.0", minManager="3.3.0", update=policy)))

    def test_failure(self):
        self.create()
        old = self.record()
        for fail in (patch.object(self.b, "start", side_effect=m.Problem("启动失败")),
                     patch.object(self.panel, "workers", side_effect=m.Problem("worker")),
                     patch.object(self.panel, "reloaded", side_effect=[False, True]),
                     patch.object(self.panel, "proxy_health", side_effect=m.Problem("502")),
                     patch.object(self.b, "enable", side_effect=m.Problem("boot")),
                     patch.object(self.manager, "save", side_effect=OSError)):
            with fail, self.assertRaisesRegex(m.Problem, "旧版一直在服务"):
                self.call("publish", sample=True)
            self.assertEqual(self.record(), old)
            self.assertFalse(self.pending.exists() or self.b.active)
        self.panel.fail_reload = 1
        with self.assertRaisesRegex(m.Problem, "旧版一直在服务"):
            self.call("restart")
        with patch.object(self.b, "start"), self.assertRaisesRegex(m.Problem, "连续三次"):
            self.call("restart")
        self.assertEqual((self.a.starts, self.a.stops), (1, 0))
        self.assertIn(":%s;" % self.a.active["port"], self.route.read_text())

    def test_recover_stages(self):
        self.create()
        for obj, method in ((self.b, "status"), (self.b, "start"), (m, "ready"), (self.panel, "workers"),
                            (self.panel, "route"), (self.panel, "reloaded"), (self.panel, "proxy_health"),
                            (self.b, "enable"), (self.manager, "save"), (self.a, "disable")):
            with self.subTest(stage=method), patch.object(obj, method, side_effect=Killed), self.assertRaises(Killed):
                self.call("publish", sample=True)
            self.assertEqual(json.loads(self.pending.read_text())["smooth"]["slot"], "b")
            self.call("recover")
            self.assertFalse(self.pending.exists())
            self.assertEqual((self.a.starts, self.a.stops), (1, 0))
            if method == "disable":
                self.assertEqual(self.record()["slot"], "b")
                self.assertFalse(self.a.enabled)
                self.finish()
            else:
                self.assertFalse(self.b.active)
            self.assertIn(":%s;" % self.record()["current"]["port"], self.route.read_text())

    def test_failed_switchback(self):
        self.create()
        self.panel.reloaded.return_value = False
        with self.assertRaisesRegex(m.Problem, "恢复管理"):
            self.call("restart")
        with self.assertRaises(m.Problem):
            self.call("recover")
        self.assertTrue(self.pending.exists() and self.b.active and self.a.active)
        self.assertEqual((self.a.starts, self.a.stops), (1, 0))
        self.a.active = None
        self.panel.reloaded.return_value = True
        self.call("recover")
        self.assertTrue(self.a.active)
        self.assertFalse(self.b.active)

    def test_memory(self):
        self.create()
        with patch.object(m, "memory_check", side_effect=m.Problem("直接重启")):
            with self.assertRaisesRegex(m.Problem, "直接重启"):
                self.call("restart")
            self.assertFalse(self.pending.exists())
            self.call("restart", direct=True)
        with patch.object(self.a, "status", return_value={"MemoryCurrent": str(512*m.MIB)}), \
                patch.object(Path, "read_text", return_value="MemTotal: 4096000 kB\nMemAvailable: 307200 kB"):
            with self.assertRaisesRegex(m.Problem, "可用内存"):
                m.memory_check(self.a, {})
            m.memory_check(self.a, {"memory": 100})

    def test_busy_and_stop(self):
        self.create()
        self.call("restart")
        for op in ("publish", "settings", "rollback", "restart", "start", "appUpdate"):
            with self.assertRaisesRegex(m.Problem, "收尾"):
                self.call(op, direct=True, cargo=True)
        self.call("logs")
        self.assertTrue(self.call("probe")["healthy"])
        with patch.object(m, "website_edit", return_value="ok"):
            self.call("bind")
            self.call("https")
        self.call("recover")
        token = self.record()["retiring"]["token"]
        self.call("stop")
        self.assertFalse(self.a.active or self.b.active or self.record().get("retiring"))
        self.call("start")
        self.call("restart")
        self.manager.drain(self.site, token)
        self.assertTrue(self.a.active and self.b.active)
        self.call("detach", confirm=self.domain)
        self.assertFalse(self.a.active or self.b.active or self.record().get("retiring"))

    def test_settle(self):
        self.create()
        self.manager.start_drain.side_effect = m.Problem("failed")
        with patch.object(m.sys, "stderr"):
            self.call("restart")
        record = self.record()
        record["retiring"]["started"] -= 70
        self.manager.save(self.site, record)
        self.manager.start_drain.side_effect = None
        with patch.object(m, "run", return_value="inactive"):
            self.assertEqual(self.manager.settle_all(), [self.domain])
        self.assertEqual(self.manager.start_drain.call_count, 2)
        self.a.stop()
        self.assertFalse(self.manager.settle_all())
        self.assertNotIn("retiring", self.record())

    def test_timeout_and_token(self):
        self.create()
        self.call("restart")
        old = self.record()
        old["retiring"]["started"] -= 10
        self.manager.save(self.site, old)
        with patch.object(m, "established", return_value=True), patch.object(self.a, "stop_async"), \
                self.assertRaisesRegex(m.Problem, "停止超时"):
            self.finish()
        self.assertEqual(old, self.record())
        with patch.object(m, "established", return_value=True):
            self.finish()

    def test_waits_for_nginx_workers(self):
        self.create()
        self.call("restart")
        self.assertEqual(self.record()["retiring"]["workers"], ["1"])
        with patch.object(m, "nginx_exiting", side_effect=[True, True, False, False]) as busy:
            self.finish()
        self.assertEqual(busy.call_count, 4)
        self.assertFalse(m.nginx_exiting([str(os.getpid()), "999999999"]))

    def test_overview_settles(self):
        self.create()
        self.call("restart")
        self.a.stop()
        with (self.manager.root / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.manager.dispatch({"op": "overview"})
            self.assertIn("retiring", self.record())
        self.manager.dispatch({"op": "overview"})
        self.assertNotIn("retiring", self.record())

    def test_old_dies_before_switchback(self):
        self.create()
        def fail(record):
            self.a.active = None
            raise m.Problem("502")
        with patch.object(self.panel, "proxy_health", side_effect=fail), patch.object(m, "linger") as linger, \
                self.assertRaisesRegex(m.Problem, "旧版"):
            self.call("restart")
        linger.assert_called_once()
        self.assertTrue(self.a.active)
        self.assertFalse(self.b.active or self.pending.exists())

    def test_dead_new_keeps_old(self):
        self.create()
        self.call("publish", sample=True, version="2")
        current, self.b.active = self.b.active, None
        token = self.record()["retiring"]["token"]
        class Stop(Exception):
            pass
        real = m.time.sleep
        def nap(seconds):
            if seconds == 77:
                raise Stop
            real(seconds)
        with patch.object(m, "REPAIR", 77), patch.object(m.time, "sleep", side_effect=nap), self.assertRaises(Stop):
            self.manager.drain(self.site, token)
        self.assertTrue(self.a.active)
        self.assertIn("retiring", self.record())
        self.call("rollback")
        self.assertEqual(self.record()["current"]["version"], "1")
        self.assertEqual(self.b.active["port"], current["port"])
        with self.assertRaisesRegex(m.Problem, "收尾"):
            self.call("restart")
        self.finish()
        self.assertFalse(self.a.active)

    def test_interrupted_port_reserved(self):
        self.create()
        with patch.object(self.manager, "save", side_effect=Killed), self.assertRaises(Killed):
            self.call("restart")
        port = json.loads(self.pending.read_text())["smooth"]["port"]
        self.assertIn(port, self.manager.used_ports("other.example.com"))
        self.call("recover")
        self.assertNotIn(port, self.manager.used_ports("other.example.com"))

    def test_restore_returns_to_first_slot(self):
        self.create()
        self.call("restart")
        self.finish()
        port = self.record()["current"]["port"]
        self.call("detach", confirm=self.domain)
        self.call("restore")
        record = self.record()
        self.assertEqual((record["slot"], record["ports"]), ("a", {"a": port}))
        self.assertTrue(self.a.active and not self.b.active)

    def test_rollback_hint(self):
        self.create()
        self.call("publish", sample=True, smooth=False, direct=True)
        record = self.record()
        info = m.summarize(record, self.manager.system_for(self.site, record))
        self.assertFalse(info["smooth"])
        self.assertTrue(info["rollbackSmooth"])

    def test_ports_and_prune(self):
        self.create()
        self.call("restart")
        port = self.a.active["port"]
        with self.assertRaisesRegex(m.Problem, "端口已被占用"):
            self.call("create", sample=True, domain="second.test", port=port)
        record = self.record()
        retired = record["retiring"]["release"] = "e"*24
        self.manager.save(self.site, record)
        paths = [self.site / "releases" / retired, m.public_path(self.site, {"id": retired})]
        for path in paths:
            path.mkdir(parents=True)
        self.manager.prune(self.site, record)
        self.assertTrue(all(path.exists() for path in paths))
        self.finish()
        self.assertFalse(any(path.exists() for path in paths))
        with socket.socket() as claimed:
            claimed.bind(("127.0.0.1", port))
            self.call("restart")
            self.assertNotEqual(self.a.active["port"], port)

    @patch.object(m, "cargo_manifest", lambda path: {"package": {"name": "worker"}})
    def test_cargo(self):
        self.create()
        source = self.panel.webroot / "worker"
        source.mkdir()
        (source / "src").mkdir()
        (source / "Cargo.toml").write_text('[package]\nname="worker"\nversion="0.1.0"\n')
        (source / "src/main.rs").write_text("fn main() {}")
        m.write(self.manager.root / "builder.json", '{"sshAlias":"local-test"}')
        with patch.object(m, "PROJECT_ROOTS", (self.panel.webroot,)), patch.object(m, "run"):
            info = self.call("inspect", sourceDir=str(source))
            proof = dict(source=info["fingerprint"], target=info["entry"], cache=True,
                         compiler="rustc", sha256=m.sha_file(m.SAMPLE))
            for direct in (False, True):
                status = self.call("publish", cargo=True, trusted=True, allowBuild=True, direct=direct,
                                   sourceDir=str(source), entry=info["entry"], fingerprint=info["fingerprint"])["build"]
                work = self.manager.root / ("job-" + status["id"])
                request = json.loads((work / "request.json").read_text())
                with patch.object(cargo_job, "transfer", return_value=proof), patch.object(
                        cargo_job, "unpack_artifact", lambda w, p, digest: shutil.copyfile(m.SAMPLE, p)):
                    cargo_job.execute(self.manager, request, work, Mock())
                self.assertEqual(self.record()["slot"], "b")
                self.assertEqual(bool(self.record().get("retiring")), not direct)
                if not direct:
                    self.finish()
                m.write(self.manager.root / "build.json", json.dumps(dict(status, done=True)))

    def test_units(self):
        self.create()
        unit = m.service(self.site.name, self.site, self.a.active, "b")
        for expected in ("User=" + self.site.name, "RuntimeDirectory=" + self.site.name + "-b",
                         "StateDirectory=" + self.site.name, "TimeoutStopSec=30",
                         "/environment-b", "/run/" + self.site.name + "-b/app"):
            self.assertIn(expected, unit)
        self.assertTrue(unit.startswith("# RustSite " + self.site.name + "\n"))
        with patch.object(m, "run", return_value="") as run:
            m.System(self.site, "b").logs()
            for suffix in (".service", "-b.service"):
                self.assertIn("--unit=" + self.site.name + suffix, run.call_args.args)

    def test_failed_candidate_cleanup(self):
        self.create()
        with patch.object(m, "UNITS", self.base), patch.object(m, "run") as run:
            candidate = m.System(self.site, "b")
            candidate.unit.write_text(m.service(self.site.name, self.site, self.a.active, "b"))
            candidate.env.write_text("test")
            run.return_value = "ActiveState=failed"
            candidate.stop(remove=True)
            run.assert_any_call("systemctl", "reset-failed", candidate.name, check=False)
            self.assertFalse(candidate.unit.exists() or candidate.env.exists())
            self.assertNotIn(self.site.name + ".service", str(run.call_args_list))

    def test_recover_after_unlink(self):
        self.create()
        with patch.object(self.manager, "start_drain", side_effect=Killed), self.assertRaises(Killed):
            self.call("restart")
        self.assertFalse(self.pending.exists())
        self.call("recover")
        self.manager.start_drain.assert_called_once()
        self.finish()
        self.assertEqual((self.a.starts, self.b.starts), (1, 1))

    def test_pending_blocks_drain_and_settle(self):
        self.create()
        self.call("restart")
        record = self.record()
        self.pending.write_text('{"op":"stop"}')
        self.manager.drain(self.site, record["retiring"]["token"])
        self.assertEqual(self.record(), record)
        self.assertTrue(self.a.active)
        self.a.stop()
        self.assertEqual(self.manager.settle_all(), [self.domain])
        self.assertEqual(self.record(), record)

    def test_token_rechecked_with_lock(self):
        self.create()
        self.call("restart")
        record = self.record()
        token = record["retiring"]["token"]
        def replace_token(lock, operation):
            record["retiring"]["token"] = "new"
            self.manager.save(self.site, record)
        with patch.object(m.fcntl, "flock", side_effect=replace_token):
            self.manager.drain(self.site, token)
        self.assertTrue(self.a.active)
        self.assertEqual(self.record(), record)

    def test_eligibility(self):
        self.create()
        for bad in (dict(smooth=1), dict(drainSeconds=False), dict(drainSeconds=4),
                    dict(drainSeconds=601), dict(direct="true")):
            with self.assertRaises(m.Problem):
                self.call("settings", **bad)
        self.a.stop()
        self.assertNotIn("smooth", self.call("restart"))
        self.assertEqual(self.b.starts, 0)
        record = self.record()
        record["current"].update(app=dict(id="demo", originEnv="SITE", update={"mode": "smooth"}),
                                 env={"SITE": "http://127.0.0.1:1234"})
        self.manager.save(self.site, record)
        self.assertNotIn("smooth", self.call("restart"))
        self.assertEqual(self.b.starts, 0)

    def test_web_domain(self):
        self.call("create", sample=True, kind="project", smooth=True)
        self.assertNotIn("smooth", self.call("restart", kind="project"))
        host = "bound.example.com"
        self.call("expose", kind="project", site=host, confirm=host)
        self.assertTrue(self.call("restart", kind="project")["smooth"])
        self.assertEqual(self.panel.proxy_health.call_args.args[0]["domain"], host)
        self.finish()
        self.call("detach", kind="project", confirm=self.domain)
        self.assertFalse(self.a.active or self.b.active)

    def test_worker_generation(self):
        with patch.object(m, "RELOAD_TIMEOUT", .01):
            self.panel.workers.return_value = {"2", "3"}
            self.assertFalse(m.Baota.reloaded(self.panel, {"1", "2"}))
            self.panel.workers.side_effect = [m.Problem("not ready"), {"3", "4"}]
            self.assertTrue(m.Baota.reloaded(self.panel, {"1", "2"}))

    def test_proxy_health(self):
        self.create()
        record = self.record()
        config = self.panel.vhost / (self.domain + ".conf")
        config.write_text("listen 127.0.0.1:9988;")
        with patch.object(m, "http_status") as status:
            m.Baota.proxy_health(self.panel, record)
            config.write_text("listen 203.0.113.7:80;")
            m.Baota.proxy_health(self.panel, record)
            status.assert_not_called()
            config.write_text("listen 80;")
            for code in (301, 403, 404):
                status.return_value = code
                m.Baota.proxy_health(self.panel, record)
            for code in (0, 502, 503, 504):
                status.return_value = code
                with self.assertRaises(m.Problem):
                    m.Baota.proxy_health(self.panel, record)
        config.write_text("listen 80; listen [::]:443 ssl; # HTTP_TO_HTTPS_START")
        with patch.object(m.http.client, "HTTPSConnection") as https, patch.object(m.socket, "create_connection") as connect:
            https.return_value.getresponse.return_value.status = 200
            m.Baota.proxy_health(self.panel, record)
            self.assertEqual(https.call_args.args, (self.domain, 443))
            https.return_value._create_connection((self.domain, 443), 3)
            connect.assert_called_once_with(("127.0.0.1", 443), 3)

    def test_health_streak(self):
        check = m.check_running
        check.side_effect = [dict(healthy=h, pid=p) for h, p in
                             [(True, 1), (False, 1), (True, 1), (True, 2), (True, 2), (True, 2)]]
        m.ready(self.a, self.domain, {})
        self.assertEqual(check.call_count, 6)


if __name__ == "__main__":
    unittest.main()
