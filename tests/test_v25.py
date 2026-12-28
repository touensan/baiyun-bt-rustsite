"""Unit tests for RustSite 2.5.0: multi-domain bindings, full SSL management, and auto-discover/takeover."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import manager as m
from test_sites import Panel


def self_signed_pem(work, cn="disk.example.com"):
    key = work / "test.key"
    cert = work / "test.pem"
    m.run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
          "-keyout", str(key), "-out", str(cert), "-days", "30",
          "-subj", "/CN=" + cn, "-addext", "subjectAltName=DNS:" + cn + ",DNS:*." + cn)
    return key.read_text("utf8"), cert.read_text("utf8")


class V25DomainAndSslTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.panel = Panel(self.base)
        self.panel.store = self.base
        self.panel.public.to_dict_obj.side_effect = lambda d: type("Args", (), d)()
        self.doms = [{"name": "disk.example.com", "port": 80}]
        self.panel.domains = lambda r: list(self.doms)
        self.rec = dict(domain="disk.example.com", site_id=7, linked=True, port=5580, mode="running")
        self.conf = self.panel.vhost / "disk.example.com.conf"
        self.cert_dir = self.panel.vhost.parent / "cert" / "disk.example.com"
        self.cert_dir.mkdir(parents=True)
        self.orig_http = """server
{
    listen 80;
    server_name disk.example.com;
    #error_page 404/404.html;
    location ^~ / {
        proxy_pass http://127.0.0.1:5580;
    }
}
"""
        self.orig_ssl = """server
{
    listen 80;
    listen 443 ssl http2;
    server_name disk.example.com;
    ssl_certificate %s/fullchain.pem;
    ssl_certificate_key %s/privkey.pem;
    location ^~ / {
        proxy_pass http://127.0.0.1:5580;
    }
}
""" % (self.cert_dir, self.cert_dir)
        self.conf.write_text(self.orig_http)

    def digest(self):
        return m.config_digest(self.conf.read_text())

    def test_normalize_binding_and_cert_covers(self):
        self.assertEqual(m.normalize_binding("app.example.com"), ("app.example.com", 80))
        self.assertEqual(m.normalize_binding("*.example.com"), ("*.example.com", 80))
        self.assertEqual(m.normalize_binding("app.example.com:8080"), ("app.example.com", 8080))
        self.assertEqual(m.normalize_binding("*.example.com:9001"), ("*.example.com", 9001))
        for bad in ("", "http://a.com", "a.com:443", "a.com:8888", "a.com:0", "a.com:70000",
                    "a.com:abc", "*.*.example.com", "a.com/path"):
            with self.assertRaises(m.Problem):
                m.normalize_binding(bad)
        sans = {"*.example.org", "example.org", "exact.test"}
        self.assertTrue(m.cert_covers("pan.example.org", sans))
        self.assertTrue(m.cert_covers("example.org", sans))
        self.assertTrue(m.cert_covers("*.example.org", sans))
        self.assertFalse(m.cert_covers("a.b.example.org", sans))
        self.assertFalse(m.cert_covers("other.test", sans))

    def test_wildcard_and_custom_port_bind_unbind(self):
        api = Mock()
        def table(name):
            tbl = Mock()
            tbl.where.return_value.count.return_value = 1 if name == "sites" else 0
            return tbl
        self.panel.public.M.side_effect = table
        def fake_add(args):
            host, _, p = args.domain.partition(":")
            self.doms.append({"name": host, "port": int(p or args.port)})
        def fake_del(args):
            self.doms = [d for d in self.doms if not (d["name"] == args.domain and d["port"] == int(args.port))]
        api.panelSite.return_value.AddDomain.side_effect = fake_add
        api.panelSite.return_value.DelDomain.side_effect = fake_del
        with patch.dict(sys.modules, panelSite=api):
            m.website_edit(self.panel, self.rec, "bind", {"alias": "*.example.com", "digest": self.digest()})
            self.assertIn({"name": "*.example.com", "port": 80}, self.doms)
            m.website_edit(self.panel, self.rec, "bind", {"alias": "api.example.com:8080", "digest": self.digest()})
            self.assertIn({"name": "api.example.com", "port": 8080}, self.doms)
            m.website_edit(self.panel, self.rec, "unbind", {"alias": "api.example.com", "port": 8080,
                                                            "confirm": "api.example.com", "digest": self.digest()})
            self.assertNotIn({"name": "api.example.com", "port": 8080}, self.doms)

    def test_ssl_get_save_close_and_complex_cert_update(self):
        key_pem, cert_pem = self_signed_pem(self.base, "disk.example.com")
        api = Mock()
        def fake_set_ssl(params):
            (self.cert_dir / "privkey.pem").write_text(params.key)
            (self.cert_dir / "fullchain.pem").write_text(params.csr)
            self.conf.write_text(self.orig_ssl)
            return {"status": True}
        def fake_close_ssl(args):
            self.conf.write_text(self.orig_http)
            return {"status": True}
        api.panelSite.return_value.SetSSL.side_effect = fake_set_ssl
        api.panelSite.return_value.CloseSSLConf.side_effect = fake_close_ssl
        with patch.dict(sys.modules, panelSite=api):
            msg = m.website_edit(self.panel, self.rec, "sslSave", {
                "key": key_pem, "csr": cert_pem, "confirm": "disk.example.com", "digest": self.digest()})
            self.assertIn("生效", msg)
            sg = m.website_edit(self.panel, self.rec, "sslGet", {})
            self.assertTrue(sg["enabled"])
            self.assertTrue(sg["valid"])
            self.assertTrue(sg["certOwned"])
            self.assertIn("BEGIN PRIVATE KEY", sg["key"])
            self.assertIn("BEGIN CERTIFICATE", sg["csr"])
            self.assertIn("disk.example.com", sg["covered"])
            # Close SSL works on single-server config
            msg_close = m.website_edit(self.panel, self.rec, "sslClose", {
                "confirm": "disk.example.com", "digest": self.digest()})
            self.assertIn("已关闭", msg_close)
            self.assertFalse(m.website_edit(self.panel, self.rec, "sslGet", {})["enabled"])
            # Complex multi-server config: can update owned cert files, cannot closeSsl
            self.conf.write_text(self.orig_ssl + "\n" + self.orig_ssl)
            (self.cert_dir / "privkey.pem").write_text(key_pem)
            (self.cert_dir / "fullchain.pem").write_text(cert_pem)
            sg2 = m.website_edit(self.panel, self.rec, "sslGet", {})
            self.assertTrue(sg2["canModifyCert"])
            self.assertFalse(sg2["canClose"])
            key2, cert2 = self_signed_pem(self.base / "k2" if (self.base / "k2").mkdir() is None else self.base, "disk.example.com")
            with self.assertRaises(m.Problem):
                m.website_edit(self.panel, self.rec, "sslSave", {
                    "key": key_pem, "csr": cert2, "confirm": "disk.example.com", "digest": self.digest()})
            msg2 = m.website_edit(self.panel, self.rec, "sslSave", {
                "key": key2, "csr": cert2, "confirm": "disk.example.com", "digest": self.digest()})
            self.assertIn("更新", msg2)
            with self.assertRaises(m.Problem):
                m.website_edit(self.panel, self.rec, "sslClose", {
                    "confirm": "disk.example.com", "digest": self.digest()})

    def test_ssl_vault_list_deploy_and_renew_never_leak_keys(self):
        key_pem, cert_pem = self_signed_pem(self.base, "disk.example.com")
        api, pssl, acme = Mock(), Mock(), Mock()
        pssl.panelSSL.return_value.get_cert_list.return_value = [
            {"hash": "a" * 32, "subject": "other.com", "dns": ["other.com"], "not_after": "2027-06-01", "endtime": 150, "info": {"issuer": "R11", "issuer_O": "Let's Encrypt"}},
            {"hash": "b" * 32, "subject": "example.com", "dns": ["*.example.com", "example.com"], "not_after": "2027-05-01", "endtime": 120, "info": {"issuer": "YE1", "issuer_O": "Let's Encrypt"}},
            {"hash": "c" * 32, "subject": "expired.example.com", "dns": ["disk.example.com"], "not_after": "2020-01-01", "endtime": -100, "info": {"issuer": "R3", "issuer_O": "Let's Encrypt"}},
        ]
        pssl.panelSSL.return_value.GetCert.return_value = {"privkey": key_pem, "fullchain": cert_pem}
        def fake_set_ssl(params):
            (self.cert_dir / "privkey.pem").write_text(params.key)
            (self.cert_dir / "fullchain.pem").write_text(params.csr)
            self.conf.write_text(self.orig_ssl)
            return {"status": True}
        api.panelSite.return_value.SetSSL.side_effect = fake_set_ssl
        acme.acme_v2.return_value.get_order_list.return_value = [
            {"index": "d" * 32, "status": "valid", "domains": ["disk.example.com"], "auth_type": "http", "endtime": 30},
        ]
        acme.acme_v2.return_value.renew_cert.return_value = {"status": True, "private_key": key_pem, "cert": cert_pem, "root": ""}
        with patch.dict(sys.modules, panelSite=api, panelSSL=pssl, acme_v2=acme):
            vault = m.website_edit(self.panel, self.rec, "sslCerts", {})
            # Valid matching cert must be sorted first!
            self.assertEqual(vault["certs"][0]["hash"], "b" * 32)
            self.assertTrue(vault["certs"][0]["matchesPrimary"])
            self.assertNotIn("PRIVATE KEY", json.dumps(vault))
            res_dep = m.website_edit(self.panel, self.rec, "sslDeploy", {
                "sslHash": "b" * 32, "confirm": "disk.example.com", "digest": self.digest()})
            self.assertNotIn("PRIVATE KEY", str(res_dep))
            res_ren = m.website_edit(self.panel, self.rec, "sslRenew", {
                "confirm": "disk.example.com", "digest": self.digest()})
            self.assertNotIn("PRIVATE KEY", str(res_ren))


class V25DiscoverAndTakeoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.panel = Panel(self.base)
        self.root = self.base / "state"
        self.root.mkdir(mode=0o700)
        self.manager = m.Manager(self.panel, self.root)

    def test_is_rust_elf(self):
        rust_bin = self.base / "app-rust"
        rust_bin.write_bytes(b"\x7fELF" + b"\x00" * 5000 + b"/rustc/abcdef/library/core/src/panicking.rs")
        c_bin = self.base / "app-c"
        c_bin.write_bytes(b"\x7fELF" + b"\x00" * 5000 + b"GCC: (Debian 12.2.0)")
        txt = self.base / "readme.txt"
        txt.write_bytes(b"/rustc/ not an elf" * 400)
        self.assertTrue(m.is_rust_elf(rust_bin))
        self.assertFalse(m.is_rust_elf(c_bin))
        self.assertFalse(m.is_rust_elf(txt))

    def test_takeover_and_unlink_without_stopping_service(self):
        fake_scan = {
            "items": [{
                "kind": "systemd", "service": "myrust", "unit": "myrust.service", "pid": 4321,
                "port": 9090, "entry": "/opt/myrust/live/myrust", "switch": True,
                "managed": "none", "takeoverable": True,
                "discoveredSites": [
                    {"name": "b.example.com", "id": 22, "domains": ["b.example.com"], "redirectOnly": False, "complex": False},
                    {"name": "a.example.com", "id": 11, "domains": ["a.example.com"], "redirectOnly": False, "complex": False},
                ],
            }],
            "scannedAt": 1700000000,
        }
        with patch.object(m, "discover_services", return_value=fake_scan):
            # Spoofed site not in discoveredSites must be rejected
            with self.assertRaises(m.Problem):
                self.manager.dispatch({"op": "takeover", "unit": "myrust.service", "sites": ["evil.example.com"]})
            res = self.manager.dispatch({
                "op": "takeover", "unit": "myrust.service",
                "sites": ["b.example.com", "a.example.com"], "primarySite": "a.example.com",
            })
            self.assertEqual(res["service"], "myrust")
            reg_path = self.root / "linked-services.json"
            self.assertEqual(stat.S_IMODE(reg_path.stat().st_mode), 0o600)
            reg = json.loads(reg_path.read_text("utf8"))
            self.assertEqual([s["name"] for s in reg["myrust"]["sites"]], ["a.example.com", "b.example.com"])
            self.assertTrue(reg["myrust"]["switch"])
        # Unlink removes entry without calling systemctl stop
        with patch.object(m.LinkedService, "snapshot", return_value=({"ActiveState": "active"}, True, "rev1")), \
             patch.object(m, "run") as run_mock:
            with self.assertRaises(m.Problem):
                self.manager.dispatch({"op": "unlink", "kind": "project", "domain": "myrust",
                                       "revision": "rev1", "confirm": "wrong"})
            out = self.manager.dispatch({"op": "unlink", "kind": "project", "domain": "myrust",
                                         "revision": "rev1", "confirm": "myrust"})
            self.assertIn("移出", out["message"])
            run_mock.assert_not_called()
            self.assertNotIn("myrust", json.loads((self.root / "linked-services.json").read_text("utf8")))


if __name__ == "__main__":
    unittest.main()


class V26UniversalRigorousTests(unittest.TestCase):
    def test_no_personal_or_custom_leaks_in_plugin_sources(self):
        plugin_dir = Path(m.__file__).parent
        forbidden = ("内部机房", "example.org", "private.invalid", "入口主域", "主域名", "推荐 · 匹配本站", "所属入口")
        for name in ("index.html", "manager.py", "cargo_job.py", "remote_cargo.py", "info.json", "rustsite_main.py"):
            text = (plugin_dir / name).read_text("utf8")
            for word in forbidden:
                self.assertNotIn(word, text, f"Found non-generic leak {word!r} in {name}")

    def test_remove_nginx_host_multi_server(self):
        conf = """server {
    listen 80;
    server_name a.example.com b.example.com;
    location / { proxy_pass http://127.0.0.1:5580; }
}
server {
    listen 443 ssl;
    server_name solo.example.com;
    location / { proxy_pass http://127.0.0.1:5580; }
}
"""
        # Removing one host from multi-host server_name preserves the block and sibling host
        out1 = m.remove_nginx_host(conf, "b.example.com")
        self.assertIn("server_name a.example.com;", out1)
        self.assertNotIn("b.example.com", out1)
        self.assertIn("solo.example.com", out1)
        # Removing sole host from one server block drops that block while keeping the other server block
        out2 = m.remove_nginx_host(out1, "solo.example.com")
        self.assertNotIn("solo.example.com", out2)
        self.assertIn("server_name a.example.com;", out2)
        # Removing the last remaining host returns None so caller triggers site-level unbind
        self.assertIsNone(m.remove_nginx_host(out2, "a.example.com"))

    def test_delete_last_domain_keeps_rust_service_running(self):
        from test_sites import Process
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        panel = Panel(base)
        states = {}
        mgr = m.Manager(panel, base / "state", lambda d: states.setdefault(d.name, Process(d)))
        domain = "sole.example.com"
        panel.domains = lambda r: [{"name": domain, "port": 80}]
        panel.public.to_dict_obj.side_effect = lambda d: type("Args", (), d)()
        mgr.dispatch({"op": "create", "kind": "website", "domain": domain, "sample": True})
        rec = next(mgr.records())
        proc = states[m.key_for(domain)]
        self.assertIsNotNone(proc.active)
        api = Mock()
        api.panelSite.return_value.DeleteSite.return_value = {"status": True}
        with patch.dict(sys.modules, panelSite=api):
            res = mgr.dispatch({
                "op": "unbind", "kind": "website", "domain": domain,
                "revision": rec["revision"], "alias": domain, "confirm": domain,
            })
        self.assertIn("继续运行", res["message"])
        # Rust process is STILL running! Site converted cleanly to domainless project!
        self.assertIsNotNone(proc.active)
        updated = next(mgr.records())
        self.assertEqual(updated["kind"], "project")
        self.assertIsNone(updated["site_id"])
        api.panelSite.return_value.DeleteSite.assert_called_once()
        # Project with dot in name remains fully manageable!
        ov = mgr.dispatch({"op": "overview"})
        self.assertEqual(ov["sites"][0]["domain"], domain)
        self.assertEqual(ov["sites"][0]["websites"], [])
        self.assertIn("Authorization=***", mgr.dispatch({"op": "logs", "kind": "project", "domain": domain})["text"])
