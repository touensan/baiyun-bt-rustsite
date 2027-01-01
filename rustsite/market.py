"""Authenticated market client. The scheduler only reads metadata, never installs."""
import base64
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

PUBLIC = "am1mnZQJy9tQMxtkRCr8GL6mik+UQdasDzp6VSUUiW4="
URL = "https://btrust.whiteyun.com/api/v1/catalog.json"
PLUGIN = Path(__file__).resolve().parent
FILES = set("info.json install.sh icon.svg icon.png welcome quick.py catalog.json index.html rustsite_main.py manager.py cargo_job.py remote_cargo.py market.py".split())


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        target = urllib.parse.urlsplit(url)
        if target.scheme != "https" or target.netloc not in ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"):
            raise ValueError("redirect")
        return super().redirect_request(req, fp, code, msg, headers, url)


def fetch(url, timeout):
    return urllib.request.build_opener(Redirect()).open(
        urllib.request.Request(url, headers={"User-Agent": "Whiteyun-RustSite", "Cache-Control": "no-cache"}), timeout=timeout)


def verify(raw, m):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    doc = json.loads(raw, object_pairs_hook=m.quick.unique)
    signature = base64.b64decode(doc.pop("signature"), validate=True)
    data = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC)).verify(signature, data)
    now = time.time()
    if not (doc["schema"] == 1 and doc["issued"] <= now+300 and now < doc["expires"] <= doc["issued"]+32*86400):
        raise ValueError("expired")
    seen = set()
    for entry in [doc["manager"]] + doc["apps"]:
        ident = entry["id"]
        if not re.fullmatch(m.quick.APP_ID, ident) or ident in seen:
            raise ValueError("id")
        seen.add(ident)
        m.quick.version(entry["version"])
        m.quick.version(entry["minManager"])
        if not (re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/[\w.-]+/[\w.-]+\.zip", entry["url"])
                and re.fullmatch("[a-f0-9]{64}", entry["sha256"])
                and 0 < entry["size"] <= m.MAX_UPLOAD):
            raise ValueError("release")
        # Signed artwork is cached with the catalog. A bad image must not hide the app.
        icon = entry.get("icon")
        if icon is not None and not (isinstance(icon, str) and len(icon) <= 65536 and icon.startswith("<svg ")):
            del entry["icon"]
    if doc["manager"]["id"] != "rustsite":
        raise ValueError("manager")
    return doc


def catalog(root, m, refresh):
    path = root / "market.json"
    old = None
    with (root / "market.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            old = verify(path.read_bytes(), m)
            if time.time()-path.stat().st_mtime < (10 if refresh else 60):
                return old, "cache"
        except Exception:
            pass
        try:
            with fetch(URL, 6) as response:
                raw = response.read(1048577)
            if len(raw) > 1048576:
                raise ValueError("oversize")
            doc = verify(raw, m)
            if old and doc["issued"] < old["issued"]:
                raise ValueError("stale")
            m.write(path, raw)
            return doc, "online"
        except Exception:
            if old:
                return old, "offline"
            return {"apps": json.loads((PLUGIN / "catalog.json").read_text("utf8")), "manager": None}, "builtin"


def check(manager, m, refresh):
    doc, source = catalog(manager.root, m, refresh)
    apps = {a["id"]: a for a in doc["apps"]}
    changes = []
    def compare(item, version, domain):
        if not item or not item.get("version") or not re.fullmatch(m.quick.VERSION, version or ""):
            return
        if m.quick.version(item["version"]) > m.quick.version(version):
            changes.append(dict(id=item["id"], domain=domain, current=version, latest=item["version"]))
    compare(doc["manager"], m.quick.MANAGER, "")
    for site in manager.records():
        app = m.app_summary(site)
        if app:
            compare(apps.get(app["id"]), site["current"]["version"], site["domain"])
    return dict(source=source, manager=doc["manager"], apps=doc["apps"], updates=changes,
                checked=int((manager.root/"market.json").stat().st_mtime) if source != "builtin" else 0)


def download(entry, path, m):
    m.available(path.parent, entry["size"]*2)
    digest = hashlib.sha256()
    remaining = entry["size"]
    end = time.monotonic()+300
    try:
        with fetch(entry["url"], 25) as response, path.open("xb") as out:
            while remaining:
                chunk = response.read(min(remaining, 256*1024))
                if not chunk or time.monotonic() > end:
                    raise ValueError("truncated")
                out.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
            m.require(not response.read(1) and digest.hexdigest() == entry["sha256"], "安装包校验失败，已取消操作。")
    except m.Problem:
        raise
    except Exception:
        raise m.Problem("下载未完成，请重试，或从 GitHub、夸克下载对应 ZIP 后手动导入。")


def exchange(a, b):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(a), -100, os.fsencode(b), 2):
        raise OSError(ctypes.get_errno(), "atomic exchange")


