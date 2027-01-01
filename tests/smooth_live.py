"""Builder only. Stage beside manager.py, quick.py, test_sites.py, smooth_app and
legacy/{manager,quick}.py from e2e0830 in a private /tmp/claude-build.XXXXXXXX.
Run python3 -IB smooth_live.py [baseline legacy cycles ...] as root.
"""
import collections
import concurrent.futures
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import manager as m
from legacy import manager as old
from test_sites import Panel, package

UNITS = Path("/run/systemd/system")
DATA = bytes(range(256)) * 8192
SCRIPT = str(HERE / "smooth_live.py")


def digest():
    value = 0xcbf29ce484222325
    for byte in DATA:
        value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return ("%d %016x" % (len(DATA), value)).encode()


def log(*args):
    print(*args, flush=True)


def output(*cmd):
    return sp.check_output(cmd, text=True, timeout=30).strip()


def snapshot():
    return dict(units=output("systemctl", "list-units", "--all", "--plain", "--no-legend", "brs-*"),
                files=output("systemctl", "list-unit-files", "--no-legend", "brs-*"),
                masters=output("pgrep", "-f", "^nginx: master process").split(),
                failed=sorted(x.split()[0] for x in output("systemctl", "--failed", "--plain",
                                                            "--no-legend").splitlines()))


def isolate(module, root):
    module.ROOT, module.UNITS = root, UNITS
    run = module.run

    def runtime(*cmd, **kw):
        if cmd[0] == "systemctl" and cmd[1] in ("enable", "disable"):
            cmd = cmd[:2] + ("--runtime",) + cmd[2:]
        assert cmd[0] != module.NGINX or "-p" in cmd
        return run(*cmd, **kw)
    module.run = runtime


class Proxy(Panel):
    nginx = fault = conflict = None

    def __init__(self, base):
        super().__init__(base)
        self.base = base
        self.pidfile = base / "test.pid"
        self.port = m.choose_port(0, set())
        self.tls = m.choose_port(0, {self.port})
        self.args = [str(m.NGINX), "-p", str(base)+"/", "-c", "test.conf", "-e", str(base/"error.log")]

    def create(self, domain):
        number = super().create(domain)
        sp.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", "1", "-subj", "/CN="+domain, "-keyout", "key", "-out", "cert"],
               cwd=self.base, stderr=sp.PIPE, check=True)
        file = self.vhost / (domain + ".conf")
        file.write_text("""server {
    listen 127.0.0.1:%s;
    listen 127.0.0.1:%s ssl http2;
    ssl_certificate cert;
    ssl_certificate_key key;
    server_name %s;
%s
}
""" % (self.port, self.tls, domain, file.read_text()))
        (self.base / "test.conf").write_text("""
worker_processes 2;
pid test.pid;
error_log error.log notice;
events { worker_connections 512; }
http {
    lua_package_path "/www/server/nginx/lib/lua/?.lua;;";
    access_log off;
    client_max_body_size 4m;
    client_body_buffer_size 3m;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    include nginx/*.conf;
}
""")
        return number

    def reload(self):
        fault, self.fault = self.fault, None
        extra = self.vhost/"conflict.conf"
        if self.conflict:
            extra.unlink()
            self.conflict.close()
            self.conflict = None
        if fault == "reload":
            # -t succeeds. The master cannot bind this additional private listener.
            self.conflict = socket.socket()
            self.conflict.bind(("127.0.0.1", 0))
            self.conflict.listen()
            extra.write_text("server { listen 127.0.0.1:%d; }" % self.conflict.getsockname()[1])
        if fault == "config":
            with next(self.vhost.glob("extension/*/rustsite.conf")).open("a") as out:
                out.write("invalid_test_directive;\n")
        sp.run(self.args + ["-t"], check=True, timeout=10, stderr=sp.PIPE)
        if not self.nginx:
            self.nginx = sp.Popen(self.args + ["-g", "daemon off;"])
        else:
            assert int(self.pidfile.read_text()) == self.nginx.pid and Path("/proc", str(self.nginx.pid)).exists()
            sp.run(self.args + ["-s", "reload"], check=True, timeout=10)

    def close(self):
        if self.conflict:
            self.conflict.close()
        if self.nginx:
            self.nginx.terminate()
            self.nginx.wait(timeout=10)


