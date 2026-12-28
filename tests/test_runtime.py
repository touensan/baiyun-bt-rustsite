"""Builder-only. No panel database, global unit files, permanent services or public ports."""
import configparser
import http.client
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
import manager as m
from test_sites import Panel


class TemporaryService(m.System):
    """Apply the exact per-site sandbox with transient units. Skip persistent state and boot targets."""
    def check(self):
        pass

    def start(self, release):
        self.stop()
        unit = m.service(self.key, self.directory, release)
        file = self.directory / self.name
        m.write(file, unit)
        m.write(self.directory / "environment", m.environment(self.key, release))
        validated = subprocess.run(["systemd-analyze", "verify", str(file)], capture_output=True, text=True)
        assert not validated.returncode, [s for s in validated.stderr.splitlines() if self.key in s]
        props = configparser.ConfigParser(interpolation=None)
        props.optionxform = str
        props.read_string(unit)
        cmd = ["systemd-run", "--quiet", "--collect", "--unit=" + self.key]
        for k, v in props["Service"].items():
            if k not in ("StateDirectory", "StateDirectoryMode", "ExecStart"):
                cmd.append("--property=" + k + "=" + v)
        cmd.extend(["--"] + props["Service"]["ExecStart"].split())
        m.run(*cmd)
        self.owned = True

    def stop(self, remove=False):
        if getattr(self, "owned", False):
            m.run("systemctl", "stop", self.name, check=False)
            self.owned = False

    def enable(self):
        pass


class Proxy(Panel):
    def __init__(self, base):
        super().__init__(base)
        self.base = base
        self.nginx = None
        self.bad_config = False

    def create(self, domain):
        number = super().create(domain)
        self.port = m.choose_port(0, set())
        file = self.vhost / (domain + ".conf")
        file.write_text("""server {
    listen 127.0.0.1:%s;
    server_name %s;
%s
    location ~ /.well-known { return 200 "validation"; }
    location ~ .*\\.(js|css)$ { return 418; }
}
""" % (self.port, domain, file.read_text()))
        (self.base / "test.conf").write_text("""
worker_processes 1;
pid test.pid;
error_log error.log notice;
events { worker_connections 128; }
http {
    lua_package_path "/www/server/nginx/lib/lua/?.lua;;";
    access_log off;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    include nginx/*.conf;
}
""")
        self.args = [str(m.NGINX), "-p", str(self.base)+"/", "-c", "test.conf", "-e", str(self.base / "error.log")]
        return number

    def reload(self):
        if self.bad_config:
            self.bad_config = False
            target = next(self.vhost.glob("extension/*/rustsite.conf"))
            target.write_bytes(target.read_bytes() + b"\ninvalid_test_directive;\n")
        m.run(*self.args, "-t")
        if not self.nginx:
            self.nginx = subprocess.Popen(self.args + ["-g", "daemon off;"])
        else:
            m.run(*self.args, "-s", "reload")

    def close(self):
        if self.nginx:
            self.nginx.terminate()
            self.nginx.wait(timeout=5)


def verify(base):
    domain = "test-" + secrets.token_hex(8) + ".invalid"
    panel = Proxy(base)
    workspace = base / "state"
    service = TemporaryService(workspace / m.key_for(domain))
    assert service.status().get("UnitFileState", "") == ""
    manager = m.Manager(panel, workspace, lambda d: service)
    def action(op, **options):
        record = next(manager.records(), {})
        return manager.dispatch(dict(op=op, domain=domain, revision=record.get("revision"), **options))
    def expect(path, code):
        for _ in range(50):
            status = m.http_status(domain, panel.port, path)
            if status == code:
                return
            time.sleep(.1)
        raise AssertionError((path, status, code))
    try:
        action("create", sample=True)
        expect("/", 200)
        expect("/health", 200)
        expect("/asset.js", 404)  # upstream, not the static fallback
        expect("/.well-known/acme-challenge/demo", 200)
        assert action("probe")["healthy"]
        print("PASS actual Rust, systemd dynamic UID, proxy, JS and ACME paths", flush=True)
        previous = next(manager.records())
        panel.bad_config = True
        try:
            action("settings", port=m.choose_port(0, {previous["current"]["port"]}))
        except m.Problem as error:
            assert "已恢复原文件" in str(error), error
        else:
            raise AssertionError("incorrectly accepted broken Nginx configuration")
        assert next(manager.records()) == previous
        expect("/", 200)
        print("PASS rejected real invalid Nginx config and restored old route", flush=True)
        try:
            action("publish", sample=True, health="/unhealthy")
        except m.Problem as error:
            assert "404" in str(error) and "已恢复" in str(error), error
        else:
            raise AssertionError("incorrectly accepted unhealthy release")
        assert next(manager.records()) == previous
        expect("/", 200)
        print("PASS HTTP 404 release health failure, previous service recovered", flush=True)
        action("stop")
        expect("/", 503)
        action("start")
        expect("/", 200)
        action("detach", confirm=domain)
        assert not (panel.vhost/"extension"/domain/"rustsite.conf").exists()
        print("PASS stop 503, start 200, detach, no persistent unit", flush=True)
    finally:
        panel.close()
        service.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=os.getcwd()) as temp:
        verify(Path(temp))
