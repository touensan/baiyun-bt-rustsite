"""Pass multipart forms through Flask using the panel interpreter, without installing a plugin."""
import io
import json
import time
import sys
import types
from pathlib import Path
from unittest.mock import patch, Mock

from flask import Flask, session, g
import rustsite_main as entry


def check():
    app = Flask("entry_contract")
    app.secret_key = __import__("os").urandom(24)
    entry.PLUGIN = Path(entry.__file__).parent
    public = types.SimpleNamespace(get_csrf_sess_html_token_value=lambda: "test-csrf")
    plugin = entry.rustsite_main()
    assert plugin._check() is False
    url = "/plugin?action=a&name=rustsite&s=manage"

    def call(uid=1, path=url, method="POST", csrf="test-csrf", login=True, data=b'{"op":"overview"}'):
        with app.test_request_context(path, method=method, headers={"x-http-token": csrf}, data={
            "options": (io.BytesIO(data), "options.json"), "chunk": (io.BytesIO(b"part"), "part.bin")
        }):
            session.update(uid=uid, login=login)
            return plugin.manage(None)
    with patch.dict(sys.modules, {"public": public}):
        for kw in (dict(uid=2), dict(method="GET"), dict(csrf=""), dict(csrf="invalid"),
                   dict(login=False), dict(path="/rustsite/manage.json"), dict(data=b"{")):
            assert call(**kw)["status"] is False
        # Run through the actual dynamic module loader, replacing only the dispatch target.
        original = entry.importlib.util.module_from_spec
        def load(spec):
            module = original(spec)
            if spec.name == "rustsite_quick":
                return module
            exec_module = spec.loader.exec_module
            def wrapped(obj):
                exec_module(obj)
                def dispatch(self, args, chunk):
                    if chunk:
                        assert chunk.read() == b"part"
                    return {"validated": True, "fields": args}
                obj.Manager.dispatch = dispatch
            spec.loader.exec_module = wrapped
            return module
        with patch.object(entry.importlib.util, "module_from_spec", load):
            result = call()
            assert result["status"] and result["data"]["validated"]
            def native(fields, verified=True, tip=True, age=0, file=True, duplicate=False):
                data = {"request_time": str(int(time.time()) - age), "request_token": "fixture"}
                raw = json.dumps(fields)
                if file:
                    data["options"] = (io.BytesIO(raw.encode()), "options.json")
                    data["chunk"] = (io.BytesIO(b"part"), "part.bin")
                    if duplicate:
                        data["options"] = [data["options"], raw]
                else:
                    data["options"] = raw
                with app.test_request_context(url, method="POST", data=data):
                    g.api_request = verified
                    session["api_request_tip"] = tip
                    return plugin.manage(None)
            for op in ("overview buildStatus browse inspect discover takeover unlink web upload uploadLimits uploadStatus uploadCancel importPackage create publish "
                       "settings rollback start restart stop detach restore logs probe recover bind unbind "
                       "https issue sslGet sslSave sslClose sslCerts sslDeploy sslRenew siteBackup siteRestore "
                       "siteMeta routeEdit proxyPath serviceSettings serviceBoot switchRelease expose").split():
                fields = {"op": op, "boot": False, "port": 0, "features": ["tls"]}
                for file in (True, False):
                    assert native(fields, file=file)["data"]["fields"] == fields
            for kw in (dict(verified=False), dict(tip=False), dict(age=600), dict(age=-600), dict(duplicate=True)):
                assert not native({"op": "start"}, **kw)["status"]
            assert not native({"op": "appInstall", "inputs": {"PASS": "test"}}, file=False)["status"]
            assert native({"op": "appInstall", "inputs": {"PASS": "test"}})["status"]
            assert not native({"op": "settings", "env": {"A": "test"}}, file=False)["status"]
            assert not native({"op": "sslSave", "key": "-----BEGIN PRIVATE KEY-----"}, file=False)["status"]
            assert not native({"op": "logs", "text": "a" * 131072})["status"]
            assert not native([])["status"]
            assert not call(path=url+"&s=other")["status"]
    print("PASS 44 native API operations, form and multipart, rejected invalid contexts")
    print("PASS Flask administrator, login, POST, CSRF, routing and multipart contracts")


if __name__ == "__main__":
    check()