class Manager(m.Manager):
    def start_drain(self, directory, retiring):
        name = m.drain_name(directory, retiring["token"])
        unit = name + ".service"
        assert unit == "brs-drain-" + directory.name[-16:] + "-" + retiring["token"][:8] + ".service"
        assert output("systemctl", "show", unit, "-p", "LoadState", "--value") == "not-found", unit
        self.units.append(unit)
        log("DRAIN_UNIT", directory.name, unit)
        m.run("systemd-run", "--quiet", "--collect", "--unit=" + name,
              sys.executable, "-IB", SCRIPT, "drain", self.root, directory.name, retiring["token"])


class Site:
    def __init__(self, base, case):
        self.base, self.case = base, case
        self.domain = "live-" + secrets.token_hex(10) + ".invalid"
        self.key = m.key_for(self.domain)
        self.names = [self.key, self.key+"-b"]
        self.root = base/"state"
        self.directory = self.root/self.key
        self.panel = Proxy(base)
        self.paths = [Path(parent)/name for parent in ("/run", "/var/lib", "/var/lib/private")
                      for name in self.names[:2]]
        self.units = [name+".service" for name in self.names]
        self.files = [p/unit for p in (UNITS, UNITS/"multi-user.target.wants") for unit in self.units]
        self.checksum = digest()
        self.target = None
        self.limit = 5 if case in ("limit", "buffer-limit") else 60 if case == "buffer" else 30
        for mod in (m, old):
            isolate(mod, self.root)
        self.manager = Manager(self.panel, self.root)
        self.manager.units = self.units
        if case in ("baseline", "legacy"):
            self.manager = old.Manager(self.panel, self.root)

    def guard(self):
        for unit in self.units:
            assert output("systemctl", "show", unit, "-p", "LoadState", "--value") == "not-found", unit
        assert not any(os.path.lexists(p) for p in self.files+self.paths)
        log("OWN", self.case, self.domain, self.units, self.base)

    def close(self):
        try:
            self.panel.close()
        finally:
            def ctl(*args):
                return sp.run(["systemctl", *args], capture_output=True, timeout=55)
            for unit in self.units[2:]:
                ctl("stop", unit)
            ctl("stop", *self.units[:2])
            for unit in self.units:
                assert output("systemctl", "show", unit, "-p", "ActiveState", "--value") in ("inactive", "failed")
                ctl("reset-failed", unit)
            for unit in self.units[:2]:
                if (UNITS/unit).exists():
                    ctl("disable", "--runtime", "--no-reload", unit)
                    (UNITS/unit).unlink()
            ctl("daemon-reload").check_returncode()
            for path in self.paths:
                if path.is_symlink():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path)
            assert not any(os.path.lexists(p) for p in self.files+self.paths)
            log("CLEAN", self.case, self.units)

    def record(self):
        return next(self.manager.records(), {})

    def call(self, op, **options):
        record = self.record()
        if record:
            options["revision"] = record["revision"]
        return self.manager.dispatch(dict(op=op, domain=self.domain, kind="website", **options))

    def publish(self, version, smooth=True, **options):
        app = dict(id="smooth-live", schema=1, name="Live")
        if smooth:
            app.update(minManager="3.3.0", update={"mode": "smooth", "from": "1.0.0", "drainSeconds": self.limit})
        meta = dict(entry="server", version=version+".0.0", args=[version], health="/health", app=app)
        data = package([("server", (HERE/"smooth_app").read_bytes()), ("rustsite.json", json.dumps(meta))])
        params = dict(op="upload", size=len(data), offset=0)
        for i in range(0, len(data), m.CHUNK):
            params.update(self.manager.dispatch(params, io.BytesIO(data[i:i+m.CHUNK])))
        if version == "1":
            options["enableHttps"] = False
        return self.call("appInstall" if version == "1" else "appUpdate", ticket=params["ticket"],
                         size=len(data), consent=True, fingerprint=hashlib.sha256(data).hexdigest(), **options)

    def request(self, path="/", tls=False, port=None):
        data = DATA if path == "/upload" else None
        if tls:
            cmd = ["/usr/bin/curl", "-q", "--noproxy", "*", "-ksS", "--http2", "--max-time", "15",
                   "-w", "%{http_code}:%{http_version}", "https://127.0.0.1:%d%s" % (self.panel.tls, path)]
            if data:
                cmd.extend(["--data-binary", "@-", "-H", "Expect:"])
            raw = sp.check_output(cmd, input=data, stderr=sp.PIPE, timeout=18)
            assert raw[-2:] == b":2", raw[-12:]
            code, body = int(raw[-5:-2]), raw[:-5]
        else:
            c = http.client.HTTPConnection("127.0.0.1", port or self.panel.port, timeout=15)
            try:
                c.request("POST" if data else "GET", path, data, {"Host": self.domain})
                r = c.getresponse()
                code, body = r.status, r.read()
            finally:
                c.close()
        if code != 200:
            return str(code)
        v = body[:1]
        expect = v + b" " + self.checksum if data else v * (491520 if path == "/slow" else 1)
        assert v in (b"1", b"2", b"3", b"4") and body == expect, (path, len(body), body[:32])
        return v.decode()

    @contextlib.contextmanager
    def load(self, label, interrupt=False):
        stop = threading.Event()
        counts = collections.Counter()
        lock = threading.Lock()
        errors = []

        def traffic(i):
            tls = i in (0, 2, 4, 5)
            path = "/slow" if i < 2 else "/upload" if i < 4 else "/"
            while not stop.is_set():
                target = self.target
                try:
                    result = self.request(path, tls)
                    if target and result != target:
                        result = "unexpected-"+result
                except Exception as e:
                    result = type(e).__name__
                    if len(errors) < 3:
                        errors.append(str(e)[:200])
                with lock:
                    counts[("h2" if tls else "http", path, result)] += 1
                stop.wait(.07 if tls else .025)

        threads = [threading.Thread(target=traffic, args=(i,)) for i in range(self.concurrency)]
        for t in threads:
            t.start()
        time.sleep(.45)
        try:
            yield
        finally:
            time.sleep(.4)
            stop.set()
            for t in threads:
                t.join()
            ok = sum(n for (_, _, v), n in counts.items() if v in ("1", "2", "3", "4"))
            bad = sum(counts.values()) - ok
            log("LOAD", self.case, label, ok, bad, {" ".join(k): v for k, v in counts.items()}, errors)
        assert all(any(k[:2] == (protocol, path) and k[2] in ("1", "2", "3", "4") for k in counts)
                   for protocol in ("http", "h2") for path in ("/", "/slow", "/upload")), counts
        assert ok and (bad == 0 if not interrupt else any(k[2] == "502" for k in counts)), counts

    def pid(self, slot):
        return m.System(self.directory, slot).status().get("MainPID", "0")

    def single(self, version):
        rec = self.record()
        assert not rec.get("retiring") and not (self.directory/"pending.json").exists()
        for slot in ("a", "b"):
            system = m.System(self.directory, slot)
            state = system.status()
            active = rec.get("slot", "a") == slot and rec["mode"] == "running"
            enabled = (UNITS/"multi-user.target.wants"/system.name).is_symlink()
            log("STATE", self.case, slot, state, enabled)
            assert enabled == active and (state.get("ActiveState") == "active" if active
                                          else state.get("ActiveState") == "inactive"), state
        if version:
            assert self.call("probe")["healthy"]
            assert self.request() == self.request(tls=True) == version

    def drained(self, label, version, rec=None):
        rec = rec or self.record()
        retiring = rec.get("retiring")
        assert retiring, rec
        deadline = 35 if self.limit == 60 else 18
        if self.case.startswith("repair-"):
            # The drain notices the repaired release on its next probe.
            deadline += m.REPAIR + 2
        while self.record().get("retiring") and time.time()-retiring["started"] < deadline:
            time.sleep(.1)
        elapsed = time.time()-retiring["started"]
        log("DRAIN", self.case, label, round(elapsed, 3), rec["slot"], rec["ports"])
        assert 4.7 <= elapsed < (9 if self.limit == 5 else deadline)
        assert self.record()["revision"] == rec["revision"]
        self.single(version)

    def buffered(self):
        old = self.record()["current"]["port"]
        pid = self.pid("a")
        workers = self.panel.workers()

        def upload(tls):
            url = ("https://127.0.0.1:%d" % self.panel.tls if tls else "http://127.0.0.1:%d" % self.panel.port)
            cmd = ["/usr/bin/curl", "-q", "--noproxy", "*", "-ksS", "--http2" if tls else "--http1.1",
                   "--max-time", "35", "--limit-rate", "110k", "-H", "Expect:", "--data-binary", "@-",
                   "-w", "\n%{http_code} %{http_version} %{size_upload} %{time_total}", url+"/upload"]
            raw = sp.check_output(cmd, input=DATA, timeout=40)
            body, stats = raw.rsplit(b"\n", 1)
            code, protocol, size, seconds = stats.decode().split()
            alive = Path("/proc", pid).exists()
            log("BUFFERED", self.case, code, protocol, size, seconds, body[:45], "old_alive", alive)
            assert protocol == ("2" if tls else "1.1") and int(size) == len(DATA) and float(seconds) >= 15
            if self.limit == 60:
                assert alive and code == "200" and body == b"1 " + self.checksum
            else:
                assert not alive  # the old upstream may return 502 after the configured cutoff

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            uploads = [pool.submit(upload, tls) for tls in (False, True)]
            time.sleep(1.5)
            assert not m.established(old) and not any(f.done() for f in uploads)
            assert self.publish("2")["smooth"]
            retiring = self.record()["retiring"]
            assert set(retiring["workers"]) == workers and retiring["limit"] == self.limit
            start = retiring["started"]
            time.sleep(max(0, start+3-time.time()))
            age = time.time()-start
            busy = m.established(old)
            exiting = m.nginx_exiting(workers)
            log("BUFFERING", self.case, "old_port", old, "established", busy, "workers", sorted(workers),
                "exiting", exiting, "age", round(age, 3))
            assert not busy and exiting and not any(f.done() for f in uploads)
            assert self.request() == self.request(tls=True) == "2"
            if self.limit == 5:
                self.drained("buffer", "2")
                assert not Path("/proc", pid).exists() and not any(f.done() for f in uploads)
            for future in uploads:
                future.result()
            if self.limit == 60:
                self.drained("buffer", "2")
                assert not Path("/proc", pid).exists()

    def switch(self, label, version, action):
        self.target = None
        before = self.record()
        slot = before.get("slot", "a")
        pid = self.pid(slot)
        with self.load(label):
            result = action()
            self.target = version
            assert result.get("smooth"), result
            rec = self.record()
            assert rec["slot"] != slot and rec["retiring"]["slot"] == slot
            assert self.pid(slot) == pid
            assert self.request() == self.request(tls=True) == version
            counts = Path("/var/lib", self.key, "counts")
            offset = counts.stat().st_size
            for port in (rec["current"]["port"], rec["retiring"]["port"]):
                self.request(port=port)
            writers = {s.split()[0] for s in counts.read_text()[offset:].splitlines()}
            assert {pid, self.pid(rec["slot"])} <= writers, writers
            self.drained(label, version)

    def failure(self):
        before = self.record()
        pid = self.pid("a")
        with self.load(self.case):
            try:
                if self.case == "memory":
                    read = Path.read_text
                    def low_memory(path, *a, **kw):
                        if str(path) == "/proc/meminfo":
                            return "MemTotal: 1048576 kB\nMemAvailable: 8192 kB\n"
                        return read(path, *a, **kw)
                    with patch.object(Path, "read_text", low_memory):
                        self.publish("2")
                elif self.case in ("start", "health"):
                    key = "FAIL_START" if self.case == "start" else "BAD_HEALTH"
                    self.call("settings", env={key: "1"}, restart="no")
                else:
                    self.panel.fault = self.case
                    self.publish("2")
            except m.Problem as error:
                log("REJECT", self.case, str(error))
                reason = "内存不足" if self.case == "memory" else "旧版一直在服务"
                assert reason in str(error) and self.panel.fault is None
                if self.case == "reload":
                    assert "未确认 Nginx 已重载" in str(error)
                    evidence = [x for x in (self.base/"error.log").read_text().splitlines() if "bind()" in x]
                    assert evidence, "missing bind failure"
                    log("BIND", evidence[-1])
            else:
                raise AssertionError("fault accepted")
            assert before == self.record() and self.pid("a") == pid
            assert not (UNITS/self.units[1]).exists() and not (self.directory/"environment-b").exists()
            self.single("1")

    def crash(self, phase):
        old_pid = self.pid("a")
        # Fork before starting the load threads. The child owns no cleanup.
        rd, wr = os.pipe()
        child = os.fork()
        if not child:
            os.close(wr)
            if not os.read(rd, 1):
                os._exit(2)
            def hook(owner, name, test=lambda *a: True):
                original = getattr(owner, name)
                def wrapped(*args, **kw):
                    result = original(*args, **kw)
                    if test(*args):
                        log("KILL", phase, os.getpid())
                        os.kill(os.getpid(), signal.SIGKILL)
                    return result
                setattr(owner, name, wrapped)
            try:
                if phase in ("pending", "route", "commit"):
                    filename = {"pending": "pending.json", "route": "rustsite.conf", "commit": "record.json"}[phase]
                    hook(m, "write", lambda path, *_: path.name == filename)
                elif phase == "start":
                    hook(m.System, "start")
                elif phase == "ready":
                    hook(m, "ready")
                elif phase == "reload":
                    hook(self.panel, "reloaded")
                elif phase == "enable":
                    hook(m.System, "enable")
                elif phase == "disable":
                    hook(m.System, "disable")
                elif phase == "unlink":
                    hook(Path, "unlink", lambda path: path.name == "pending.json")
                self.publish("2")
            except Exception:
                traceback.print_exc()
            os._exit(3)
        os.close(rd)
        with self.load(phase):
            os.write(wr, b"1")
            os.close(wr)
            _, status = os.waitpid(child, 0)
            assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status
            assert self.pid("a") == old_pid
            committed = phase in ("commit", "disable", "unlink")
            assert self.record().get("slot", "a") == ("b" if committed else "a")
            if phase == "enable":
                intent = json.loads((self.directory/"pending.json").read_text())["smooth"]
                other = "peer-" + secrets.token_hex(10) + ".invalid"
                used = self.manager.used_ports(other)
                assert intent["port"] in used and intent["port"] not in self.record().get("ports", {}).values()
                try:
                    m.choose_port(intent["port"], used)
                except m.Problem as error:
                    log("RESERVED", other, intent["port"], str(error))
                else:
                    raise AssertionError("pending port accepted")
            self.call("recover")
            self.target = "2" if committed else "1"
            assert self.pid("a") == old_pid
            if committed:
                self.drained(phase, "2")
            else:
                self.single("1")

    def kill_slot(self, slot):
        system = m.System(self.directory, slot)
        pid = self.pid(slot)
        assert int(pid) > 1 and system.name in self.units[:2]
        assert output("systemctl", "show", system.name, "-p", "Restart", "--value") == "no"
        output("systemctl", "kill", "--signal=KILL", "--kill-who=main", system.name)
        for _ in range(50):
            if system.status().get("ActiveState") == "failed":
                log("KILL_SLOT", self.case, system.name, pid)
                return
            time.sleep(.05)
        raise AssertionError(system.status())

    def withdraw(self):
        before = self.record()
        pid = self.pid("a")
        results = []
        switched = []
        def buffered_upload():
            raw = sp.check_output(["/usr/bin/curl", "-q", "--noproxy", "*", "-ksS", "--http2",
                                   "--limit-rate", "512k", "--data-binary", "@-", "-H", "Expect:",
                                   "-w", "%{http_code}:%{http_version}",
                                   "https://127.0.0.1:%d/upload" % self.panel.tls], input=DATA, timeout=10)
            assert raw == b"2 " + self.checksum + b"200:2", raw[:64]
            return "2"

        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            def fault(record):
                assert self.request() == self.request(tls=True) == "2"
                switched.append(True)
                if self.case == "dead-old":
                    self.kill_slot("a")
                else:
                    for path in ("/slow", "/upload"):
                        for tls in (False, True):
                            results.append(pool.submit(self.request, path, tls))
                    results.append(pool.submit(buffered_upload))
                    time.sleep(.4)
                    assert m.established(record["current"]["port"]) and not any(f.done() for f in results)
                raise m.Problem("测试切流后代理检查失败")

            route_checks = []
            route = self.panel.route
            def checked(record, port):
                if switched:
                    assert port == before["current"]["port"]
                    assert self.request("/health", port=port) == "1"
                    assert self.request() == "2"
                    route_checks.append(True)
                    log("READY_BEFORE_RETURN", self.case, self.pid("a"), pid)
                return route(record, port)

            self.panel.route = checked
            self.panel.proxy_health = fault
            try:
                self.publish("2")
            except m.Problem as error:
                assert "测试切流后代理检查失败" in str(error), error
            else:
                raise AssertionError("proxy failure accepted")
            assert switched and route_checks and self.record() == before
            assert (self.pid("a") != pid) == (self.case == "dead-old")
            responses = [future.result() for future in results]
            assert responses == (["2"]*5 if self.case == "withdraw" else [])
            log("WITHDRAW", self.case, "inflight", responses)
            self.single("1")

    def repair(self):
        pid = self.pid("a")
        assert self.publish("2")["smooth"]
        started = self.record()["retiring"]["started"]
        self.kill_slot("b")
        time.sleep(max(0, started+9-time.time()))
        assert self.pid("a") == pid and self.record().get("retiring")
        assert self.request(port=self.record()["retiring"]["port"]) == "1"
        op = "rollback" if self.case == "repair-rollback" else "restart"
        version = "1" if op == "rollback" else "2"
        log("KEPT", self.case, pid, round(time.time()-started, 3))
        # drain briefly holds the global lock while checking the dead candidate.
        deadline = time.monotonic() + 5
        while True:
            try:
                self.call(op, direct=op == "restart")
                break
            except m.Problem as error:
                if "另一个项目操作" not in str(error) or time.monotonic() >= deadline:
                    raise
                log("LOCK_BUSY", self.case, round(time.time()-started, 3))
                time.sleep(.25)
        repaired = self.record()
        assert self.request() == self.request(tls=True) == version
        self.drained(op, version, repaired)

    def smooth(self):
        if self.case in ("dead-old", "repair-rollback", "repair-restart"):
            self.call("settings", restart="no", direct=True)
        if self.case in ("dead-old", "withdraw"):
            return self.withdraw()
        if self.case.startswith("repair-"):
            return self.repair()
        if self.case == "detach":
            self.switch("1-2", "2", lambda: self.publish("2"))
            assert self.record()["slot"] == "b"
            counts = Path("/var/lib", self.key, "counts")
            history = counts.read_bytes()
            self.call("detach", confirm=self.domain)
            self.single(None)
            workers = self.panel.workers()
            self.call("restore")
            returned = time.monotonic()
            log("RESTORE_IMMEDIATE", self.case, self.request(), self.request(tls=True))
            assert self.panel.reloaded(workers)
            log("RESTORE_RELOADED", self.case, round(time.monotonic()-returned, 3))
            assert self.record()["slot"] == "a"
            assert not (UNITS/self.units[1]).exists() and not (self.directory/"environment-b").exists()
            assert history and counts.read_bytes().startswith(history)
            log("RESTORED", self.case, len(history))
            return self.single("2")
        if self.case in ("buffer", "buffer-limit"):
            return self.buffered()
        if self.case == "legacy":
            assert "slot" not in self.record()
            self.manager = Manager(self.panel, self.root)
            self.manager.units = self.units
        if self.case in ("start", "health", "config", "reload", "memory"):
            return self.failure()
        if self.case.startswith("kill-"):
            return self.crash(self.case[5:])
        if self.case == "stop":
            with self.load("update"):
                assert self.publish("2")["smooth"]
                self.target = "2"
            assert all(self.pid(slot) != "0" for slot in ("a", "b"))
            try:
                self.publish("3")
            except m.Problem as error:
                assert "收尾" in str(error), error
                log("REJECT", self.case, str(error))
            else:
                raise AssertionError("second update accepted")
            self.call("stop")
            self.single(None)
            assert self.request() == "503"
            log("STOP", self.case, "503")
            return
        if self.case == "limit":
            conn = http.client.HTTPConnection("127.0.0.1", self.panel.port, timeout=16)
            try:
                conn.request("GET", "/ws")
                response = conn.getresponse()
                assert response.read(1) == b"1"
                with self.load("stream"):
                    assert self.publish("2")["smooth"]
                    self.target = "2"
                    started = self.record()["retiring"]["started"]
                    try:
                        response.read()
                    except http.client.IncompleteRead as e:
                        elapsed = time.time()-started
                        log("CUTOFF", elapsed, len(e.partial))
                        assert 4.7 <= elapsed < 9
                    else:
                        raise AssertionError("stream not interrupted")
                    self.drained("stream", "2")
            finally:
                conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", self.panel.port, timeout=3)
            try:
                conn.request("GET", "/ws")
                assert conn.getresponse().read(1) == b"2"
            finally:
                conn.close()
            return
        self.switch("1-2", "2", lambda: self.publish("2"))
        if self.case == "cycles":
            self.switch("2-3", "3", lambda: self.publish("3"))
            self.switch("3-4", "4", lambda: self.publish("4"))
        if self.case == "operations":
            self.switch("rollback", "1", lambda: self.call("rollback"))
            port = m.choose_port(0, set(self.record()["ports"].values()))
            self.switch("settings", "1", lambda: self.call("settings", port=port, env={"VALUE": "abc"}))
            assert self.record()["current"]["port"] == port
            assert self.record()["slot"] == "b"
            self.target = None
            with self.load("direct", True):
                assert not self.publish("3", direct=True).get("smooth")
                self.target = "3"
                assert self.record()["slot"] == "b"
                self.single("3")
            self.switch("restart", "3", lambda: self.call("restart"))

    def run(self, concurrency):
        self.concurrency = concurrency
        self.publish("1", self.case not in ("baseline", "legacy", "undeclared"))
        time.sleep(.25)
        assert self.request() == self.request(tls=True) == "1"
        if self.case in ("baseline", "undeclared"):
            with self.load("1-2", True):
                assert not self.publish("2", False).get("smooth")
                self.target = "2"
            assert self.request() == self.request(tls=True) == "2"
            assert not self.record().get("retiring") and not (UNITS/self.units[1]).exists()
            return
        self.smooth()


