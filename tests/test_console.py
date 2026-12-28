import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manager as m
from test_sites import Panel

class Console(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.panel = Panel(Path(work.name))
        self.panel.store = Path(work.name)
        self.panel.domains = lambda r: [{"name": "disk.example.com", "port": 80}]
        self.rec = dict(domain="disk.example.com", site_id=3, linked=True, port=5580, mode="running")
        self.path = self.panel.vhost / "disk.example.com.conf"
        self.orig = """server
{
    server_name disk.example.com;
    root /not-the-application;
    location ^~ / {
        proxy_pass http://127.0.0.1:5580;
    }
}
"""
        self.path.write_text(self.orig)

    def call(self, op, **options):
        return m.website_edit(self.panel, self.rec, op, dict({"digest":m.config_digest(self.path.read_text())}, **options))

    def test_backup_restore(self):
        self.assertEqual(self.call("web")["routes"][0]["port"],5580)
        self.call("routeEdit", source="/old", target="/new")
        info=self.call("web")
        self.assertEqual(info["rules"],{"/old":"/new"})
        with self.assertRaises(m.Problem):
            self.call("routeEdit",source="/new",target="/old")
        self.call("siteRestore",confirm=self.rec["domain"],backup=info["history"][0])
        self.assertEqual(self.orig,self.path.read_text())

    def test_safety(self):
        for target in ("https://other.invalid", "/x;return 200", "/../", "//other", "/test"):
            with self.assertRaises(m.Problem):
                self.call("routeEdit", source="/test", target=target)
        self.panel.fail_reload=1
        with self.assertRaises(m.Problem):
            self.call("routeEdit", source="/test", target="/")
        self.assertEqual(self.orig,self.path.read_text())
        self.path.write_text(self.orig.replace("5580","8080"))
        with self.assertRaises(m.Problem):
            self.call("web")

    def test_wrong_site(self):
        self.path.write_text(self.orig.replace("disk.example.com","other.example.com"))
        with self.assertRaises(m.Problem):
            self.call("web")
        self.path.write_text(self.orig+self.orig)
        with self.assertRaises(m.Problem):
            self.call("routeEdit",source="/test",target="/")

    def test_proxy_path(self):
        self.call("proxyPath", index=0, target="/api/")
        info = self.call("web")
        self.assertEqual(info["routes"][0]["uri"], "/api/")
        for bad in ("http://other", "/..", "/a;include", "//"):
            with self.assertRaises(m.Problem):
                self.call("proxyPath", index=0, target=bad)
        self.call("siteRestore", confirm=self.rec["domain"], backup=info["history"][0])
        self.assertEqual(self.orig, self.path.read_text())