def validate_plugin(path, version, m):
    info = json.loads((path/"info.json").read_text("utf8"))
    m.require(info["name"] == "rustsite" and info["versions"] == version, "插件版本不匹配。")
    probe = "import manager,market,rustsite_main; assert manager.quick.MANAGER == %r; assert callable(manager.Manager.dispatch)" % version
    subprocess.run([sys.executable, "-B", "-E", "-s", "-c", probe], cwd=str(path), check=True,
                   timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def upgrade(path, entry, m):
    m.require(PLUGIN.name == "rustsite" and not PLUGIN.is_symlink() and
              json.loads((PLUGIN/"info.json").read_text("utf8"))["versions"] == m.quick.MANAGER,
              "插件已变化，请刷新后再试。")
    m.available(PLUGIN.parent, 32*m.MIB)
    with tempfile.TemporaryDirectory(dir=str(PLUGIN.parent), prefix=".rustsite-stage-") as tmp:
        stage = Path(tmp)/"rustsite"
        stage.mkdir(mode=0o700)
        with zipfile.ZipFile(path) as archive:
            items = archive.infolist()
            m.require(len(items) == len(FILES) and {i.filename for i in items} == {"rustsite/"+n for n in FILES}
                      and sum(i.file_size for i in items) <= 32*m.MIB, "插件文件清单不匹配。")
            for item in items:
                m.require(stat.S_ISREG(item.external_attr >> 16), "插件中存在特殊文件。")
                name = Path(item.filename).name
                m.write(stage/name, archive.read(item), 0o700 if name == "install.sh" else 0o600)
        validate_plugin(stage, entry["version"], m)
        # Keep the prior directory outside the panel's plugin discovery path.
        backup = PLUGIN.parent.parent / (".rustsite-previous-"+secrets.token_hex(8))
        os.rename(stage, backup)
        exchange(backup, PLUGIN)
        try:
            validate_plugin(PLUGIN, entry["version"], m)
        except BaseException:
            exchange(backup, PLUGIN)
            raise
        return dict(version=entry["version"], backup=backup.name)


def install(manager, m, options):
    own = options["op"] == "managerUpgrade"
    doc, source = catalog(manager.root, m, True)
    m.require(source in ("cache", "online"), "无法核实最新版本，请检查网络和系统时间。")
    entries = [doc["manager"]] if own else doc["apps"]
    item = next((a for a in entries if a["id"] == options.get("id")), None)
    m.require(item and options.get("sha256") == item["sha256"], "版本已变化，请重新检查更新。")
    m.require(platform.machine() in ("x86_64", "amd64") and sys.platform == "linux", "目前在线包仅支持 Linux x86_64。")
    m.require(m.quick.version(item["minManager"]) <= m.quick.version(m.quick.MANAGER), "请先升级管理器。")
    if own:
        m.require(options.get("confirm") is True and options.get("from") == m.quick.MANAGER
                  and m.quick.version(item["version"]) > m.quick.version(m.quick.MANAGER), "请确认升级到更高版本。")
        retiring = manager.settle_all()
        m.require(not retiring, "以下项目的旧版正在收尾，请稍后再试：" + "、".join(retiring))
        job = m.build_status(manager.root)
        m.require(not (job and not job["done"]) and not list(manager.root.glob("*/pending.json")), "请先完成发布或构建任务。")
    uploads = m.upload_dir(manager.root)
    m.expire_uploads(uploads)
    ticket = secrets.token_hex(16)
    origin = dict(ticket=ticket, size=item["size"])
    path = uploads/ticket
    try:
        download(item, path, m)
        if own:
            return upgrade(path, item, m)
        with tempfile.TemporaryDirectory(dir=str(manager.root)) as tmp:
            info = m.application_tree(manager.root, origin, Path(tmp)/"app")
        m.require(not info["cargo"] and info["app"]["id"] == item["id"] and info["version"] == item["version"]
                  and info["fingerprint"] == item["sha256"], "应用身份或版本不一致。")
        return origin
    except Exception:
        m.remove_file(path)
        raise
    finally:
        if own:
            m.remove_file(path)


if __name__ == "__main__":
    import manager
    instance = manager.Manager(manager.Baota(None))
    result = instance.dispatch({"op":"marketCheck", "refresh":True})
    manager.write(instance.root/"market-status.json", json.dumps({k:result[k] for k in ("checked","source","updates")}))