def one(case, concurrency):
    with tempfile.TemporaryDirectory(dir=HERE) as folder:
        site = Site(Path(folder), case)
        site.guard()
        try:
            site.run(concurrency)
        except Exception:
            traceback.print_exc()
            for unit in site.units:
                log(output("journalctl", "--no-pager", "-u", unit, "-n", "10"))
            file = site.base/"error.log"
            if file.exists():
                log(file.read_text()[-1600:])
            return 1
        finally:
            site.close()
    log("PASS", case)
    return 0


CASES = ["dead-old", "repair-rollback", "repair-restart", "withdraw", "detach", "baseline", "buffer", "buffer-limit", "undeclared", "cycles", "legacy", "operations", "start", "health",
         "config", "reload", "memory", "limit", "stop"]
CASES += ["kill-"+phase for phase in ("pending", "start", "ready", "route", "reload", "enable",
                                     "commit", "disable", "unlink")]


def main(args):
    assert __debug__ and os.geteuid() == 0 and re.fullmatch(r"/tmp/claude-build\.[A-Za-z0-9]{8}", str(HERE))
    if args and args[0] == "drain":
        root = Path(args[1])
        assert root.parent.parent == HERE and re.fullmatch("brs-[0-9a-f]{16}", args[2])
        isolate(m, root)
        m.Manager(m.Baota(None), root).drain(root/args[2], args[3])
        return 0
    if args and args[0] == "one":
        def interrupted(signum, frame):
            raise SystemExit(128+signum)
        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGHUP, interrupted)
        return one(args[1], int(args[2]))
    cases = args or CASES
    assert set(cases) <= set(CASES)
    jobs = min(3, len(cases))
    for file in (Path(m.__file__), Path(old.__file__), HERE/"quick.py", HERE/"smooth_app", Path(SCRIPT)):
        log("SHA256", file, m.sha_file(file))
    before = snapshot()
    log("BEFORE", before)
    try:
        def launch(case):
            return sp.call([sys.executable, "-IB", SCRIPT, "one", case, str(24//jobs)])
        with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
            result = dict(zip(cases, pool.map(launch, cases)))
        log("RESULT", result)
        return int(any(result.values()))
    finally:
        after = snapshot()
        log("AFTER", after)
        assert before == after, "systemd/nginx state changed"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
