"""Project sources, independent services, explicit public trees and BT-only actions."""
import io
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import manager as m
from test_sites import Panel, Process, package
from test_runtime import Proxy, TemporaryService


class Projects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getcwd())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.panel = Panel(self.base)
        self.states = {}
        self.manager = m.Manager(self.panel, self.base / "state",
                                 lambda d: self.states.setdefault(d.name, Process(d)))
        self.source = self.panel.webroot / "demo"
        self.source.mkdir()
        (self.source / "bin").mkdir()
        (self.source / "bin/server").write_bytes(m.SAMPLE.read_bytes())
        (self.source / "job").write_bytes(m.SAMPLE.read_bytes())
        (self.source / ".env").write_text("not copied")
        (self.source / "dist").mkdir()
        (self.source / "dist/index.html").write_text("hello")
        roots = patch.object(m, "PROJECT_ROOTS", (self.panel.webroot,))
        roots.start()
        self.addCleanup(roots.stop)
        self.name = "audit-" + secrets.token_hex(4)
        self.website = False

    def go(self, op, **options):
        record = next(self.manager.records(), {})
        return self.manager.dispatch(dict({"op": op, "domain": self.name, "revision": record.get("revision"),
                                           "kind": "website" if self.website else "project"}, **options))

    def local(self, op="create", **options):
        fingerprint = self.go("inspect", sourceDir=str(self.source))["fingerprint"]
        return self.go(op, **dict({"sourceDir": str(self.source), "entry": "bin/server", "trusted": True,
                                   "fingerprint": fingerprint}, **options))

    def site(self):
        self.website = True
        self.name += ".invalid"

    def test_select_independent(self):
        self.panel.platform = lambda: {"systemd": True, "nginx": False, "sample": True}
        self.panel.check = self.panel.preflight = self.panel.route = Mock(side_effect=AssertionError)
        self.assertIn(str(self.source), self.go("browse", path=str(self.panel.webroot))["items"])
        info = self.go("inspect", sourceDir=str(self.source))
        self.assertEqual(info["entries"], ["bin/server", "job"])
        self.assertEqual(info["fronts"], ["dist"])
        self.assertEqual(info["skipped"], 1)
        (self.source / "dist/index.html").write_text("changed")
        with self.assertRaisesRegex(m.Problem, "目录内容已变化"):
            self.local(fingerprint=info["fingerprint"])
        for kw in [dict(entry=""), dict(entry="not-here"), dict(trusted=False), dict(args=[";bad"]),
                   dict(entry="../bin/server"), dict(memory=1), dict(cwd="/etc"),
                   dict(restart="always\nExecStart=/bin/false"), dict(frontend="dist")]:
            with self.assertRaises(m.Problem):
                self.local(**kw)
        self.local(args=["--listen", "127.0.0.1:{port}"], cwd=".", memory=64, cpu=50, check="tcp")
        record = next(self.manager.records())
        state = self.manager.root / m.key_for(self.name)
        saved = state / "releases" / record["current"]["id"] / "web"
        (self.source / "bin/server").unlink()
        self.assertTrue((saved / "bin/server").is_file())
        self.assertFalse((saved / ".env").exists())
        unit = m.service(state.name, state, record["current"])
        self.assertIn("MemoryMax=64M", unit)
        self.assertIn("CPUQuota=50%", unit)
        self.assertNotIn("{port}", unit)
        self.assertEqual(self.go("overview")["sites"][0]["kind"], "project")
        self.local("publish", entry="job", check="worker")
        self.assertEqual(next(self.manager.records())["current"]["port"], 0)
        self.go("rollback")
        self.assertEqual(next(self.manager.records())["current"], record["current"])
        for op in ("web", "issue", "https", "bind", "unbind"):
            with self.assertRaises(m.Problem):
                self.go(op)
        self.go("stop")
        self.go("start")
        self.go("detach", confirm=self.name)
        self.go("restore")
        self.panel.check.assert_not_called()

    def test_boundaries(self):
        for other in ("/", "/etc", str(self.panel.webroot), str(self.source / "..")):
            with self.assertRaises(m.Problem):
                self.go("inspect", sourceDir=other)
        link = self.source / "switch"
        link.symlink_to(self.base)
        for op in ("inspect", "browse"):
            with self.assertRaises(m.Problem):
                self.go(op, path=str(link), sourceDir=str(self.source))
        link.unlink()
        os.link(self.source / "job", link)
        with self.assertRaises(m.Problem):
            self.local()
        link.unlink()
        self.site()
        for bad in ["config.toml", "private.key", "backend"]:
            file = self.source / "dist" / bad
            file.write_text("test")
            with self.assertRaises(m.Problem):
                self.local(frontend="dist")
            file.unlink()
        for prefix in ["/api/", "/.*", "/..", "/a;return", "//api"]:
            with self.assertRaises(m.Problem):
                self.local(frontend="dist", prefix=prefix)
        with self.assertRaises(m.Problem):
            self.local(check="worker")

    def test_zip_multi(self):
        z = package([("one", m.SAMPLE.read_bytes()), ("two", m.SAMPLE.read_bytes())])
        ticket = self.manager.dispatch(dict(op="upload", size=len(z), offset=0), io.BytesIO(z))["ticket"]
        info = self.go("inspect", ticket=ticket, size=len(z))
        self.assertEqual(info["entries"], ["one", "two"])
        self.go("create", ticket=ticket, size=len(z), entry="two", version="2026.1")
        self.assertEqual(next(self.manager.records())["current"]["entry"], "two")
        self.assertFalse((self.manager.root / "uploads" / ticket).exists())

    def test_ssl_guards_and_no_key_in_response(self):
        self.site()
        self.local()
        api, acme = Mock(), Mock()
        self.panel.public.to_dict_obj.side_effect = lambda a: type("Args", (), a)()
        self.panel.domains = lambda r: [{"name": self.name, "port": 80}]
        acme.acme_v2.return_value.apply_cert_api.return_value = {"status": True, "private_key": "test-key", "cert": "test-certificate"}
        api.panelSite.return_value.SetSSL.return_value = {"status": True}
        with patch.dict(sys.modules, panelSite=api, acme_v2=acme):
            for op, kw in [("issue", {}), ("issue", {"consent": True, "domains": [self.name, "else.invalid"]}),
                           ("unbind", {"alias": "not-bound.invalid"}), ("https", {"enable": True})]:
                with self.assertRaises(m.Problem):
                    self.go(op, confirm=self.name, **kw)
            acme.acme_v2.assert_not_called()
            self.panel.web_info = Mock(side_effect=[{"enabled": False, "domains": self.panel.domains({})},
                                                   {"enabled": False}, {"enabled": True}])
            response = self.go("issue", confirm=self.name, consent=True, domains=[self.name])
            self.assertNotIn("test-key", str(response))
            self.assertNotIn("test-key", str(next(self.manager.records())))
            api.panelSite.return_value.SetSSL.assert_called_once()

    def use_service(self):
        service = TemporaryService(self.manager.root / m.key_for(self.name))
        self.assertFalse(service.status().get("UnitFileState"))
        self.addCleanup(service.stop)
        self.manager.system = lambda d: service

    def test_real_worker_tcp(self):
        self.use_service()
        (self.source / "job").write_bytes(Path("/usr/bin/sleep").read_bytes())
        self.local(entry="job", check="worker", args=["60"], memory=32, cpu=50)
        self.assertTrue(self.go("probe")["healthy"])
        self.local("publish", check="tcp")
        self.assertTrue(self.go("probe")["healthy"])
        self.assertFalse(list(self.panel.vhost.iterdir()))

    def test_real_frontend(self):
        self.site()
        base = self.base / "proxy"
        base.mkdir()
        self.panel = Proxy(base)
        self.addCleanup(self.panel.close)
        self.manager = m.Manager(self.panel, self.base / "state")
        self.use_service()
        # An ephemeral bind mount lets the Nginx worker read only public fixtures.
        # The build root remains 0700. No production Nginx configuration is loaded.
        if os.environ.get("BT_RUST_TEST_PUBLIC") == "/opt/brs-test-public":
            public = patch.object(m, "public_path", lambda d, r: Path("/opt/brs-test-public") / d.name / r["id"])
            public.start()
            self.addCleanup(public.stop)
        self.base.chmod(0o755)
        self.local(frontend="dist", prefix="/api", strip=True)
        for _ in range(50):
            if m.http_status(self.name, self.panel.port, "/"):
                break
            __import__("time").sleep(.1)
        for path, code in [("/", 200), ("/users/2", 200), ("/api/health", 200), ("/api/unknown", 404),
                           ("/.env", 404), ("/.well-known/acme-challenge/demo", 200)]:
            self.assertEqual(m.http_status(self.name, self.panel.port, path), code, path)
        self.go("detach", confirm=self.name)


if __name__ == "__main__":
    unittest.main()
