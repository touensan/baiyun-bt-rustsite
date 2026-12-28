"""Run under a private builder workspace with the verified welcome binary in rustsite/."""
import fcntl
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch
import manager as m


def package(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name, value in entries:
            z.writestr(name, value)
    return data.getvalue()


class Panel(m.Baota):
    def __init__(self, base):
        self.vhost = base / "nginx"
        self.vhost.mkdir()
        self.webroot = base / "wwwroot"
        self.webroot.mkdir()
        self.public = Mock()
        self.public.M.return_value.where.return_value.count.return_value = 1
        self.fail_reload = 0

    def platform(self):
        return {"panel": "13.0.0", "nginx": True, "systemd": True, "sample": True, "arch": "x86_64"}

    def preflight(self, domain):
        m.require(not (self.webroot / domain).exists(), "域名已存在")

    def create(self, domain):
        self.preflight(domain)
        (self.webroot / domain).mkdir()
        ex = self.vhost / "extension" / domain
        ex.mkdir(parents=True)
        (self.vhost / (domain + ".conf")).write_text("    include %s/*.conf;\n" % ex)
        return 12

    def reload(self):
        if self.fail_reload:
            self.fail_reload -= 1
            raise m.Problem("模拟 Nginx 配置不合法")


class Process:
    def __init__(self, directory):
        self.key = directory.name
        self.active = None
        self.enabled = False
        self.fail_health = 0

    def check(self):
        pass

    def status(self):
        return {"ActiveState": "active" if self.active else "inactive",
                "UnitFileState": "enabled" if self.enabled else "disabled"}

    def logs(self):
        return "value: test-private-value\nAuthorization: Bearer abcsecret"

    def start(self, release):
        self.active = release

    def healthy(self, domain, release):
        if self.fail_health:
            self.fail_health -= 1
            raise m.Problem("未就绪")

    def enable(self):
        self.enabled = True

    def stop(self, remove=False):
        self.active = None
        self.enabled = False


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.getcwd())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.panel = Panel(self.base)
        self.processes = {}
        self.manager = m.Manager(self.panel, self.base / "state",
                                 lambda d: self.processes.setdefault(d.name, Process(d)))
        self.domain = "hello.example.com"
        self.site = self.base / "state" / m.key_for(self.domain)
        self.route = self.panel.vhost / "extension" / self.domain / "rustsite.conf"

    def call(self, operation, **options):
        request = {"domain": self.domain, "op": operation}
        if (self.site / "record.json").exists():
            request["revision"] = self.record()["revision"]
        return self.manager.dispatch(dict(request, **options))

    def record(self):
        return json.loads((self.site / "record.json").read_text())

    def upload(self, data):
        params = dict(op="upload", size=len(data), offset=0)
        for i in range(0, len(data), m.CHUNK):
            params.update(self.manager.dispatch(params, io.BytesIO(data[i:i+m.CHUNK])))
        return {"ticket": params["ticket"], "size": len(data)}

    def test_create_update_settings_rollback_and_lifecycle(self):
        self.call("create", sample=True)
        process = self.processes[self.site.name]
        self.assertTrue(process.enabled)
        first = self.record()
        self.assertIn("proxy_pass http://127.0.0.1:%s;" % first["current"]["port"], self.route.read_text())
        data = package([("app/run", m.SAMPLE.read_bytes()), ("app/assets/a.js", "1"),
                        ("app/rustsite.json", '{"entry":"run","version":"2.0","health":"/health","args":["--port={port}"]}')])
        self.call("publish", **self.upload(data))
        self.assertEqual(self.record()["current"]["entry"], "app/run")
        self.call("settings", env={"APP_PASSWORD": "test-private-value"})
        current = self.record()["current"]
        self.assertEqual(current["version"], "2.0")
        self.assertEqual(current["health"], "/health")
        self.assertNotIn("test-private-value", str(self.call("overview")))
        self.assertNotIn("test-private-value", str(self.call("logs")))
        self.assertNotIn("abcsecret", str(self.call("logs")))
        self.assertNotIn("test-private-value", m.service(self.site.name, self.site, current))
        self.assertEqual((self.site / "record.json").stat().st_mode & 0o777, 0o600)
        self.call("rollback")
        self.assertEqual(self.record()["current"], first["current"])
        self.assertNotIn("APP_PASSWORD", process.active["env"])
        self.call("stop")
        self.assertIn("503", self.route.read_text())
        self.assertFalse(process.enabled)
        self.call("start")
        self.assertTrue(process.enabled)
        with self.assertRaises(m.Problem):
            self.call("detach", confirm="wrong")
        self.call("detach", confirm=self.domain)
        self.assertFalse(self.route.exists())
        self.assertTrue((self.panel.webroot / self.domain).is_dir())
        self.call("restore")
        self.assertTrue(self.route.exists())
        self.call("publish", **self.upload(m.SAMPLE.read_bytes()))
        self.assertEqual(len(list((self.site/"releases").iterdir())), 2)

    def test_failure_after_health_or_reload_restores_service_and_proxy(self):
        self.call("create", sample=True)
        before = self.route.read_bytes(), self.record()
        process = self.processes[self.site.name]
        process.fail_health = 1
        with self.assertRaisesRegex(m.Problem, "已恢复"):
            self.call("publish", sample=True)
        self.panel.fail_reload = 1
        with self.assertRaisesRegex(m.Problem, "已恢复"):
            self.call("settings", port=m.choose_port(0, {before[1]["current"]["port"]}))
        self.assertEqual(before, (self.route.read_bytes(), self.record()))
        self.assertEqual(process.active, before[1]["current"])
        self.assertEqual(len(list((self.site/"releases").iterdir())), 1)
        process.fail_health = 2
        with self.assertRaisesRegex(m.Problem, "恢复管理"):
            self.call("restart")
        self.assertTrue(self.call("overview")["sites"][0]["pending"])
        self.call("recover")
        self.assertFalse(self.call("overview")["sites"][0]["pending"])

    def test_partial_create_can_retry_without_deleting_bt_site(self):
        self.panel.fail_reload = 1
        with self.assertRaisesRegex(m.Problem, "保留新建"):
            self.call("create", sample=True)
        self.assertEqual(self.record()["mode"], "detached")
        self.call("restore")
        self.assertTrue(self.route.exists())

    def test_fresh_failure_and_invalid_arguments(self):
        with self.assertRaises(m.Problem):
            self.call("create", sample=True, env={"LD_PRELOAD": "/lib/something.so"})
        for value in ("bad", "../bad.test", "*.a.test", "abc.com:12", "site.test\ncmd", "http://a.test"):
            with self.assertRaises(m.Problem):
                self.call("create", domain=value, sample=True)
        self.processes[self.site.name].fail_health = 1
        with self.assertRaises(m.Problem):
            self.call("create", sample=True)
        self.assertFalse((self.panel.webroot / self.domain).exists())
        self.assertFalse(self.processes[self.site.name].active)
        with self.assertRaises(m.Problem):
            self.call("create", sample=True, port=80)
        with self.assertRaises(m.Problem):
            self.call("create", sample=True, health="/\r\nHost: site.test")
        self.assertFalse(self.call("overview")["sites"])

    def test_conflicts(self):
        self.call("create", sample=True)
        port = self.record()["current"]["port"]
        with self.assertRaises(m.Problem):
            self.call("create", sample=True, domain="second.test", port=port)
        with self.assertRaises(m.Problem):
            self.call("stop", revision="obsolete")
        with (self.manager.root / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(m.Problem):
                self.call("stop")
        self.route.write_text("# existing proxy")
        with self.assertRaises(m.Problem):
            self.call("restart")
        self.assertEqual(self.route.read_text(), "# existing proxy")

    def test_zip_and_binary_rejections(self):
        link = zipfile.ZipInfo("shortcut")
        link.external_attr = 0o120777 << 16
        entries = [("../escape", "bad"), ("/tmp/test", "bad"), ("a\\b", "bad"), (".env", "bad"),
                   (link, "../escape"), ("Cargo.toml", "bad"), ("key.pem", "bad"), ("a.db", "bad")]
        binary = bytearray(m.SAMPLE.read_bytes())
        binary[18] = 183
        invalid = [package([entry]) for entry in entries] + [bytes(binary), b"MZinvalid",
            package([("server", m.SAMPLE.read_bytes()), ("rustsite.json", '{"entry":"server","args":[";test"]}')])]
        for item in invalid:
            with self.assertRaises(m.Problem):
                self.call("create", **self.upload(item))
        self.assertFalse(self.call("overview")["sites"])
        self.assertFalse(list((self.site/"releases").iterdir()))

    def test_chunks_and_environment(self):
        data = m.SAMPLE.read_bytes() + bytes(3 * m.MIB)
        self.call("create", **self.upload(data))
        self.assertFalse(list((self.manager.root / "uploads").iterdir()))
        self.call("settings", env={"APP_VALUE": 'mysql://host/word "$%\\'})
        self.assertIn(r'APP_VALUE="mysql://host/word \"$%\\"',
                      m.environment(self.site.name, self.record()["current"]))
        with self.assertRaises(m.Problem):
            self.manager.dispatch(dict(op="upload", size=2, offset=1, ticket="../"), io.BytesIO(b"x"))

    def test_native_addsite_arguments_and_duplicate_checks(self):
        panel = m.Baota(self.panel.public)
        panel.vhost, panel.webroot = self.panel.vhost, self.panel.webroot
        with self.assertRaises(m.Problem):
            panel.preflight(self.domain)
        panel.public.M.return_value.where.return_value.count.return_value = 0
        panel.public.to_dict_obj.side_effect = lambda value: value
        mock = Mock()
        add = mock.panelSite.return_value.AddSite
        add.return_value = {"siteStatus": True, "siteId": 81}
        with patch.dict("sys.modules", {"panelSite": mock}), patch.object(m, "run"):
            self.assertEqual(panel.create(self.domain), 81)
        args, kwargs = add.call_args
        self.assertEqual((args[0]["version"], args[0]["sql"], args[0]["ftp"]), ("00", "false", "false"))
        self.assertEqual(kwargs["multiple"], 1)


if __name__ == "__main__":
    unittest.main()
