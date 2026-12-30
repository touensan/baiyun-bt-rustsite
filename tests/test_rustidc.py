"""Install only the embedded release into a temporary panel. Never touch a real site."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import manager as m
from test_sites import Panel, Process


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.panel = Panel(self.base)
        self.process = Process(self.base / m.key_for("idc.example.com"))
        self.app = m.Manager(self.panel, self.base / "state", lambda _: self.process)
        self.db = self.panel.public.get_mysql_obj_by_sid.return_value
        self.db.query.side_effect = lambda sql: [["8.4.13", 3306, "InnoDB", str(self.base)]] if "VERSION" in sql else [[0]]
        self.panel.public.to_dict_obj.side_effect = lambda d: d
        self.creator = Mock()
        self.creator.database.return_value.AddDatabase.return_value = {"status": True}
        plugin = patch.dict(sys.modules, database=self.creator)
        plugin.start()
        self.addCleanup(plugin.stop)
        self.domain = "idc.example.com"
        self.params = dict(op="rustidcInstall", domain=self.domain, email="a@example.com",
                           adminPassword="local-test-credential", consent=True)

    def test_isolated_boot_and_https_resume(self):
        phases = []
        self.process.start = lambda r: phases.append(r["env"].copy())
        out = self.app.dispatch(self.params)
        self.assertEqual(len(phases), 2)
        self.assertEqual(phases[0]["RUSTIDC_ADMIN_PASSWORD"], self.params["adminPassword"])
        record = next(self.app.records())
        final = record["current"]["env"]
        self.assertEqual(len(final), 4)
        self.assertEqual(phases[1], final)
        self.assertEqual(final["RUSTIDC_ORIGIN"], "https://" + self.domain)
        args = self.creator.database.return_value.AddDatabase.call_args[0][0]
        self.assertEqual(args["address"], "127.0.0.1")
        self.assertEqual(args["codeing"], "utf8mb4")
        self.assertEqual(args["password"], final["RUSTIDC_DB_PASSWORD"])
        folder = self.app.root / self.process.key
        self.assertNotIn("RUSTIDC_ADMIN", (folder / "environment").read_text())
        self.assertNotIn(self.params["adminPassword"], json.dumps(record))
        self.assertNotIn(args["password"], json.dumps(out))
        self.assertIn("return 403", self.panel.check(self.domain, 12, self.process.key).read_text())
        with self.assertRaises(m.Problem):
            self.app.dispatch(self.params)
        ssl = dict(op="rustidcHttps", domain=self.domain, consent=True, confirm=self.domain, revision=out["revision"])
        for bad in (dict(revision="wrong"), dict(consent=False), dict(confirm="other.example.com")):
            with self.assertRaises(m.Problem):
                self.app.dispatch(dict(ssl, **bad))
        state = dict(domains=[{"name": self.domain}], enabled=False, forced=False, valid=False, covered=[])
        self.panel.web_info = lambda _: state.copy()
        calls = []

        def action(record, op, options):
            calls.append(op)
            if len(calls) == 1:
                raise m.Problem("模拟证书申请失败")
            if op == "issue":
                self.assertEqual(options["domains"], [self.domain])
                state.update(enabled=True, valid=True, covered=[self.domain])
            elif op == "https":
                state.update(forced=True)
        self.panel.website_action = action
        with self.assertRaises(m.Problem):
            self.app.dispatch(ssl)
        self.assertEqual(next(self.app.records()), record)
        self.assertTrue(self.app.dispatch(ssl)["https"])
        self.assertTrue(self.app.dispatch(ssl)["https"])
        self.assertEqual(calls, ["issue", "issue", "https"])
        self.creator.database.return_value.AddDatabase.assert_called_once()

    def test_refuse_before_write(self):
        for bad in (dict(adminPassword="short"), dict(consent=False), dict(email="broken"),
                    dict(domain="https://domain.invalid"), dict(env={}), dict(sourceDir="/tmp")):
            with self.assertRaises(m.Problem):
                self.app.dispatch(dict(self.params, **bad))
        with patch.object(m, "IDC_SHA256", "0" * 64):
            with self.assertRaises(m.Problem):
                self.app.dispatch(self.params)
        for version in ("10.11.3-MariaDB", "5.6.1", "5.7.30", "9.0.1"):
            self.db.query.side_effect = lambda _: [[version, 3306, "InnoDB", str(self.base)]]
            with self.assertRaises(m.Problem):
                self.app.dispatch(self.params)
        self.db.query.side_effect = lambda sql: [["8.0.46", 3306, "InnoDB", str(self.base)]] if "VERSION" in sql else [[1]]
        with self.assertRaises(m.Problem):
            self.app.dispatch(self.params)
        (self.panel.webroot / self.domain).mkdir()
        with self.assertRaisesRegex(m.Problem, "域名已存在"):
            self.app.dispatch(self.params)
        self.creator.database.return_value.AddDatabase.assert_not_called()
        self.assertFalse(list(self.app.records()))

    def test_failure_retains_database_and_discards_admin(self):
        self.process.fail_health = 1
        with self.assertRaisesRegex(m.Problem, "已保留本次数据库"):
            self.app.dispatch(self.params)
        self.assertFalse(list(self.app.records()))
        self.assertFalse(self.process.active)
        self.assertNotIn("RUSTIDC_ADMIN", (self.app.root / self.process.key / "environment").read_text())
        self.assertFalse((self.panel.webroot / self.domain).exists())
        self.creator.database.return_value.DeleteDatabase.assert_not_called()


if __name__ == "__main__":
    unittest.main()
