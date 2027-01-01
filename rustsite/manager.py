"""Rust websites for BT Linux. All state and executable content live outside public roots."""
import contextlib
import fcntl
import hashlib
import http.client
import importlib.util
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import time
import types
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path("/opt/bt-rust-sites")
PANEL = Path("/www/server/panel")
NGINX = Path("/www/server/nginx/sbin/nginx")
UNITS = Path("/etc/systemd/system")
UNIT_DIRS = (UNITS, Path("/usr/lib/systemd/system"), Path("/lib/systemd/system"))
RESERVED_SITE_PORTS = {21, 25, 443, 888, 8888, 8443}
SAMPLE = Path(__file__).with_name("welcome")
_spec = importlib.util.spec_from_file_location("rustsite_quick", Path(__file__).with_name("quick.py"))
quick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(quick)
MIB = 1024 * 1024
READY_TIMEOUT, RELOAD_TIMEOUT, STOP_TIMEOUT = 30, 10, 45
DRAIN_MIN, DRAIN_IDLE, WITHDRAW, REPAIR, POLL = 5, 2, 10, 5, .25
MAX_UPLOAD = 256 * MIB
CHUNK = 2 * MIB
CARGO_RESERVE = 512 * MIB
RESERVED = quick.RESERVED
Problem, require = quick.Problem, quick.require


def remove_file(path):
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def write(path, content, mode=0o600):
    """Atomic replacement. Never write through a link."""
    fd, temp = tempfile.mkstemp(dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content if isinstance(content, bytes) else content.encode())
            os.fchmod(fd, mode)
            stream.flush()
            os.fsync(fd)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def run(*args, timeout=15, check=True):
    try:
        result = subprocess.run([str(x) for x in args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        raise Problem("系统服务没有及时响应，请检查 systemd 或 Nginx 后重试。")
    require(not check or result.returncode == 0, "系统服务操作失败，请查看运行日志或检查 Nginx 配置。")
    return result.stdout.decode("utf8", "replace").strip()


def normalize(value):
    require(isinstance(value, str) and len(value) < 256, "请填写有效域名。")
    try:
        domain = value.strip().encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise Problem("请检查域名拼写。")
    parts = domain.split(".")
    require(1 < len(parts) <= 25 and 0 < len(domain) <= 180 and not parts[-1].isdigit()
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p) for p in parts)
            and domain >= "0.websocket",
            "只填一个域名，例如 shop.example.com，不带网址前缀、路径或端口。")
    return domain


def normalize_binding(value, port=None):
    require(isinstance(value, str) and 0 < len(value.strip()) < 256, "请填写有效域名。")
    raw = value.strip()
    if ":" in raw:
        require(raw.count(":") == 1, "域名端口格式应为 example.com:8080，不支持网址前缀或路径。")
        raw, port_text = raw.split(":", 1)
        require(port_text.isdigit(), "端口必须为 1 到 65535 的数字。")
        parsed_port = int(port_text)
        require(port is None or port == parsed_port, "域名中指定的端口与参数不一致。")
        port = parsed_port
    if port is None:
        port = 80
    require(type(port) is int and 1 <= port <= 65535 and port not in RESERVED_SITE_PORTS,
            "端口需在 1 到 65535 之间，且不能使用 21、25、443、888、8888、8443。")
    wildcard = raw.startswith("*.")
    base = normalize(raw[2:] if wildcard else raw)
    return ("*." + base) if wildcard else base, port


def cert_covers(host, san_names):
    host = host.lower()
    if host in san_names:
        return True
    if host.startswith("*."):
        return False
    parent = host.partition(".")[2]
    return bool(parent and ("*." + parent) in san_names)


def decode_cert_meta(cert_path):
    import ssl
    public_cert = ssl._ssl._test_decode_cert(str(cert_path))
    end = ssl.cert_time_to_seconds(public_cert["notAfter"])
    start = ssl.cert_time_to_seconds(public_cert["notBefore"])
    san = sorted({v.lower() for t, v in public_cert.get("subjectAltName", ()) if t == "DNS"})
    def rdn_map(parts):
        out = {}
        for group in parts or ():
            for k, v in group:
                out[k] = v
        return out
    issuer_map = rdn_map(public_cert.get("issuer"))
    subject_map = rdn_map(public_cert.get("subject"))
    now = time.time()
    return {
        "days": int((end - now) // 86400),
        "expiry": time.strftime("%Y-%m-%d", time.gmtime(end)),
        "notBefore": time.strftime("%Y-%m-%d", time.gmtime(start)),
        "valid": start <= now < end,
        "san": san,
        "issuer": issuer_map.get("commonName", ""),
        "issuerO": issuer_map.get("organizationName", ""),
        "subject": subject_map.get("commonName", ""),
    }


def verify_cert_key_pair(key_pem, csr_pem):
    import ssl
    try:
        import ssl_info
        checker = ssl_info.ssl_info()
        ok, msg = checker.verify_certificate_and_key_match(key_pem, csr_pem)
        require(ok, str(msg or "私钥与证书不匹配，请核对后重试。"))
        ok_chain, msg_chain = checker.verify_certificate_chain(csr_pem)
        require(ok_chain, str(msg_chain or "证书链不完整，请粘贴包含中间证书的完整 PEM。"))
        return
    except ImportError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        cert_f = Path(tmp) / "fullchain.pem"
        key_f = Path(tmp) / "privkey.pem"
        write(cert_f, csr_pem, 0o600)
        write(key_f, key_pem, 0o600)
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(cert_f), str(key_f))
        except (ssl.SSLError, OSError):
            raise Problem("证书或私钥格式无效，或私钥与证书不匹配。")


def upload_capacity(folder, files=1):
    """Bytes usable without crossing either the space or inode safety floor."""
    space = shutil.disk_usage(folder)
    fs = os.statvfs(folder)
    if fs.f_flag & os.ST_RDONLY or (fs.f_files and fs.f_favail - files <= fs.f_files // 10):
        return 0
    return max(0, space.free - max(20 * 1024 * MIB, space.total // 10) - fs.f_frsize)


def available(folder, reserve, files=1):
    capacity = upload_capacity(folder, files)
    require(capacity and reserve <= capacity,
            "磁盘或 inode 可用空间不足，或分区只读。需 %.1f MiB，保留安全余量后可用 %.1f MiB。"
            % (reserve / MIB, capacity / MIB))


def upload_dir(root):
    uploads = root / "uploads"
    uploads.mkdir(mode=0o700, exist_ok=True)
    require(not uploads.is_symlink() and uploads.stat().st_uid == os.geteuid()
            and uploads.stat().st_mode & 0o077 == 0, "上传目录权限异常。")
    return uploads


def expire_uploads(uploads):
    cutoff = time.time() - 3600
    for item in uploads.iterdir():
        if re.fullmatch(r"[a-f0-9]{32}(?:\.[0-9]+\.part)?", item.name) and item.lstat().st_mtime < cutoff:
            remove_file(item)


def valid_ticket(options):
    ticket = options.get("ticket")
    require(isinstance(ticket, str) and re.fullmatch("[a-f0-9]{32}", ticket), "上传编号无效。")
    return ticket


def upload_status(root, options):
    ticket = valid_ticket(options)
    uploads = upload_dir(root)
    if options["op"] == "uploadCancel":
        remove_file(uploads / ticket)
        for part in uploads.glob(ticket + ".*.part"):
            remove_file(part)
        return {"cancelled": True}
    size = options.get("size")
    require(type(size) is int and size > 0, "文件大小无效。")
    path = uploads / ticket
    complete = path.exists()
    if not complete:
        path = uploads / ("%s.%d.part" % (ticket, size))
    require(path.is_file() and not path.is_symlink() and path.stat().st_mtime >= time.time() - 3600,
            "上传已过期或文件大小不匹配，请重新选择。")
    offset = path.stat().st_size
    require(offset == size if complete else offset < size and offset % CHUNK == 0,
            "文件长度异常，请重新上传。")
    return {"ticket": ticket, "offset": offset, "size": size}


def write_block(dst, data):
    # Preserve sparse regions without allocating a second copy of zero-filled assets.
    if len(data) >= 65536 and data.count(0) == len(data):
        dst.seek(len(data), os.SEEK_CUR)
    else:
        dst.write(data)


def receive(root, options, stream):
    size, offset = options.get("size"), options.get("offset")
    require(type(size) is int and size > 0 and type(offset) is int and offset % CHUNK == 0
            and 0 <= offset < size and stream is not None, "发布文件长度或分片位置无效。")
    uploads = upload_dir(root)
    if offset:
        ticket = valid_ticket(options)
        require(upload_status(root, options)["offset"] == offset, "分片位置不匹配，请查询进度后继续。")
    else:
        require(options.get("ticket", "") == "", "首次上传请勿指定上传编号。")
        expire_uploads(uploads)
        ticket = secrets.token_hex(16)
    available(uploads, size - offset)
    data = stream.read(CHUNK + 1)
    require(len(data) == min(CHUNK, size - offset), "分片不完整，请重新上传。")
    if "chunkSha256" in options:
        require(hashlib.sha256(data).hexdigest() == options["chunkSha256"], "分片摘要不匹配，请重新上传。")
    # Only complete inputs have a bare ticket filename. A client cannot submit a
    # shorter declared size to publish a partially uploaded ZIP or executable.
    path = uploads / ("%s.%d.part" % (ticket, size))
    with path.open("r+b" if offset else "xb") as out:
        try:
            out.seek(offset)
            write_block(out, data)
            out.truncate()
            out.flush()
        except OSError:
            out.truncate(offset)
            raise
    end = offset + len(data)
    if end == size:
        path.rename(uploads / ticket)
    return {"ticket": ticket, "offset": end}


def copy_package(src, dst, size, folder, digest=None):
    """Stream checked lengths, repeating the free-space check during long writes."""
    available(folder, size)
    remaining = size
    check_after = 64 * MIB
    while remaining:
        block = src.read(min(MIB, remaining))
        require(block, "安装包不完整，请检查源文件。")
        write_block(dst, block)
        if digest is not None:
            digest.update(block)
        remaining -= len(block)
        check_after -= len(block)
        if check_after <= 0 and remaining:
            available(folder, remaining)
            check_after = 64 * MIB
    require(not src.read(1), "安装包大小已变化，请重新选择。")
    dst.truncate()


def import_package(root, options):
    path, _ = valid_dir(options.get("path"))
    safe_path(path.name)
    uploads = upload_dir(root)
    expire_uploads(uploads)
    ticket = secrets.token_hex(16)
    temp = uploads / (ticket + ".0.part")
    try:
        with directory_fd(path.parent) as parent:
            before = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_size > 0,
                    "请选择独立的 ZIP 或 Linux 可执行文件，不支持链接、目录或特殊文件。")
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            with os.fdopen(fd, "rb") as src:
                require(os.path.samestat(before, os.fstat(fd)), "安装包已变化，请重新选择。")
                require(src.read(4) in (b"PK\x03\x04", b"\x7fELF"), "请选择 ZIP 或 Linux 可执行文件。")
                src.seek(0)
                digest = hashlib.sha256()
                with temp.open("xb") as dst:
                    copy_package(src, dst, before.st_size, uploads, digest)
                after = os.fstat(fd)
                require(after.st_ctime_ns == before.st_ctime_ns and after.st_mtime_ns == before.st_mtime_ns
                        and after.st_size == before.st_size, "文件正在写入，请等待上传完成。")
        require(elf(temp).startswith(b"\x7fELF") or zipfile.is_zipfile(temp), "安装包损坏，请重新上传。")
        temp.rename(uploads / ticket)
    finally:
        remove_file(temp)
    return {"ticket": ticket, "size": before.st_size, "offset": before.st_size, "sha256": digest.hexdigest()}


def safe_path(name):
    parts = name.split("/")
    require(0 < len(name) < 240 and len(parts) <= 15 and
            all(p not in ("", ".", "..") and not p.startswith(".")
                and not re.search(r'[\\:\x00-\x1f\x7f]', p) for p in parts),
            "压缩包包含隐藏文件或不安全路径，请移除 .env、.git、绝对路径和上级目录。")
    require(not name.lower().endswith((".key", ".pem", ".p12", ".pfx", ".sql", ".sqlite", ".db")),
            "请把密钥、数据库和备份移出发布包，敏感配置可在站点设置中填写。")
    return parts


def elf(path):
    with path.open("rb") as stream:
        return stream.read(20)


def unpack(source, folder, entry="", inspecting=False, raw=False):
    """Read only regular files in a new private directory, never execute a setup script."""
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    if elf(source).startswith(b"\x7fELF"):
        with source.open("rb") as src, (folder / "server").open("xb") as dst:
            copy_package(src, dst, source.stat().st_size, folder)
    else:
        require(zipfile.is_zipfile(source), "请选择 Linux 可执行程序或 ZIP 发布包。Windows 程序不能直接运行。")
        try:
            # ZipFile reads the entire central directory into RAM before listing entries.
            # Bound metadata separately from file data, including ZIP64 end records.
            with source.open("rb") as stream:
                end = zipfile._EndRecData(stream)
                require(end and 0 < end[zipfile._ECD_ENTRIES_TOTAL] <= 5000
                        and 0 < end[zipfile._ECD_SIZE] <= 16 * MIB, "ZIP 目录异常或超过 5000 项。")
            with zipfile.ZipFile(source) as bundle:
                items = bundle.infolist()
                size = sum(i.file_size for i in items)
                require(len(items) <= 5000, "解压后最多 5000 个文件。")
                if any(i.filename == "Cargo.toml" for i in items):
                    require(size <= 64 * MIB, "源码包最多 64 MiB。")
                available(folder, size, len(items))
                seen = set()
                for item in items:
                    name = item.orig_filename
                    require(item.filename == name and not item.flag_bits & 1 and
                            item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                            "请使用标准 ZIP 格式，移除密码和特殊文件。")
                    name = name[:-1] if item.is_dir() else name
                    parts = safe_path(name)
                    kind = stat.S_IFMT(item.external_attr >> 16)
                    require(kind in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                            and name not in seen, "压缩包含链接、重复路径或特殊文件。")
                    seen.add(name)
                    dest = folder.joinpath(*parts)
                    if item.is_dir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(item) as src, dest.open("xb") as dst:
                        copy_package(src, dst, item.file_size, folder)
                    require(dest.stat().st_size == item.file_size, "文件大小不一致，请重新上传。")
                    dest.chmod(0o644)
                for current, dirs, _ in os.walk(folder):
                    for child in dirs:
                        (Path(current) / child).chmod(0o755)
        except (zipfile.BadZipFile, EOFError, FileExistsError, NotADirectoryError, IsADirectoryError,
                RuntimeError, NotImplementedError):
            raise Problem("ZIP 文件损坏、路径冲突或压缩格式不支持，请重新打包。")
    if not raw:
        return describe(folder, entry, inspecting)


# Server imports are addressed relative to one of these roots. Never follow links
# (including links swapped into an ancestor between selection and publication).
PROJECT_ROOTS = (Path("/www/wwwroot"), Path("/www/projects"), Path("/www/rust"),
                 Path("/opt/rust-projects"))


def project_name(value):
    require(isinstance(value, str) and ".." not in value and not value.startswith(".") and not value.endswith(".")
            and re.fullmatch(r"[a-zA-Z0-9\u4e00-\u9fff][a-zA-Z0-9._\-\u4e00-\u9fff]{0,47}", value),
            "项目名支持中文、字母、数字、点、横线或下划线，最多 48 字。")
    return value


def valid_dir(value, allow_base=False):
    require(isinstance(value, str) and value.startswith("/") and len(value) <= 460 and
            os.path.normpath(value) == value, "请从允许的位置选择项目目录，不能使用上级路径。")
    path = Path(value)
    root = next((base for base in PROJECT_ROOTS if base == path or base in path.parents), None)
    require(root and (root != path or allow_base), "请选择项目根目录下的独立文件夹，不能导入整个服务器目录。")
    for part in path.parts[1:]:
        require(not part.startswith(".") and part.isprintable() and len(part) < 240 and "\\" not in part,
                "请选择不含隐藏文件夹和特殊字符的目录。")
    return path, root


@contextlib.contextmanager
def directory_fd(path):
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except OSError:
        raise Problem("目录不可用。请检查位置、权限、符号链接及文件是否仍然存在。")
    finally:
        os.close(fd)


def browse(options):
    value = options.get("path", "")
    if not value:
        roots = [str(p) for p in PROJECT_ROOTS if p.is_dir() and not p.is_symlink()]
        return {"path": "", "parent": "", "items": roots, "selectable": False, "files": []}
    path, root = valid_dir(value, True)
    items, files = [], []
    with directory_fd(path) as fd:
        with os.scandir(fd) as children:
            for item in children:
                if item.name.startswith(".") or not item.name.isprintable() or "\\" in item.name:
                    continue
                if item.is_dir(follow_symlinks=False):
                    items.append(str(path / item.name))
                elif options.get("packages") is True and item.is_file(follow_symlinks=False):
                    meta = item.stat(follow_symlinks=False)
                    if meta.st_nlink == 1 and (item.name.lower().endswith((".zip", ".elf", ".bin"))
                                               or meta.st_mode & 0o111):
                        files.append({"path": str(path / item.name), "size": meta.st_size})
                require(len(items) + len(files) <= 5000, "文件过多，请直接填写完整路径。")
    return {"path": value, "parent": str(path.parent) if path != root else "",
            "items": sorted(items, key=str.casefold), "selectable": path != root,
            "files": sorted(files, key=lambda x: x["path"].casefold())}


def snapshot(value, dest, cargo=False):
    """Copy a bounded tree, only from already opened ordinary files. Skip hidden state."""
    path, _ = valid_dir(value)
    total = count = skipped = 0
    hashes = {}

    def copy(fd, relative, target):
        nonlocal total, count, skipped
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        with os.scandir(fd) as children:
            for item in children:
                count += 1
                require(count <= 5000, "目录内容超过 5000 项。请精简项目目录。")
                if item.name.startswith(".") or item.name in ("node_modules", "__pycache__", "target", "lost+found"):
                    skipped += 1
                    continue
                if cargo and item.name.lower() in ("uploads", "upload", "data", "backup", "backups",
                                                   "logs", "secrets", "credentials", "private", "cache"):
                    skipped += 1
                    continue
                name = relative + item.name
                entry = target / item.name
                before = item.stat(follow_symlinks=False)
                if cargo and not stat.S_ISDIR(before.st_mode) and not source_file(Path(name)):
                    skipped += 1
                    continue
                safe_path(name)
                if stat.S_ISDIR(before.st_mode):
                    child = os.open(item.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        copy(child, name + "/", entry)
                    finally:
                        os.close(child)
                    continue
                require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                        "目录中有链接或特殊文件，请改用只含程序和资源的独立发布目录。")
                total += before.st_size
                require(not cargo or total <= 64 * MIB, "源码和资源最多 64 MiB。")
                desc = os.open(item.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(desc, "rb") as src:
                    now = os.fstat(desc)
                    require(stat.S_ISREG(now.st_mode) and now.st_nlink == 1 and os.path.samestat(before, now),
                            "目录已发生变化，请重新选择。")
                    digest = hashlib.sha256()
                    with entry.open("xb") as dst:
                        copy_package(src, dst, before.st_size, target, digest)
                        require(os.fstat(desc).st_mtime_ns == before.st_mtime_ns,
                                "文件已变化，请重新选择项目目录。")
                entry.chmod(0o644)
                hashes[name] = digest.hexdigest()
    with directory_fd(path) as fd:
        copy(fd, "", dest)
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return skipped, fingerprint


def valid_args(values):
    require(isinstance(values, list) and len(values) <= 32 and all(
        isinstance(arg, str) and re.fullmatch(r"[-a-zA-Z0-9._:=/@+,]{1,256}", arg.replace("{port}", "12345"))
        for arg in values), "启动参数每行一个，限 32 项。可用 {port}，不支持引号、空格或 Shell 指令。")
    return values


def sha_file(file):
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 256), b""):
            digest.update(block)
    return digest.hexdigest()


def describe(folder, entry="", inspecting=False):
    candidates, manifests, sources, fronts, dirs = [], [], False, [], []
    for path in folder.rglob("*"):
        relative = path.relative_to(folder).as_posix()
        if path.is_dir():
            dirs.append(relative)
        elif path.name == "rustsite.json":
            manifests.append(path)
        elif path.name == "Cargo.toml":
            sources = True
        elif path.name == "index.html" and path.parent != folder:
            fronts.append(path.parent.relative_to(folder).as_posix())
        elif ".so" not in path.name and elf(path).startswith(b"\x7fELF"):
            candidates.append(relative)
    require(candidates or not sources, "这是 Rust 源码。请在宝塔文件中解压，再选择含 Cargo.toml 的源码根目录。")
    require(candidates, "未找到 Linux 可执行文件。请选择编译后的程序，不能直接使用 .rs 源码、Windows EXE 或脚本。")
    require(len(candidates) <= 128, "程序文件过多，请先整理发布目录。")
    meta = {}
    default = candidates[0] if len(candidates) == 1 else ""
    require(len(manifests) <= 1, "请只保留一份 rustsite.json。")
    if manifests:
        manifest = manifests[0]
        meta = quick.read(manifest)
        if "app" in meta:
            require(manifest.parent == folder, "请将应用清单放在 ZIP 根目录。")
        default = manifest.parent.joinpath(*safe_path(meta["entry"])).relative_to(folder).as_posix()
        require(default in candidates, "找不到发布说明中指定的 Linux 程序。")
        manifest.unlink()
    version = meta.get("version", "")
    require(isinstance(version, str) and len(version) <= 48 and (not version or version.isprintable()),
            "请使用 48 个字符以内的版本名。")
    selected = entry or default
    info = {"entry": selected, "args": valid_args(meta.get("args", [])) if selected == default else [],
            "version": version, "health": meta.get("health", "") if selected == default else ""}
    if "app" in meta:
        require(default == selected, "快捷安装包的入口由清单指定。")
        info["app"] = meta["app"]
    if inspecting:
        return dict(info, entries=sorted(candidates), fronts=sorted(fronts), dirs=sorted(dirs))
    require(isinstance(selected, str) and selected in candidates, "发现多个程序，请在「运行文件」选择要启动的 Linux 程序。")
    require(re.fullmatch(r"[a-zA-Z0-9_+./-]+", selected), "运行文件及其上级目录请使用英文、数字、点、横线或下划线。")
    binary = folder / selected
    header = elf(binary)
    machine = {"x86_64": 62, "aarch64": 183}.get(platform.machine())
    require(len(header) == 20 and header[4:7] == b"\x02\x01\x01"
            and struct.unpack("<H", header[16:18])[0] in (2, 3)
            and struct.unpack("<H", header[18:])[0] == machine,
            "程序架构不匹配，请索取 Linux %s 64 位版本。" % platform.machine())
    binary.chmod(0o755)
    info["sha256"] = sha_file(binary)
    return info

def key_for(domain):
    return "brs-" + hashlib.sha256(domain.encode()).hexdigest()[:16]


def choose_port(requested, used):
    require(type(requested) is int and (requested == 0 or 1024 <= requested <= 65535),
            "端口需在 1024 到 65535 之间，留空即可自动分配。")
    for _ in range(64):
        number = requested or (18000 + secrets.randbelow(12000))
        if number in used:
            continue
        with socket.socket() as test:
            try:
                test.bind(("127.0.0.1", number))
                return number
            except OSError:
                if requested:
                    break
    raise Problem("端口已被占用，请选择自动分配或更换端口。")


def configure(release, options, previous):
    path = options.get("health") or release.get("health") or previous.get("health") or "/"
    require(isinstance(path, str) and re.fullmatch(r"/[a-zA-Z0-9._~/-]{0,180}", path)
            and not path.startswith("//") and ".." not in path, "检查路径需以 / 开头，例如 /health。")
    env = previous.get("env", {}).copy()
    changes = options.get("env", {})
    require(isinstance(changes, dict) and len(changes) <= 64, "最多支持 64 项环境变量。")
    for name, value in changes.items():
        require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", name)
                and name not in RESERVED and not name.startswith(("LD_", "DYLD_", "SYSTEMD_", "LISTEN_")),
                "变量名不能以数字开头或包含特殊字符。端口、监听地址和系统变量由插件管理。")
        if value is None:
            env.pop(name, None)
        else:
            require(isinstance(value, str) and len(value) <= 4096 and
                    not re.search(r"[\x00-\x1f\x7f]", value), "变量值不支持换行或控制字符，最多 4096 字符。")
            env[name] = value
    require(len(env) <= 64, "最多支持 64 项环境变量。")
    return dict(release, env=env, health=path)


def runtime_options(release, options, previous, kind, web):
    mode = options.get("check", previous.get("check", "http"))
    require(mode in ("http", "tcp", "worker") and (kind == "project" or mode == "http"),
            "网站需要 HTTP 检查。独立项目还可选择 TCP 或后台进程检查。")
    require(not release.get("sample") or mode != "worker", "后台进程请选用自己的常驻程序，内置示例需要监听端口。")
    work = options.get("cwd", release.get("cwd", ""))
    require(isinstance(work, str), "请填写相对运行目录。")
    if work and work != ".":
        safe_path(work)
        require(re.fullmatch(r"[a-zA-Z0-9_+./-]+", work) and (web / work).is_dir(), "运行目录不存在，请填写项目内的相对路径或留空。")
    args = valid_args(options.get("args", release.get("args", [])))
    require(mode != "worker" or not any("{port}" in arg for arg in args), "后台进程不分配端口，请移除 {port} 参数。")
    boot = options.get("boot", previous.get("boot", True))
    restart = options.get("restart", previous.get("restart", "on-failure"))
    require(type(boot) is bool and restart in ("no", "on-failure", "always"), "请检查开机启动及重启策略。")
    memory = options.get("memory", previous.get("memory", 0))
    cpu = options.get("cpu", previous.get("cpu", 0))
    require(type(memory) is int and (not memory or 16 <= memory <= 1048576), "内存限制最小为 16 MiB，留空表示不限。")
    require(type(cpu) is int and 0 <= cpu <= 6400, "CPU 配额应为 1 到 6400，留空表示不限。")
    return dict(release, check=mode, args=args, cwd=work, boot=boot, restart=restart,
                memory=memory, cpu=cpu)


def is_site(record):
    return record.get("kind", "website") == "website"


def check_running(system, domain, release):
    status = system.status()
    pid = status.get("MainPID", "")
    mode = release.get("check", "http")
    if status.get("ActiveState") != "active" or not pid.isdigit() or int(pid) < 2:
        return {"healthy": False, "code": 0}
    listening = owns_listener(pid, release["port"])
    if mode == "worker":
        return {"healthy": True, "code": 0, "pid": pid}
    if not listening:
        return {"healthy": False, "code": 0}
    if mode == "tcp":
        return {"healthy": True, "code": 0, "pid": pid}
    code = http_status(domain, release["port"], release["health"])
    return {"healthy": 200 <= code < 400, "code": code, "pid": pid}


def environment(key, release):
    port = str(release["port"])
    addr = "127.0.0.1:" + port
    values = dict(release["env"], DATA_DIR="/var/lib/" + key)
    if release.get("check") != "worker":
        values.update(PORT=port, HOST="127.0.0.1", ADDR=addr, BIND_ADDR=addr,
                      ROCKET_ADDRESS="127.0.0.1", ROCKET_PORT=port)
    # EnvironmentFile uses double-quoted shell-style escaping, without shell expansion.
    return "".join('%s="%s"\n' % (k, re.sub(r'([\\"])', r'\\\1', v)) for k, v in values.items())


def service(key, directory, release, slot="a"):
    suffix = "-b" if slot == "b" else ""
    runtime = key + suffix
    program = "/run/" + runtime + "/app/" + release["entry"]
    args = [v.replace("{port}", str(release["port"])) for v in release["args"]]
    cwd = os.path.dirname(program)
    if release.get("cwd"):
        cwd = "/run/" + runtime + "/app" + ("" if release["cwd"] == "." else "/" + release["cwd"])
    limits = []
    if release.get("memory"):
        limits.append("MemoryMax=%dM" % release["memory"])
    if release.get("cpu"):
        limits.append("CPUQuota=%d%%" % release["cpu"])
    return """# RustSite {key}
[Unit]
Description=Baota Rust project {key}
After=network.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=exec
DynamicUser=yes{user}
StateDirectory={key}
StateDirectoryMode=0700
RuntimeDirectory={runtime}
RuntimeDirectoryMode=0750
BindReadOnlyPaths={folder}/releases/{version}/web:/run/{runtime}/app
WorkingDirectory={cwd}
EnvironmentFile={folder}/environment{suffix}
ExecStart=/usr/bin/env {command}
Restart={restart}
{limits}
RestartSec=3
TimeoutStopSec={stop}
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectHome=yes
ProtectSystem=strict
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictNamespaces={namespaces}
LockPersonality=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
InaccessiblePaths=-/www
TasksMax=256
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
""".format(key=key, folder=directory, version=release["id"], cwd=cwd,
           runtime=runtime, suffix=suffix, user="\nUser=" + key if suffix else "",
           stop=30 if quick.update_policy(release) else 10,
           restart=release.get("restart", "on-failure"), limits="\n".join(limits),
           namespaces="user pid net" if release.get("browserSandbox") is True else "yes",
           command=" ".join([program] + args))


def owns_listener(pid, port):
    """Check that the health response will come from this unit's main process."""
    if not pid.isdigit() or int(pid) < 2:
        return False
    try:
        sockets = {os.readlink(fd) for fd in Path("/proc", pid, "fd").iterdir()
                   if fd.is_symlink()}
        ready = False
        for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
            if not table.exists():
                continue
            with table.open() as stream:
                next(stream)
                for line in stream:
                    row = line.split()
                    if row[3] != "0A" or ("socket:[%s]" % row[9]) not in sockets:
                        continue
                    ip, number = row[1].split(":")
                    require(ip in ("0100007F", "00000000000000000000000001000000"),
                            "程序监听了对外地址，已停止。请提供方改为只监听 127.0.0.1。")
                    if ip == "0100007F" and int(number, 16) == port:
                        ready = True
        return ready
    except (OSError, StopIteration, IndexError):
        return False


def http_status(domain, port, path, timeout=1):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        client.request("GET", path, headers={"Host": domain, "Connection": "close"})
        return client.getresponse().status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        client.close()


class System:
    def __init__(self, directory, slot="a"):
        self.slot = slot
        suffix = "-b" if slot == "b" else ""
        self.env = directory / ("environment" + suffix)
        self.directory = directory
        self.key = directory.name
        self.name = self.key + suffix + ".service"
        self.unit = UNITS / self.name

    def check(self):
        require(not self.unit.is_symlink() and
                (not self.unit.exists() or self.unit.read_bytes().startswith(
                    ("# RustSite " + self.key + "\n").encode())), "服务名冲突，已保留原服务。")

    def status(self):
        text = run("systemctl", "show", self.name, "--property=MainPID,ActiveState,UnitFileState,MemoryCurrent,NRestarts",
                   check=False)
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def start(self, release):
        self.check()
        write(self.env, environment(self.key, release))
        write(self.unit, service(self.key, self.directory, release, self.slot), 0o644)
        run("systemctl", "daemon-reload")
        run("systemctl", "reset-failed", self.name, check=False)
        run("systemctl", "restart", self.name, timeout=STOP_TIMEOUT if quick.update_policy(release) else 20)

    def enable(self):
        run("systemctl", "enable", self.name)

    def disable(self):
        run("systemctl", "disable", self.name)

    def stop_async(self):
        self.check()
        run("systemctl", "stop", "--no-block", self.name)

    def stop(self, remove=False):
        self.check()
        if self.unit.exists():
            run("systemctl", "disable", "--now", self.name, timeout=STOP_TIMEOUT)
            if remove:
                if self.status().get("ActiveState") == "failed":
                    run("systemctl", "reset-failed", self.name, check=False)
                self.unit.unlink()
                run("systemctl", "daemon-reload")
        if remove:
            remove_file(self.env)

    def healthy(self, domain, release):
        deadline = time.monotonic() + 10
        code, last, since = 0, None, 0
        while time.monotonic() < deadline:
            result = check_running(self, domain, release)
            code = result["code"]
            if result["healthy"]:
                if release.get("check") != "worker":
                    return
                if last != result["pid"]:
                    last, since = result["pid"], time.monotonic()
                elif time.monotonic() - since >= 2:
                    return
            else:
                last = None
                if self.status().get("ActiveState") == "failed":
                    break
            time.sleep(.35)
        if code:
            raise Problem("检查路径返回 HTTP %d，请填写正常页面的路径。" % code)
        if release.get("check") == "worker":
            raise Problem("后台程序未能持续运行，请检查启动参数和日志。一次性命令请使用宝塔计划任务。")
        raise Problem("程序未在指定端口就绪。请确认 Linux 版本、端口和必填配置，或查看运行日志。")

    def logs(self):
        units = [self.key + ".service", self.key + "-b.service"] if hasattr(self, "slot") else [self.name]
        return run("journalctl", *("--unit=" + name for name in units), "--no-pager", "-n", "100", "-o",
                   "short-iso", check=False)[-32000:]


def proxy(key, port):
    # BT inserts extension/*.conf before the default JS/image regex locations.
    # Preserve the built-in .well-known certificate validation route.
    body = """location ~ ^/(?![.]well-known(?:/|$)) {
    if ($uri ~ "/[.]") { return 404; }
    proxy_pass http://127.0.0.1:%d;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $brs_connection;
    proxy_read_timeout 300s;
    proxy_buffering off;
}
""" % port if port else """location ~ ^/(?![.]well-known(?:/|$)) { return 503; }
"""
    return "# RustSite " + key + "\n" + (
        'set $brs_connection close;\nif ($http_upgrade != "") { set $brs_connection upgrade; }\n'
        if port else "") + body


# Only an explicitly chosen static build directory is copied out of private storage.
PUBLIC_EXT = set(("html htm js mjs css json webmanifest xml txt wasm ico webp avif svg png jpg jpeg gif "
                  "bmp mp3 mp4 ogg webm wav woff woff2 otf ttf eot pdf").split())


# Source import is intentionally narrower than a binary release. Source trees are
# never mounted in a service. Only runtime assets and the verified binary survive.
RUNTIME_ASSETS = {"dist", "public", "static", "assets", "templates"}
CARGO_NAME = r"[A-Za-z0-9_][A-Za-z0-9_-]{0,95}"
JOB_LIMIT = 1800


def source_file(path):
    if path.name in ("Cargo.toml", "README.md") or path.as_posix() in ("Cargo.lock", "rustsite.json") or path.suffix == ".rs":
        return True
    return (any(p in RUNTIME_ASSETS for p in path.parts[:-1]) and
            path.suffix[1:].lower() in (PUBLIC_EXT | {"tera", "hbs", "j2"}) and
            not re.search(r"(?i)^(credentials?|secrets?|config|settings|package(-lock)?|composer|auth|tokens?)\.", path.name))


def has_manifest(value):
    path, _ = valid_dir(value)
    with directory_fd(path) as fd:
        try:
            return stat.S_ISREG(os.stat("Cargo.toml", dir_fd=fd, follow_symlinks=False).st_mode)
        except FileNotFoundError:
            return False


def builder(root):
    # Opt-in on each installation. The panel/browser cannot choose an SSH destination.
    path = root / "builder.json"
    try:
        attrs = path.lstat()
        if (not stat.S_ISREG(attrs.st_mode) or attrs.st_uid != os.geteuid()
                or attrs.st_mode & 0o077 or platform.machine() != "x86_64"):
            return ""
        host = json.loads(path.read_text("utf8"))["sshAlias"]
        return host if isinstance(host, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", host) else ""
    except (OSError, ValueError, TypeError, KeyError):
        return ""


def cargo_manifest(path):
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise Problem("识别 Rust 源码需要面板 Python 3.11 或 tomli，仍可使用成品包。")
    require(path.stat().st_size <= 2 * MIB, "Cargo 清单或锁文件过大。")
    try:
        return tomllib.loads(path.read_text("utf8"))
    except (ValueError, RecursionError):
        raise Problem("无法读取 %s，请检查 TOML 格式与编码。" % path.name)


def check_dependencies(data):
    # Do not let a manifest select a different network source during dependency fetch.
    if isinstance(data, dict):
        for key, value in data.items():
            require(key not in ("git", "registry-index", "registry", "registries") or
                    not isinstance(value, str), "自动编译只支持 crates.io 及目录内的依赖，请移除 Git 或私有源。")
            if key == "path" and isinstance(value, str):
                require(not value.startswith(("/", "\\")) and "\\" not in value, "依赖路径需位于所选目录内。")
            check_dependencies(value)
    elif isinstance(data, list):
        for child in data:
            check_dependencies(child)


def cargo_info(tree, skipped, fingerprint):
    import fnmatch
    paths = sorted(p for p in tree.rglob("*") if p.is_file())
    names = [p.relative_to(tree).as_posix() for p in paths]
    require("Cargo.toml" in names, "请选择包含 Cargo.toml 的 Rust 源码目录。")
    lock = "Cargo.lock" in names
    entries, targets, preferred = [], {}, []
    try:
        root = cargo_manifest(tree / "Cargo.toml")
        workspace = root.get("workspace", {})
        include = workspace.get("members", [])
        exclude = workspace.get("exclude", [])
        require(isinstance(include, list) and isinstance(exclude, list) and
                all(isinstance(s, str) and not s.startswith("/") and ".." not in s.split("/")
                    for s in include + exclude), "工作区成员需位于所选目录内。")
        for p, name in zip(paths, names):
            data = p.read_bytes()
            require(not re.search(rb"(?i)-----BEGIN [\w ]*PRIVATE KEY-----|://[^/\s:]+:[^/\s]+@|"
                                  rb"""(?i:\b(?:api_key|access_token|password|secret_key)\b)\s*[:=]\s*["'][^"']{8,}["']""", data),
                    "发现疑似凭据，请改用运行环境变量，清理后重新识别。")
            if p.name == "Cargo.lock":
                require(all(x.get("source", "registry+https://github.com/rust-lang/crates.io-index") ==
                            "registry+https://github.com/rust-lang/crates.io-index"
                            for x in cargo_manifest(p).get("package", [])), "锁文件含非 crates.io 来源。")
            if p.name != "Cargo.toml":
                continue
            doc = cargo_manifest(p)
            check_dependencies(doc)
            base = p.parent
            rel = base.relative_to(tree).as_posix()
            matches = lambda patterns: any(fnmatch.fnmatchcase(rel, (pat[2:] if pat.startswith("./") else pat).rstrip("/")) for pat in patterns)
            if "package" not in doc or (base != tree and (not matches(include) or matches(exclude))):
                continue
            package = doc["package"]
            pkg = package["name"]
            require(re.fullmatch(CARGO_NAME, pkg), "自动编译的包名须使用英文、数字、横线或下划线。")
            bins = {}
            if package.get("autobins", True):
                if (base / "src/main.rs").is_file():
                    bins[pkg] = "src/main.rs"
                for child in (base / "src/bin").glob("*"):
                    if child.is_file() and child.suffix == ".rs":
                        bins[child.stem] = "src/bin/" + child.name
                    elif (child / "main.rs").is_file():
                        bins[child.name] = "src/bin/" + child.name + "/main.rs"
            for target in doc.get("bin", []):
                binary = target["name"]
                bins[binary] = target.get("path", bins.get(binary, "src/main.rs"))
            for binary, path in bins.items():
                require(re.fullmatch(CARGO_NAME, binary) and isinstance(path, str) and path.endswith(".rs")
                        and not path.startswith("/") and ".." not in path.split("/") and (base / path).is_file(),
                        "启动目标名称或 .rs 路径无效，请检查 [[bin]] 配置。")
                key = pkg + "/" + binary
                require(key not in targets and len(entries) < 128, "工作区的启动目标重名或超过 128 个。")
                entries.append(key)
                targets[key] = (base / path).relative_to(tree).as_posix()
                if package.get("default-run") == binary and base == tree:
                    preferred.append(key)
    except (AttributeError, ValueError, TypeError, KeyError, RecursionError):
        raise Problem("无法识别 Cargo 项目，请检查 package、workspace 和 bin 的格式。")
    require(entries, "没找到可运行的 Rust 程序。请选择含 src/main.rs、src/bin 或 [[bin]] 的项目，纯库不能直接启动。")
    fronts = [name.rsplit("/", 1)[0] for name in names if name.endswith("/index.html")]
    return {"cargo": True, "locked": lock, "entries": sorted(entries), "targets": targets,
            "entry": entries[0] if len(entries) == 1 else preferred[0] if len(preferred) == 1 else "",
            "files": names, "skipped": skipped, "fingerprint": fingerprint, "fronts": fronts,
            "dirs": sorted({d.as_posix() for name in names if runtime_asset(name)
                            for d in Path(name).parents if d != Path(".")}), "args": [], "version": "", "health": ""}


def runtime_asset(name):
    file = Path(name)
    return file.name not in ("README.md", "Cargo.toml", "Cargo.lock", "rustsite.json") and file.suffix != ".rs" and source_file(file)


def application_file(root, options):
    ticket = options.get("ticket")
    require(isinstance(ticket, str) and re.fullmatch("[a-f0-9]{32}", ticket), "上传编号无效。")
    path = root / "uploads" / ticket
    require(path.is_file() and not path.is_symlink() and type(options.get("size")) is int
            and path.stat().st_size == options["size"], "上传已过期或不完整，请重新上传。")
    return path


def application_tree(root, options, dest):
    """Check exactly the same files at preview, consent and handoff to the worker."""
    directory = options.get("sourceDir")
    require(bool(directory) != bool(options.get("ticket")), "请选择一个应用 ZIP 或服务器目录。")
    skipped = 0
    if directory:
        skipped, fingerprint = snapshot(directory, dest, cargo=has_manifest(directory))
    else:
        source = application_file(root, options)
        require(zipfile.is_zipfile(source), "请选择应用 ZIP。单个程序请使用「添加站点」。")
        unpack(source, dest, raw=True)
        fingerprint = ""
    require(not (dest / "rustsite/info.json").exists()
            and not any(p.name.lower() in ("rustsite.zip", "rustsite_main.py") for p in dest.rglob("*")),
            "请不要把管理器和应用放在一起。请从应用开发者的发布页下载独立应用 ZIP。")
    meta = quick.read(dest / "rustsite.json")
    require("app" in meta, "此包没有快捷安装声明。旧版发布包可从「添加站点」导入。")
    args = valid_args(meta.get("args", []))
    require(meta["app"]["check"] != "worker" or not any("{port}" in arg for arg in args),
            "后台程序不分配端口，请移除 {port}。")
    if (dest / "Cargo.toml").is_file():
        files = {f.relative_to(dest).as_posix(): f for f in dest.rglob("*") if f.is_file()}
        require(sum(f.stat().st_size for f in files.values()) <= 64 * MIB
                and all(source_file(Path(n)) and not any(p.lower() in (
                    "target", "node_modules", "uploads", "upload", "data", "backup", "backups",
                    "logs", "secrets", "credentials", "private", "cache") for p in Path(n).parts[:-1])
                        for n in files), "源码包只能包含允许的 Cargo 源码和静态资源，最多 64 MiB。")
        hashes = {name: sha_file(path) for name, path in files.items()}
        fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        info = cargo_info(dest, skipped, fingerprint)
        require(info["locked"], "快捷安装源码包需要 Cargo.lock。请让开发者提供锁文件或成品包。")
        matches = [entry for entry in info["entries"] if entry.split("/")[1] == meta["entry"]]
        require(len(matches) == 1, "请将 entry 设为唯一的 Cargo 二进制目标名。")
        info.update(app=meta["app"], entry=matches[0], args=args, version=meta["version"],
                    health=meta.get("health", "/"), builder=bool(builder(root)))
    else:
        require(not any(dest.rglob("Cargo.toml")), "源码包需要把 Cargo.toml 放在根目录。")
        if not directory:
            fingerprint = sha_file(source)
        info = describe(dest)
        info.update(fingerprint=fingerprint, cargo=False)
    return info


def check_application(info, options, old):
    app = info["app"]
    require(options.get("fingerprint") == info["fingerprint"], "应用文件已变化，请重新识别。")
    website = options["kind"] == "website"
    require(app["access"] in ("both", "website" if website else "internal"),
            "此应用不支持所选访问方式。请检查域名或内部服务设置。")
    if old:
        quick.upgrade(old["current"], app, info["version"], old.get("rustidc", False))
    else:
        quick.parameters(app, options.get("inputs", {}), options.get("database"))


def app_summary(record):
    current = record["current"]
    if current.get("app"):
        return current["app"]
    if record.get("rustidc"):  # v2.7 records have no manifest. Never reload the bundled archive.
        return {"id": "rustidc", "name": "RustIDC", "access": "website", "adminPath": "/console/#/admin"}
    return None


def build_options(options):
    require(options.get("trusted") is True and options.get("allowBuild") is True and
            not options.get("sample"), "请确认源码和依赖可信，并允许发送到远程构建节点。")
    if options.get("ticket"):
        require(options.get("op") in ("appInstall", "appUpdate") and not options.get("sourceDir"),
                "源码 ZIP 仅支持快捷安装。")
    else:
        valid_dir(options.get("sourceDir"))
    require(re.fullmatch(r"[0-9a-f]{64}", str(options.get("fingerprint"))) and
            re.fullmatch(CARGO_NAME + "/" + CARGO_NAME, str(options.get("entry"))),
            "请重新识别源码目录并选择启动目标。")
    features = options.get("features", [])
    require(isinstance(features, list) and len(features) <= 32 and
            all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_+.-]{0,63}", x)
                for x in features) and type(options.get("noDefault", False)) is bool,
            "Cargo 特性名请用逗号分隔，最多 32 项，不支持命令行参数。")


def build_status(root):
    record = root / "build.json"
    if not record.is_file():
        return None
    status = json.loads(record.read_text("utf8"))
    if not status["done"] and time.time() - status["started"] > 15:
        unit = "brs-cargo-" + status["id"]
        live = run("systemctl", "show", unit, "-p", "ActiveState", "--value", check=False)
        if live not in ("active", "activating", "deactivating", "reloading"):
            status = json.loads(record.read_text("utf8"))
            if not status["done"]:
                status.update(done=True, success=False, message="编译任务中断或超时，请核对运行状态后重试。")
    return status


def start_build(root, options, domain):
    build_options(options)
    require(builder(root), "尚未配置远程构建节点，请先在服务端完成构建节点配置。")
    old = build_status(root)
    require(not old or old["done"], "已有源码任务在执行，点项目列表的「编译任务」查看进度。")
    if old and re.fullmatch("[a-f0-9]{24}", old["id"]):
        shutil.rmtree(root / ("job-" + old["id"]), ignore_errors=True)
    available(root, CARGO_RESERVE)
    job = secrets.token_hex(12)
    work = root / ("job-" + job)
    work.mkdir(mode=0o700)
    status = {"id": job, "domain": domain, "started": int(time.time()), "done": False, "success": False,
              "target": options["entry"], "stage": "source", "message": "正在检查所选源码和启动目标…"}
    try:
        write(work / "request.json", json.dumps(options))
        write(root / "build.json", json.dumps(status))
        run("systemd-run", "--quiet", "--collect", "--unit=brs-cargo-" + job,
            "--property=RuntimeMaxSec=%d" % JOB_LIMIT, "--property=UMask=0077",
            "--property=WorkingDirectory=" + str(PANEL), "--property=StandardOutput=null",
            "--property=StandardError=null", PANEL / "pyenv/bin/python", "-IB",
            Path(__file__).with_name("cargo_job.py"), job)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        status.update(done=True, message="无法创建编译任务，请检查 systemd 和面板 Python。")
        write(root / "build.json", json.dumps(status))
        raise Problem(status["message"])
    return {"build": status}


def frontend(directory, web, release, options, kind):
    front = options.get("frontend", "")
    if not front:
        return
    require(kind == "website" and isinstance(front, str), "仅网站可选择前端静态目录。")
    origin = web.joinpath(*safe_path(front))
    require((origin / "index.html").is_file() and origin not in (web / release["entry"]).parents,
            "前端目录必须有 index.html，且不能包含启动文件。")
    prefix = options.get("prefix", "/api")
    require(isinstance(prefix, str) and re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", prefix)
            and len(prefix) <= 80, "接口前缀应类似 /api 或 /api/v1，不能以 / 结尾。")
    files = [p for p in origin.rglob("*") if p.is_file()]
    for p in files:
        require(p.suffix[1:].lower() in PUBLIC_EXT and not elf(p).startswith(b"\x7fELF") and
                p.name.lower() not in ("package.json", "package-lock.json", "composer.json", "credentials.json"),
                "前端目录包含非公开资源。请只选择构建输出（如 dist），移除程序、密钥、源码与配置。")
    target = public_path(directory, release)
    available(directory, sum(p.stat().st_size for p in files))
    for root in (target.parent.parent, target.parent, target):
        if not root.exists():
            root.mkdir(mode=0o755)
            root.chmod(0o755)
        require(root.is_dir() and not root.is_symlink() and root.stat().st_uid == os.geteuid()
                and root.stat().st_mode & 0o022 == 0, "静态发布目录权限异常，已暂停操作。")
    for p in files:
        out = target / p.relative_to(origin)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as dst, p.open("rb") as src:
            shutil.copyfileobj(src, dst)
        out.chmod(0o644)
    for p in target.rglob("*"):
        if p.is_dir():
            p.chmod(0o755)
    release.update(frontend=front, prefix=prefix, spa=options.get("spa", True) is True,
                   strip=options.get("strip") is True)


def public_path(directory, release):
    return directory.parent.with_name(directory.parent.name + "-public") / directory.name / release["id"]


def route_config(directory, release, port):
    if not port or not release.get("frontend"):
        config = proxy(directory.name, port)
        if port and release.get("https_only"):
            # Never serve a login form over HTTP, including while ACME is pending.
            config = config.replace("    proxy_pass ", "    if ($scheme = http) { return 403; }\n    proxy_pass ")
        return config
    root = public_path(directory, release)
    require((root / "index.html").is_file() and re.fullmatch(r"[/A-Za-z0-9._-]+", str(root)),
            "没有找到前端发布目录，请检查发布内容。")
    prefix = release["prefix"]
    match = "location ~ ^" + prefix + "(?:/|$) {"
    if release["strip"]:
        match += "\n    rewrite ^" + prefix + "(?:/(.*))?$ /$1 break;"
    body = proxy(directory.name, port).replace("location ~ ^/(?![.]well-known(?:/|$)) {", match)
    return body + """location ~ ^/(?![.]well-known(?:/|$)) {
    if ($uri ~ "/[.]") { return 404; }
    root %s;
    index index.html;
    try_files $uri $uri/ %s;
}
""" % (root, "/index.html" if release["spa"] else "=404")


class Baota:
    def __init__(self, public):
        self.public = public
        self.vhost = PANEL / "vhost/nginx"
        self.webroot = Path("/www/wwwroot")

    def platform(self):
        return {"panel": self.public.version(), "arch": platform.machine(),
                "nginx": self.public.GetWebServer() == "nginx" and NGINX.is_file(),
                "systemd": Path("/run/systemd/system").is_dir() and bool(shutil.which("systemctl")),
                "sample": SAMPLE.is_file() and platform.machine() == "x86_64"}

    def mysql_info(self):
        available(self.store, 64 * MIB)
        try:
            rows = self.public.get_mysql_obj_by_sid(0).query(
                "SELECT VERSION(), @@port, @@default_storage_engine, @@datadir")
            version, port, engine, datadir = rows[0]
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)", str(version))
            require(match and "mariadb" not in str(version).lower(), "请安装 MySQL 8.4，暂不支持 MariaDB。")
            parts = tuple(map(int, match.groups()))
            require(parts[:2] in ((8, 0), (8, 4)) or (parts[:2] == (5, 7) and parts[2] >= 43),
                    "一键安装支持 MySQL 8.4、8.0 或 5.7.43 以上的 5.7 版本。新站建议 8.4。")
            require(int(port) == 3306 and str(engine).lower() == "innodb",
                    "请使用本机 3306 端口的 MySQL 和 InnoDB 引擎。")
            available(Path(datadir), 64 * MIB)
        except Problem:
            raise
        except Exception:
            raise Problem("连不上本机 MySQL。请到宝塔「数据库」检查服务与管理权限。")
        return match.group()

    def check_empty_database(self, db):
        try:
            sql = self.public.get_mysql_obj_by_sid(0)
            rows = sql.query("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='%s'" % db["name"])
            require(rows == [[0]], "请选择空数据库，不要使用已有站点的库。")
            import pymysql
            conn = pymysql.connect(host="127.0.0.1", port=3306, user=db["user"], password=db["password"],
                                   database=db["name"], connect_timeout=4, read_timeout=4)
            conn.close()
        except Problem:
            raise
        except Exception:
            raise Problem("数据库连接失败，请核对本机库名、专用账号、密码和访问权限。")

    def app_database(self, domain):
        # BT's creator recreates a local account. Exclude even users unknown to the panel.
        import database
        name = "rs" + secrets.token_hex(7)
        password = secrets.token_hex(20) + "Ax7!"
        try:
            mysql = self.public.get_mysql_obj_by_sid(0)
            rows = mysql.query("SELECT COUNT(*) FROM mysql.user WHERE User='%s'" % name)
            require(isinstance(rows, list) and rows and rows[0][0] == 0,
                    "未能确认新数据库账号可用，已停止创建。请检查 MySQL 权限。")
            args = self.public.to_dict_obj(dict(sid=0, name=name, db_user=name, password=password,
                                                codeing="utf8mb4", address="127.0.0.1", ps="RustSite " + domain))
            result = database.database().AddDatabase(args)
            require(isinstance(result, dict) and result.get("status") is True,
                    "未确认创建成功。请在宝塔「数据库」核查 %s 并检查 MySQL 权限。" % name)
        except Problem:
            raise
        except Exception:
            raise Problem("创建数据库未完成，请在宝塔「数据库」核查 %s。不要删除已有数据。" % name)
        return {"name": name, "user": name, "password": password}

    def app_https(self, record, options):
        domain = record["domain"]
        require(app_summary(record) and is_site(record) and record["mode"] == "running"
                and options.get("consent") is True and options.get("confirm") == domain,
                "请核对快捷安装的网站和域名，再同意申请免费证书。")
        info = self.web_info(record)
        require({d["name"] for d in info["domains"]} == {domain}, "多域名网站请改用「SSL 证书」管理。")
        if not info["enabled"]:
            self.website_action(record, "issue", dict(confirm=domain, consent=True, domains=[domain]))
            info = self.web_info(record)
        require(info["enabled"] and info["valid"] and domain in info["covered"],
                "证书尚未生效或不覆盖此域名，请检查「SSL 证书」。")
        if not info["forced"]:
            self.website_action(record, "https", dict(confirm=domain, enable=True))
        require(self.web_info(record)["forced"], "站点已保留，请在「SSL 证书」中检查强制 HTTPS。")
        return {"domain": domain, "https": True}

    def preflight(self, domain):
        require(not self.public.M("sites").where("name=?", (domain,)).count()
                and not self.public.M("domain").where("name=?", (domain,)).count()
                and not self.public.M("binding").where("domain=?", (domain,)).count()
                and all(not os.path.lexists(p) for p in (self.webroot / domain,
                        self.vhost / (domain + ".conf"), self.vhost / "extension" / domain)),
                "此域名、目录或配置已存在。为保护原网站，请使用尚未建站的域名。")
        run(NGINX, "-t")

    def create(self, domain):
        import panelSite
        self.preflight(domain)
        args = self.public.to_dict_obj({
            "webname": json.dumps({"domain": domain, "domainlist": [], "count": 0}),
            "path": str(self.webroot / domain), "type_id": 0, "type": "PHP", "version": "00",
            "port": "80", "ps": "Rust 站点 · " + domain, "ftp": "false", "sql": "false",
        })
        result = panelSite.panelSite().AddSite(args, multiple=1)
        require(isinstance(result, dict) and result.get("siteStatus") and result.get("siteId"),
                "宝塔建站未完成，请在网站列表核查该域名和目录。未删除任何宝塔网站。")
        return int(result["siteId"])

    def check(self, domain, site_id, key):
        current = self.public.M("sites").where("id=? AND name=? AND path=?",
            (site_id, domain, str(self.webroot / domain))).count()
        require(current == 1, "原宝塔网站已移除或变更，已停止修改，避免覆盖其他网站。")
        conf = self.vhost / (domain + ".conf")
        folder = self.vhost / "extension" / domain
        require(not conf.is_symlink() and conf.is_file() and folder.is_dir()
                and folder.resolve() == folder and re.search(
                    r"(?m)^\s*include\s+" + re.escape(str(folder) + "/*.conf") + r"\s*;",
                    conf.read_text("utf8")), "网站缺少宝塔 Nginx 扩展入口，请检查网站配置和运行状态。")
        target = folder / "rustsite.conf"
        require(not target.is_symlink() and (not target.exists() or target.read_bytes().startswith(
            ("# RustSite " + key + "\n").encode())), "检测到同名配置，已保留原文件。")
        return target

    def reload(self):
        run(NGINX, "-t")
        run(NGINX, "-s", "reload")

    def workers(self):
        prefix = NGINX.parent.parent
        pidfile = getattr(self, "pidfile", None)
        try:
            if not pidfile:
                config = (prefix / "conf/nginx.conf").read_text("utf8")
                match = re.search(r"(?m)^\s*pid\s+([^\s;]+)\s*;", config)
                pidfile = prefix / (match.group(1).strip("'\"") if match else "logs/nginx.pid")
            master = int(pidfile.read_text().strip())
            children = Path("/proc/%d/task/%d/children" % (master, master)).read_text().split()
            active = set()
            for pid in children:
                try:
                    title = Path("/proc", pid, "cmdline").read_bytes()
                except (FileNotFoundError, ProcessLookupError):
                    continue
                if title.startswith(b"nginx: worker process") and b"shutting down" not in title:
                    active.add(pid)
            require(active, "没有找到运行中的 Nginx worker。")
            return active
        except (ValueError, OSError):
            raise Problem("无法读取 Nginx 主进程或 worker，请检查 pid 文件。")

    def reloaded(self, before):
        deadline = time.monotonic() + RELOAD_TIMEOUT
        while time.monotonic() < deadline:
            try:
                current = self.workers()
                if current - before and not current.intersection(before):
                    return True
            except Problem:
                pass
            time.sleep(POLL)
        return False

    def proxy_health(self, record):
        domain = record["domain"]
        config = (self.vhost / (domain + ".conf")).read_text("utf8")
        # Sites bound only to a specific address are not reachable through loopback.
        ports = set(re.findall(r"(?:^|[;{}])\s*listen\s+(?:(?:0\.0\.0\.0|127\.0\.0\.1|\*|\[::\]):)?(\d+)(?=[\s;])", config, re.M))
        if not ports.intersection({"80", "443"}):
            return
        current = record["current"]
        path = current["health"]
        if current.get("frontend") and current.get("strip"):
            path = current["prefix"] + path
        if "443" in ports and ("80" not in ports or "HTTP_TO_HTTPS_START" in config or current.get("https_only")):
            client = http.client.HTTPSConnection(domain, 443, timeout=3, context=ssl._create_unverified_context())
            client._create_connection = lambda addr, timeout, *args: socket.create_connection(("127.0.0.1", 443), timeout)
            try:
                client.request("GET", path, headers={"Host": domain, "Connection": "close"})
                code = client.getresponse().status
            except (OSError, http.client.HTTPException):
                code = 0
            finally:
                client.close()
        else:
            code = http_status(domain, 80, path, timeout=3)
        require(code and code not in (502, 503, 504), "本机 Nginx 代理检查失败，请检查网站配置。")

    def route(self, record, port):
        domain = record["domain"]
        key = site_key(record)
        target = self.check(domain, record["site_id"], key)
        before = target.read_bytes() if target.exists() else None
        after = route_config(self.store / key, record["current"], port).encode() if port is not None else None
        if before == after:
            return False
        try:
            if after is None:
                target.unlink()
            else:
                write(target, after, 0o644)
            self.reload()
        except Exception:
            if before is None:
                remove_file(target)
            else:
                write(target, before, 0o644)
            try:
                self.reload()
            except Exception:
                raise Problem("已还原代理文件，但 Nginx 重载未确认，请先在宝塔检查配置。")
            raise Problem("代理配置未生效，已恢复原文件。请在宝塔检查 Nginx 配置。")

    def domains(self, record):
        rows = self.public.M("domain").where("pid=?", (record["site_id"],)).field("name,port").select()
        require(isinstance(rows, list), "宝塔域名信息暂不可用。")
        return sorted([{"name": d["name"], "port": int(d["port"])} for d in rows],
                      key=lambda d: (d["name"] != record["domain"], d["name"], d["port"]))

    def cert_paths(self, record, config):
        name = record["domain"]
        cert_base = self.vhost.parent / "cert"
        owned_dir = cert_base / name
        cert = owned_dir / "fullchain.pem"
        enabled = bool(re.search(r"(?m)^\s*ssl_certificate\s+", config))
        cert_match = re.search(r"(?m)^\s*ssl_certificate\s+(/[^;\s]+/fullchain\.pem);", config)
        if cert_match:
            candidate = Path(cert_match[1])
            if candidate.parent.parent == cert_base:
                cert = candidate
        owned = (not enabled) or (cert.parent == owned_dir)
        return cert, cert.with_name("privkey.pem"), owned, enabled

    def web_info(self, record):
        name = record["domain"]
        site_config(self, record)
        config = (self.vhost / (name + ".conf")).read_text("utf8")
        cert, _, owned, enabled = self.cert_paths(record, config)
        force = "HTTP_TO_HTTPS_START" in config
        result = {"enabled": enabled, "forced": force, "expiry": "", "notBefore": "", "valid": False,
                  "covered": [], "san": [], "issuer": "", "issuerO": "", "subject": "",
                  "certOwned": owned, "certDir": str(cert.parent),
                  "domains": self.domains(record) if record["site_id"] else [{"name": name, "port": 443}]}
        result["days"] = None
        if enabled and cert.is_file() and cert.resolve() == cert and cert.stat().st_size <= 1024 * 1024:
            try:
                meta = decode_cert_meta(cert)
                result.update(meta)
                names = set(meta["san"])
                for item in result["domains"]:
                    host = item["name"].lower()
                    if cert_covers(host, names) and host not in result["covered"]:
                        result["covered"].append(host)
            except (OSError, ValueError, KeyError):
                pass
        return result

    def find_acme_order(self, site_name, san_names=None):
        try:
            import acme_v2
            orders = acme_v2.acme_v2().get_order_list(self.public.to_dict_obj({}))
        except Exception:
            return None
        if not isinstance(orders, list):
            return None
        san_set = {x.lower() for x in (san_names or [])}
        best = None
        best_rank = (-1, -1)
        for item in orders:
            if not isinstance(item, dict) or item.get("status") != "valid" or not item.get("index"):
                continue
            doms = [str(d).lower() for d in (item.get("domains") or []) if isinstance(d, str)]
            if not doms:
                continue
            exact_san = bool(san_set and set(doms) == san_set)
            covers_site = cert_covers(site_name, set(doms))
            if not (exact_san or covers_site):
                continue
            rank = (2 if exact_san else 1, int(item.get("endtime") or 0))
            if rank > best_rank:
                best_rank = rank
                best = {
                    "index": str(item["index"]),
                    "domains": doms,
                    "authType": str(item.get("auth_type") or "http"),
                }
        return best

    def ssl_get(self, record):
        _, config = site_config(self, record)
        name, sid = record["domain"], record["site_id"]
        info = self.web_info(record)
        cert_file, key_file, owned, enabled = self.cert_paths(record, config)
        complex_conf = len(re.findall(r"(?m)^\s*server\s*\{", config)) != 1
        key_pem = csr_pem = ""
        if owned and enabled:
            for target, attr in ((key_file, "key"), (cert_file, "csr")):
                if target.is_file() and target.resolve() == target and target.stat().st_size <= 1024 * 1024:
                    text = target.read_text("utf8", "replace")
                    if attr == "key":
                        key_pem = text
                    else:
                        csr_pem = text
        names = []
        for item in info["domains"]:
            if item["name"] not in names:
                names.append(item["name"])
        covered_set = set(info["covered"])
        info.update({
            "site": name, "siteId": sid, "digest": config_digest(config),
            "complex": complex_conf,
            "uncovered": [d for d in names if d.lower() not in covered_set],
            "canModifyCert": bool(sid and owned and (not complex_conf or enabled)),
            "canToggleHttps": bool(sid and not complex_conf),
            "canClose": bool(sid and not complex_conf and enabled),
            "canIssue": bool(sid and not complex_conf),
            "key": key_pem, "csr": csr_pem,
            "acmeOrder": self.find_acme_order(name, info.get("san")) if (sid and owned) else None,
        })
        return info

    def ssl_save(self, record, key_pem, csr_pem, complex_conf=False):
        import panelSite
        name, sid = record["domain"], record["site_id"]
        path, before_conf = site_config(self, record)
        cert_file, key_file, owned, enabled = self.cert_paths(record, before_conf)
        require(sid and owned, "此入口使用共享证书或独立 Nginx 配置，已保护原证书文件。")
        require(isinstance(key_pem, str) and isinstance(csr_pem, str), "请提供有效的 KEY 与 PEM 证书内容。")
        key_pem, csr_pem = key_pem.strip(), csr_pem.strip()
        require(64 <= len(key_pem) <= 32768 and 64 <= len(csr_pem) <= 65536
                and "\x00" not in key_pem and "\x00" not in csr_pem,
                "证书或私钥内容长度异常或包含非法字符。")
        require("PRIVATE KEY" in key_pem and "BEGIN CERTIFICATE" in csr_pem,
                "请粘贴完整的 PEM 格式私钥（KEY）和证书链（CERTIFICATE）。")
        save_config(self, record, before_conf)
        cert_dir = cert_file.parent
        old_key = key_file.read_bytes() if key_file.is_file() and key_file.resolve() == key_file else None
        old_csr = cert_file.read_bytes() if cert_file.is_file() and cert_file.resolve() == cert_file else None
        if complex_conf:
            require(enabled, "多主机自定义 Nginx 配置暂不支持自动写入新 SSL 块，仅支持更新已配置的证书文件。")
            verify_cert_key_pair(key_pem, csr_pem)
            cert_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
            require(cert_dir.resolve() == cert_dir, "证书目录路径异常。")
            try:
                write(key_file, key_pem + "\n", 0o600)
                write(cert_file, csr_pem + "\n", 0o644)
                self.reload()
            except Exception as exc:
                if old_key is not None:
                    write(key_file, old_key, 0o600)
                if old_csr is not None:
                    write(cert_file, old_csr, 0o644)
                with contextlib.suppress(Exception):
                    self.reload()
                raise Problem(str(exc) if isinstance(exc, Problem) else "证书更新未通过 Nginx 检查，已恢复原证书。")
            return "证书已更新并重新加载 Nginx。"
        params = self.public.to_dict_obj({"siteName": name, "type": "1", "key": key_pem, "csr": csr_pem})
        result = panelSite.panelSite().SetSSL(params)
        if not (isinstance(result, dict) and result.get("status")):
            msg = result.get("msg", "") if isinstance(result, dict) else ""
            if isinstance(msg, str) and msg and len(msg) <= 200 and "<" not in msg:
                raise Problem("保存证书失败：" + msg)
            raise Problem("保存证书失败，请核对私钥与证书链是否匹配且完整。")
        require(self.web_info(record)["enabled"], "证书已写入，但未确认 SSL 生效，请刷新核对。")
        return "SSL 证书已保存并生效。"

    def ssl_close(self, record, options):
        import panelSite
        name, sid = record["domain"], record["site_id"]
        path, before_conf = site_config(self, record)
        require(sid and len(re.findall(r"(?m)^\s*server\s*\{", before_conf)) == 1,
                "多主机或独立 Nginx 配置请直接在宝塔配置文件中关闭 SSL，避免影响其他入口。")
        require(options.get("confirm") == name, "请先确认当前网站域名。")
        info = self.web_info(record)
        require(info["enabled"], "当前站点未部署 SSL 证书。")
        save_config(self, record, before_conf)
        mode = stat.S_IMODE(path.stat().st_mode)
        args = self.public.to_dict_obj({"siteName": name, "updateOf": "1"})
        result = panelSite.panelSite().CloseSSLConf(args)
        try:
            require(isinstance(result, dict) and result.get("status") is not False, "关闭 SSL 失败。")
            self.reload()
        except Exception:
            write(path, before_conf, mode)
            with contextlib.suppress(Exception):
                self.reload()
            raise Problem("关闭 SSL 后 Nginx 检查未通过，已恢复原配置。")
        require(not self.web_info(record)["enabled"], "未能确认已关闭 SSL，请刷新核对。")
        return "已关闭当前站点的 SSL。"

    def ssl_certs(self, record):
        info = self.web_info(record)
        name = record["domain"]
        site_domains = []
        for item in info["domains"]:
            if item["name"] not in site_domains:
                site_domains.append(item["name"])
        raw_items = []
        try:
            import panelSSL
            pssl = panelSSL.panelSSL()
            if hasattr(pssl, "get_cert_list"):
                res = pssl.get_cert_list(self.public.to_dict_obj({"search_name": "", "search_limit": "0", "force_refresh": "0"}))
                raw_items = res if isinstance(res, list) else (res.get("data") if isinstance(res, dict) else [])
        except Exception:
            raw_items = []
        if not raw_items:
            ssl_dir = self.vhost.parent / "ssl"
            if ssl_dir.is_dir() and ssl_dir.resolve() == ssl_dir:
                for folder in sorted(ssl_dir.iterdir()):
                    meta = folder / "info.json"
                    if folder.is_dir() and not folder.is_symlink() and meta.is_file():
                        with contextlib.suppress(OSError, ValueError):
                            entry = json.loads(meta.read_text("utf8"))
                            entry["_certName"] = folder.name
                            raw_items.append(entry)
        certs = []
        today = time.strftime("%Y-%m-%d")
        now = time.time()
        for item in raw_items or []:
            if not isinstance(item, dict):
                continue
            inner = item.get("info") if isinstance(item.get("info"), dict) else item
            dns = [str(d).lower() for d in (item.get("dns") or inner.get("dns") or []) if isinstance(d, str)]
            subject = str(item.get("subject") or inner.get("subject") or (dns[0] if dns else ""))
            not_after = str(item.get("not_after") or inner.get("notAfter") or "")
            days = item.get("endtime")
            if not_after and re.fullmatch(r"\d{4}-\d{2}-\d{2}", not_after):
                with contextlib.suppress(ValueError):
                    end_ts = time.mktime(time.strptime(not_after + " 23:59:59", "%Y-%m-%d %H:%M:%S"))
                    days = int((end_ts - now) // 86400)
            if not isinstance(days, int):
                days = -1 if (not_after and not_after < today) else 0
            valid = days >= 0
            dns_set = set(dns)
            matched = [d for d in site_domains if cert_covers(d, dns_set)]
            matches_primary = cert_covers(name, dns_set)
            ssl_hash = str(item.get("hash") or "")
            cert_name = str(item.get("_certName") or "")
            if not ssl_hash and not cert_name:
                continue
            certs.append({
                "hash": ssl_hash,
                "certName": cert_name,
                "subject": subject,
                "dns": dns,
                "issuer": str(inner.get("issuer") or ""),
                "issuerO": str(inner.get("issuer_O") or inner.get("issuer") or ""),
                "notAfter": not_after,
                "notBefore": str(inner.get("notBefore") or ""),
                "days": days,
                "valid": valid,
                "matchesPrimary": matches_primary,
                "matchedDomains": matched,
                "coveredCount": len(matched),
                "ps": str(item.get("ps") or ""),
            })
        certs.sort(key=lambda c: (not c["valid"], not c["matchesPrimary"], -c["coveredCount"], -c["days"], c["subject"]))
        return {"site": name, "domains": site_domains, "certs": certs}

    def ssl_deploy(self, record, options, complex_conf=False):
        import panelSSL
        name = record["domain"]
        require(options.get("confirm") == name, "请先确认当前网站域名。")
        ssl_hash = options.get("sslHash") or ""
        cert_name = options.get("certName") or ""
        args_dict = {}
        if ssl_hash:
            require(isinstance(ssl_hash, str) and re.fullmatch(r"[a-fA-F0-9]{16,64}", ssl_hash), "证书编号无效。")
            args_dict["ssl_hash"] = ssl_hash
        elif cert_name:
            require(isinstance(cert_name, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,180}", cert_name)
                    and ".." not in cert_name, "证书名称无效。")
            args_dict["certName"] = cert_name
        else:
            raise Problem("请选择证书夹中的有效证书。")
        cert = panelSSL.panelSSL().GetCert(self.public.to_dict_obj(args_dict))
        require(isinstance(cert, dict) and cert.get("privkey") and cert.get("fullchain"),
                "无法从证书夹读取所选证书，请刷新证书夹后重试。")
        self.ssl_save(record, cert["privkey"], cert["fullchain"], complex_conf=complex_conf)
        return "已从证书夹部署 SSL 证书。"

    def ssl_renew(self, record, options, complex_conf=False):
        import acme_v2
        name = record["domain"]
        require(options.get("confirm") == name, "请先确认当前网站域名。")
        info = self.web_info(record)
        order = self.find_acme_order(name, info.get("san"))
        requested = options.get("index")
        if requested:
            require(isinstance(requested, str) and re.fullmatch(r"[a-fA-F0-9]{16,64}", requested), "续签订单编号无效。")
            orders = acme_v2.acme_v2().get_order_list(self.public.to_dict_obj({}))
            matched = next((o for o in (orders or []) if isinstance(o, dict) and str(o.get("index")) == requested
                            and o.get("status") == "valid"), None)
            require(matched and cert_covers(name, {str(d).lower() for d in (matched.get("domains") or [])}),
                    "未找到与当前站点匹配的有效续签订单。")
            order_index = requested
        else:
            require(order, "当前证书没有可自动续签的 Let's Encrypt 订单，请使用「免费证书」重新申请或从「证书夹」部署。")
            order_index = order["index"]
        cert = acme_v2.acme_v2().renew_cert(order_index)
        require(isinstance(cert, dict) and cert.get("status") is True,
                "证书续签未完成，请检查域名解析、验证方式及宝塔 SSL 日志。")
        if cert.get("private_key") and cert.get("cert"):
            fullchain = cert["cert"].strip() + ("\n" + cert["root"].strip() if cert.get("root") else "")
            self.ssl_save(record, cert["private_key"], fullchain, complex_conf=complex_conf)
        return "证书已续签并重新部署。"

    def delete_site_wrapper(self, name, site_id):
        import panelSite
        args = self.public.to_dict_obj({"id": str(site_id), "webname": name, "path": "0"})
        client = panelSite.panelSite()
        try:
            res = client.DeleteSite(args, multiple=1)
        except TypeError:
            res = client.DeleteSite(args)
        require(isinstance(res, dict) and res.get("status") is not False, "删除宝塔站点包装失败，请刷新核对。")
        self.reload()

    def website_action(self, record, op, options):
        import panelSite
        name = record["domain"]
        info = self.web_info(record)
        require(record["mode"] != "detached", "请先恢复托管。")
        names = [item["name"] for item in info["domains"]]
        args = self.public.to_dict_obj({"id": str(record["site_id"]), "webname": name, "siteName": name,
                                        "port": "80"})
        client = panelSite.panelSite()
        if op in ("bind", "unbind"):
            req_port = options.get("port")
            alias, port = normalize_binding(options.get("alias"), req_port if req_port is not None else None)
            args.port = str(port)
            if op == "bind":
                args.domain = alias if port == 80 else "%s:%d" % (alias, port)
                require({"name": alias, "port": port} not in info["domains"]
                        and not self.public.M("domain").where("name=? AND port=?", (alias, port)).count()
                        and not self.public.M("binding").where("domain=?", (alias,)).count(),
                        "域名（%s）已被占用。" % args.domain)
                client.AddDomain(args)
                fresh = self.domains(record)
                require({"name": alias, "port": port} in fresh, "域名添加未生效，请刷新后重试。")
                return "已添加域名。"
            args.domain = alias
            require(options.get("confirm") in (alias, "%s:%d" % (alias, port))
                    and {"name": alias, "port": port} in info["domains"],
                    "请确认要删除的域名。")
            require(len(info["domains"]) > 1, "最后一项域名请走站点解绑流程。")
            client.DelDomain(args)
            fresh = self.domains(record)
            require({"name": alias, "port": port} not in fresh, "域名删除未生效，请刷新后重试。")
            return "已删除域名。"
        require(options.get("confirm") == name, "请先确认当前网站域名。")
        if op == "https":
            enable = options.get("enable")
            require(type(enable) is bool and enable != info["forced"], "HTTPS 跳转状态已变化，请刷新。")
            require(not enable or (info["enabled"] and info["valid"] and names and
                    set(names) <= set(info["covered"])), "请先为全部绑定域名部署有效证书。")
            if enable:
                client.HttpToHttps(args)
            else:
                client.CloseToHttps(args)
            require(self.web_info(record)["forced"] == enable, "强制 HTTPS 状态未确认，请刷新检查。")
            return "已开启强制 HTTPS。" if enable else "已关闭强制 HTTPS。"
        replace = options.get("replace") is True
        require(op == "issue" and options.get("consent") is True and (not info["enabled"] or replace),
                "请确认域名授权后再申请证书。" if replace else "已有证书时请确认替换申请。")
        cert_dir = self.vhost.parent / "cert" / name
        if not replace:
            require(not os.path.lexists(cert_dir / "privkey.pem") and not os.path.lexists(cert_dir / "fullchain.pem")
                    and cert_dir.resolve() == cert_dir, "检测到已有证书文件，请勾选替换申请或在「当前证书」修改。")
        else:
            require(not cert_dir.exists() or cert_dir.resolve() == cert_dir, "证书目录路径异常。")
        selected = options.get("domains")
        require(isinstance(selected, list) and 1 <= len(selected) <= 50 and
                all(isinstance(d, str) and not d.startswith("*.") and d in names and normalize(d) == d for d in selected) and
                len(set(selected)) == len(selected), "请选择至少一个非通配符域名。")
        ordered = ([name] + [d for d in selected if d != name]) if name in selected else list(selected)
        args.domains = json.dumps(ordered)
        args.auth_type, args.auth_to, args.ca = "http", str(record["site_id"]), "letsencrypt"
        import acme_v2
        cert = acme_v2.acme_v2().apply_cert_api(args)
        require(isinstance(cert, dict) and cert.get("status") is True and cert.get("cert") and cert.get("private_key"),
                "证书申请失败，请检查域名解析、80 端口连通性及面板 SSL 日志。")
        # Never pass certificate material to the browser or store it in project state.
        site_config(self, record)
        latest = self.web_info(record)
        require((replace or not latest["enabled"]) and set(selected) <= {d["name"] for d in self.domains(record)},
                "站点配置已变化，请刷新后核对证书状态。")
        params = self.public.to_dict_obj({"siteName": name, "type": "1", "key": cert["private_key"],
                                          "csr": cert["cert"].strip() + "\n" + cert.get("root", "").strip()})
        result = client.SetSSL(params)
        require(isinstance(result, dict) and result.get("status") and self.web_info(record)["enabled"],
                "证书已签发但部署未确认，请刷新检查。")
        return "证书已签发并部署。"

    def audit(self, operation, domain):
        self.public.WriteLog("Rust 站点", "%s [%s]" % (operation, domain))


def summarize(record, system):
    current = record["current"]
    info = system.status()
    policy = quick.update_policy(current)
    retiring = record.get("retiring")
    def number(field):
        value = info.get(field, "")
        return int(value) if value.isdigit() and int(value) < (1 << 60) else 0
    return {"domain": record["domain"], "kind": record.get("kind", "website"), "mode": record["mode"],
            "slot": record.get("slot", "a"), "smooth": bool(policy),
            "rollbackSmooth": bool(record.get("previous") and record["previous"].get("check", "http") == "http"
                                   and quick.can_overlap(current, record["previous"])),
            "drainSeconds": policy["drainSeconds"] if policy else 60,
            "update": "app" if current.get("app") else "manual" if policy else "",
            "retiring": dict(version=retiring["version"], seconds=elapsed(retiring),
                             limit=retiring["limit"]) if retiring else None,
            "state": info.get("ActiveState", "inactive"), "pid": number("MainPID"),
            "app": app_summary(record), "httpsOnly": bool(current.get("https_only")),
            "rss": number("MemoryCurrent"), "restarts": number("NRestarts"),
            "enabled": info.get("UnitFileState") == "enabled", "revision": record["revision"],
            "port": current["port"], "health": current["health"], "env": sorted(current["env"]),
            "version": current["version"], "date": current["date"], "sample": current["sample"],
            "previous": (record.get("previous") or {}).get("version"), "siteId": record["site_id"],
            "dataDir": "/var/lib/" + system.key, "entry": current["entry"], "args": current.get("args", []),
            "boot": current.get("boot", True), "check": current.get("check", "http"),
            "cwd": current.get("cwd", ""), "restart": current.get("restart", "on-failure"),
            "memory": current.get("memory", 0), "cpu": current.get("cpu", 0),
            "sourceDir": current.get("sourceDir", ""), "frontend": current.get("frontend", ""),
            "cargo": current.get("cargo"),
            "prefix": current.get("prefix", "/api"), "strip": current.get("strip", False),
            "spa": current.get("spa", True), "sha256": current.get("sha256", "")}


def scrub(text, record):
    for release in (record["current"], record.get("previous")):
        if release:
            for value in sorted(release.get("env", {}).values(), key=len, reverse=True):
                if value:
                    text = text.replace(value, "***")
    text = re.sub(r"(?i)\b(password|secret|token|authorization|cookie|api[_-]?key)\b\s*[:=]\s*.*",
                  r"\1=***", text)
    return re.sub(r"(?i)(://)[^/\s]+:[^/\s]+@", r"\1***@", text)



# Website identity is separate from the systemd key. The only external mappings
# are supplied by the administrator, never by a client-provided path or site id.
def web_record(record):
    if record.get("webDomain"):
        return dict(record, domain=record["webDomain"], kind="website", owner=record["domain"])
    return record


def site_key(record):
    return key_for(record.get("owner", record["domain"]))


def site_config(panel, record):
    name = normalize(record["domain"])
    path = panel.vhost / (name + ".conf")
    require(path.is_file() and path.resolve() == path and path.stat().st_size < 2048 * 1024,
            "站点配置缺失或路径发生变化，已暂停写入。")
    text = path.read_text("utf8")
    if record.get("linked"):
        if record["site_id"]:
            require(panel.public.M("sites").where("id=? AND name=?", (record["site_id"], name)).count() == 1,
                    "宝塔站点编号已变化，已暂停操作。")
            known = [d["name"] for d in panel.domains(record)] or [name]
        else:
            known = [name]
        has_host = any(re.search(r"(?m)^\s*server_name\s+[^;]*?(?<!\S)" + re.escape(h) + r"(?=[;\s])", text) for h in known)
        require(has_host and any(row["port"] == record["port"] for row in proxy_rows(text)),
                "站点配置与当前服务端口不再匹配，请核对 Nginx 配置。")
    else:
        panel.check(name, record["site_id"], site_key(record))
    return path, text


def remove_nginx_host(text, alias):
    """Surgically remove a hostname from Nginx server_name directives; drop a server block only if empty and others remain."""
    n = len(text)
    i = 0
    blocks = []
    while i < n:
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            i = n if j == -1 else j + 1
            continue
        if ch in ("'", '"'):
            q = ch
            i += 1
            while i < n and text[i] != q:
                if text[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        m = re.match(r"\bserver\s*\{", text[i:])
        if m:
            start = i
            j = i + m.end()
            depth = 1
            while j < n and depth > 0:
                c = text[j]
                if c == "#":
                    nl = text.find("\n", j)
                    j = n if nl == -1 else nl + 1
                    continue
                if c in ("'", '"'):
                    q = c
                    j += 1
                    while j < n and text[j] != q:
                        if text[j] == "\\":
                            j += 1
                        j += 1
                    j += 1
                    continue
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                j += 1
            if depth == 0:
                blocks.append((start, j))
                i = j
                continue
        i += 1
    if not blocks:
        return None
    out = []
    pos = 0
    changed = False
    surviving = 0
    target_lower = alias.lower()
    for start, end in blocks:
        out.append(text[pos:start])
        block = text[start:end]
        drop_block = False
        def repl_sn(match):
            nonlocal changed, drop_block
            indent, raw_hosts = match.group(1), match.group(2)
            tokens = raw_hosts.split()
            kept = [t for t in tokens if t.lower() != target_lower]
            if len(kept) == len(tokens):
                return match.group(0)
            changed = True
            if not kept:
                drop_block = True
                return match.group(0)
            return "%sserver_name %s;" % (indent, " ".join(kept))
        new_block = re.sub(r"(?m)^([ \t]*)server_name\s+([^;]+);", repl_sn, block)
        if not drop_block:
            out.append(new_block)
            surviving += 1
        pos = end
    out.append(text[pos:])
    if not changed or surviving == 0:
        return None
    return "".join(out)


def proxy_rows(text):
    rows = []
    host = location = ""
    for n, line in enumerate(text.splitlines(keepends=True)):
        name = re.match(r"\s*server_name\s+([^;]+);", line)
        if name:
            host, location = name[1].strip(), ""
        match = re.match(r"\s*location\s+([^{}]+?)\s*\{", line)
        if match:
            location = match[1]
        proxy_match = re.match(r"\s*proxy_pass\s+http://127[.]0[.]0[.]1:(\d+)(/[a-zA-Z0-9_./-]*)?\s*;", line)
        if proxy_match:
            rows.append(dict(line=n, host=host, path=location, port=int(proxy_match[1]), uri=proxy_match[2] or ""))
    return rows


def proxy_base(text, record, index=None, target=None):
    """Edit only a plain proxy URI in the registered service. Preserve its host and port."""
    rows = proxy_rows(text)
    lines = text.splitlines(keepends=True)
    found = False
    for i, row in enumerate(rows):
        if not record.get("linked") or row["port"] != record["port"] or not re.fullmatch(
                r"(?:(?:\^~|=) )?/[A-Za-z0-9_/-]*", row["path"]):
            continue
        if index is not None and index != i:
            continue
        n = row["line"]
        prefix = "http://127.0.0.1:" + str(row["port"])
        lines[n] = lines[n].replace(prefix + row["uri"], prefix + (target or ""), 1)
        found = True
    require(index is None or found, "仅可编辑当前程序自己的普通代理路径。")
    return "".join(lines)


def backups(panel, name):
    return panel.store / "site-history" / key_for(name)


def save_config(panel, record, text):
    folder = backups(panel, record["domain"])
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(folder.resolve() == folder, "备份目录异常。")
    token = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    write(folder / (token + ".json"), json.dumps(dict(site=record["site_id"], config=text)))
    for old in sorted(folder.glob("*.json"))[:-20]:
        old.unlink()


def config_digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def replace_config(panel, record, before, after):
    path, current = site_config(panel, record)
    require(current == before and after != before, "配置已经变化或没有修改，请刷新。")
    save_config(panel, record, before)
    mode = stat.S_IMODE(path.stat().st_mode)
    write(path, after, mode)
    try:
        panel.reload()
    except Exception:
        write(path, before, mode)
        panel.reload()
        raise Problem("Nginx 检查或重载失败，已恢复原配置。")


# A route is an internal URI mapping, never an arbitrary upstream or nginx snippet.
RULE = re.compile(r"(?m)^    rewrite \^(/[a-zA-Z0-9_/-]+)\$ (/[a-zA-Z0-9_/-]*) last; # RustSite map\n")


def route_edit(text, source, target):
    require(isinstance(source, str) and re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", source)
            and len(source) <= 128, "入口路径示例 /download，不能填写域名、空格或参数。")
    rules = dict(RULE.findall(text))
    if target is None:
        require(source in rules, "没有找到可移除的路由。")
        del rules[source]
    else:
        require(isinstance(target, str) and len(target) <= 128 and
                re.fullmatch(r"/(?:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?)?", target),
                "目标必须是本站路径，例如 / 或 /api/list。")
        require(not re.search(r"(?m)^\s*location\s+(?:(?:=|\^~)\s+)?" + re.escape(source) + r"\s*\{", text),
                "已有同名原生位置规则，请选择新路径。")
        rules[source] = target
    require(len(rules) <= 50, "最多管理 50 条路径映射。")
    for start in rules:
        seen = set()
        while start in rules:
            require(start not in seen and len(seen) < 6, "路径映射出现循环或跳转过多。")
            seen.add(start)
            start = rules[start]
    clean = RULE.sub("", text)
    entries = list(re.finditer(r"(?m)^[ \t]*server_name[ \t]+[^;\n]+;[ \t]*\n", clean))
    require(len(entries) == 1 and len(re.findall(r"(?m)^\s*server\s*\{", clean)) == 1,
            "此配置包含多个虚拟主机，不能统一改写路径。请在宝塔配置文件中指定对应主机。")
    pos = entries[0].end()
    return clean[:pos] + "".join("    rewrite ^%s$ %s last; # RustSite map\n" % pair
                                for pair in sorted(rules.items())) + clean[pos:]


def website_details(panel, record, brief=False):
    path, config = site_config(panel, record)
    name = record["domain"]
    info = panel.web_info(record)
    info.update(site=name, siteId=record["site_id"], digest=config_digest(config),
                complex=len(re.findall(r"(?m)^\s*server\s*\{", config)) != 1,
                roots=sorted(set(re.findall(r"(?m)^\s*root\s+(/[^;\s]+);", config))),
                aliases=sorted(set(" ".join(re.findall(r"(?m)^\s*server_name\s+([^;]+);", config)).split())),
                edate="", note="", path="", nativeCount=0)
    if record["site_id"]:
        row = panel.public.M("sites").where("id=? AND name=?", (record["site_id"], name)).field(
            "path,ps,edate,status").find()
        if isinstance(row, dict):
            info.update(path=row["path"], pathExists=Path(row["path"]).is_dir(), note=row["ps"],
                        edate=row["edate"], siteEnabled=str(row["status"]) == "1")
            info["nativeCount"] = panel.public.M("backup").where("pid=? AND type=?", (record["site_id"], 0)).count()
    info["history"] = sorted([f.stem for f in backups(panel, name).glob("*.json")], reverse=True)
    if not brief:
        info.update(rules=dict(RULE.findall(config)), routes=proxy_rows(config))
        for i, row in enumerate(info["routes"]):
            if (not info["complex"] and record.get("linked") and row["port"] == record["port"]
                    and re.fullmatch(r"(?:(?:\^~|=) )?/[A-Za-z0-9_/-]*", row["path"])):
                row["editable"] = i
        folder = panel.vhost / "extension" / name
        if folder.is_dir() and folder.resolve() == folder and str(folder / "*.conf") in config:
            for file in sorted(folder.glob("*.conf")):
                if not file.is_symlink() and file.is_file() and file.stat().st_size < 512 * 1024:
                    info["routes"].extend(proxy_rows(file.read_text("utf8")))
    return info


WEB_READ_ACTIONS = ("web", "sslGet", "sslCerts")
WEB_ACTIONS = ("web", "bind", "unbind", "https", "issue", "siteBackup", "siteRestore", "siteMeta", "routeEdit",
               "proxyPath", "sslGet", "sslSave", "sslClose", "sslCerts", "sslDeploy", "sslRenew")


def website_edit(panel, record, op, options):
    name, sid = record["domain"], record["site_id"]
    path, text = site_config(panel, record)
    if op == "web":
        return website_details(panel, record)
    if op == "sslGet":
        return panel.ssl_get(record)
    if op == "sslCerts":
        return panel.ssl_certs(record)
    require(record["mode"] != "detached", "请先恢复托管。")
    if op in ("routeEdit", "siteRestore", "siteMeta", "siteBackup", "sslSave", "sslClose", "sslDeploy", "sslRenew") or record.get("linked"):
        require(options.get("digest") == config_digest(text), "配置已变化，请刷新后再试。")
    if op == "siteBackup":
        save_config(panel, record, text)
        return "已备份当前 Nginx 站点配置。"
    if op == "siteRestore":
        token = options.get("backup", "")
        require(options.get("confirm") == name and isinstance(token, str)
                and re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{8}", token), "请确认站点和备份。")
        file = backups(panel, name) / (token + ".json")
        require(file.is_file() and file.resolve() == file, "备份不存在。")
        data = json.loads(file.read_text("utf8"))
        # Never roll back domain, SSL, auth or upstream changes made outside our editor.
        require(data["site"] == sid and proxy_base(RULE.sub("", data["config"]), record) == proxy_base(RULE.sub("", text), record),
                "原站域名、证书或其他原生配置已变更，不能覆盖。请核对后手动恢复。")
        replace_config(panel, record, text, data["config"])
        return "已恢复站点路由，恢复前配置已备份。"
    require(sid, "该域名未登记宝塔网站，请先在宝塔面板核对。")
    complex_conf = len(re.findall(r"(?m)^\s*server\s*\{", text)) != 1
    if op == "sslSave":
        require(options.get("confirm") == name, "请先确认当前网站域名。")
        return panel.ssl_save(record, options.get("key"), options.get("csr"), complex_conf=complex_conf)
    if op == "sslClose":
        return panel.ssl_close(record, options)
    if op == "sslDeploy":
        return panel.ssl_deploy(record, options, complex_conf=complex_conf)
    if op == "sslRenew":
        return panel.ssl_renew(record, options, complex_conf=complex_conf)
    if op == "proxyPath":
        target, index = options.get("target"), options.get("index")
        require(type(index) is int and isinstance(target, str) and len(target) <= 128 and
                re.fullmatch(r"(?:/(?:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?)?)?", target)
                and not complex_conf, "请填写有效的站内代理路径。")
        updated = proxy_base(text, record, index, target)
        replace_config(panel, record, text, updated)
        return "代理路径已更新，已保留原端口和请求头。"
    if op == "routeEdit":
        updated = route_edit(text, options.get("source"), options.get("target"))
        require("target" in options, "请填写目标路径，删除时明确提交 null。")
        replace_config(panel, record, text, updated)
        return "路由已保存并通过 Nginx 检查。"
    if op == "siteMeta":
        note, edate = options.get("note"), options.get("edate") or "0000-00-00"
        require(isinstance(note, str) and len(note) <= 100 and not re.search(r"[<>\x00-\x1f]", note), "备注最多 100 字，请勿填写标签或换行。")
        if edate != "0000-00-00":
            try:
                valid = time.strftime("%Y-%m-%d", time.strptime(edate, "%Y-%m-%d")) == edate
            except (TypeError, ValueError):
                valid = False
            require(valid and edate > time.strftime("%Y-%m-%d"), "请选择今天之后的日期，或留空设为永久。")
        panel.public.M("sites").where("id=? AND name=?", (sid, name)).update({"ps": note, "edate": edate})
        fresh = website_details(panel, record, True)
        require(fresh["note"] == note and fresh["edate"] == edate, "未能确认保存，请刷新核对。")
        return "网站备注和到期时间已更新。"
    if op == "unbind" and complex_conf:
        req_port = options.get("port")
        alias, port = normalize_binding(options.get("alias"), req_port if req_port is not None else None)
        require(options.get("confirm") in (alias, "%s:%d" % (alias, port)), "请确认要删除的域名。")
        updated = remove_nginx_host(text, alias)
        require(updated is not None, "该域名是此配置唯一主机，无法局部删除。")
        replace_config(panel, record, text, updated)
        if sid:
            with contextlib.suppress(Exception):
                panel.public.M("domain").where("pid=? AND name=? AND port=?", (sid, alias, port)).delete()
        return "已删除域名。"
    if record.get("linked"):
        require(not complex_conf, "当前配置包含多个虚拟主机，请先检查配置后再操作。")
        save_config(panel, record, text)
    return panel.website_action(record, op, options)

def service_releases(service):
    link = Path(service.entry).parent
    if not service.spec.get("switch") or not link.is_symlink():
        return []
    folder = link.parent / "releases"
    if not folder.is_dir() or folder.resolve() != folder:
        return []
    result = []
    for location in sorted(folder.iterdir(), reverse=True):
        exe = location / Path(service.entry).name
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", location.name) or location.is_symlink():
            continue
        if (exe.is_file() and exe.resolve() == exe and os.access(exe, os.X_OK)
                and all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in (exe, location))
                and elf(exe)[:6] == elf(Path(service.entry))[:6] and elf(exe).startswith(b"\x7fELF")):
            result.append(dict(path=str(location), active=link.resolve() == location))
    return result


def switch_release(service, options):
    link = Path(service.entry).parent
    selected = options.get("directory")
    require(options.get("confirm") == service.key and selected in
            [r["path"] for r in service_releases(service) if not r["active"]],
            "请确认项目并从现有发布目录中选择其他版本。")
    require(run("systemctl", "show", service.name, "-p", "User", "--value") not in ("", "root", "0"),
            "特权服务不能切换程序目录。")
    original = os.readlink(link)
    def point(target):
        tmp = link.with_name(".rustsite-" + secrets.token_hex(12))
        os.symlink(target, tmp)
        try:
            os.replace(tmp, link)
        finally:
            if tmp.is_symlink():
                tmp.unlink()
    def restart():
        run("systemctl", "restart", service.name, timeout=30)
        for _ in range(40):
            if check_running(service, "localhost", service.release)["healthy"]:
                return
            time.sleep(.25)
        raise Problem("启动检查失败。")
    point(selected)
    try:
        restart()
    except Exception:
        point(original)
        try:
            restart()
        except Exception:
            raise Problem("已恢复原目录链接，但服务启动检查失败，请立即查看运行日志。")
        raise Problem("新版未通过检查，已切回原目录并恢复运行。")
    return "目录已切换，原服务重启并通过运行检查。"


def decorate(panel, item, records):
    item["websites"] = []
    for record in records:
        try:
            item["websites"].append(website_details(panel, record, True))
        except (Problem, OSError, ValueError, TypeError):
            item["websites"].append(dict(site=record["domain"], siteId=record["site_id"], unavailable=True,
                                          domains=[], history=[]))
    return item


def linked_sites(service):
    return [dict(linked=True, domain=normalize(site["name"]), site_id=site["id"], port=service.port,
                 mode="running", managed=bool(site.get("managed"))) for site in service.spec.get("sites", [])]


def resolve_unit_path(name):
    for base in UNIT_DIRS:
        candidate = base / name
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return UNITS / name


class LinkedService(System):
    """Only root's private registry selects units. Never render or replace their unit files."""
    def __init__(self, key, spec):
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", key) and not key.startswith("brs-"),
                "外部服务名称无效。")
        self.key = key
        self.name = key + ".service"
        self.unit = resolve_unit_path(self.name)
        self.spec = spec
        self.entry = spec["entry"]
        self.port = spec["port"]
        self.release = {"port": self.port, "check": "tcp" if self.port else "worker"}

    def snapshot(self):
        text = run("systemctl", "show", self.name,
                   "--property=Id,FragmentPath,LoadState,MainPID,ActiveState,UnitFileState,MemoryCurrent,"
                   "NRestarts,WorkingDirectory,StateChangeTimestampMonotonic", check=False)
        info = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        pid = info.get("MainPID", "0")
        frag = Path(info.get("FragmentPath") or "")
        unit_ok = (info.get("FragmentPath") == str(self.unit) and frag.parent in UNIT_DIRS
                   and not self.unit.is_symlink() and self.unit.is_file()
                   and self.unit.stat().st_uid == 0 and not self.unit.stat().st_mode & 0o022)
        valid = info.get("Id") == self.name and info.get("LoadState") == "loaded" and unit_ok
        if pid.isdigit() and int(pid) > 1:
            valid = valid and os.path.realpath("/proc/" + pid + "/exe") == os.path.realpath(self.entry)
        revision = hashlib.sha256((self.name + self.entry + str(self.port) + pid +
                                   info.get("StateChangeTimestampMonotonic", "")).encode()).hexdigest()[:24]
        return info, valid, revision

    def status(self):
        info, valid, _ = self.snapshot()
        return info if valid else {}

    def summary(self):
        info, valid, revision = self.snapshot()
        def number(key):
            value = info.get(key, "")
            return int(value) if value.isdigit() and int(value) < (1 << 60) else 0
        state = info.get("ActiveState", "unknown") if valid else "unknown"
        return dict(self.release, domain=self.key, kind="project", external=True, unit=self.name,
                    mode="stopped" if state == "inactive" else "running", state=state,
                    pid=number("MainPID"), rss=number("MemoryCurrent"), restarts=number("NRestarts"),
                    enabled=info.get("UnitFileState") == "enabled", revision=revision,
                    entry=self.entry, cwd=info.get("WorkingDirectory") or "/", version="系统服务",
                    date="—", route=True, pending=False, verified=valid)

    def remove_linked_site(self, root, site_name):
        path = root / "linked-services.json"
        data = json.loads(path.read_text("utf8"))
        spec = data.get(self.key)
        require(isinstance(spec, dict), "服务配置不存在。")
        sites = [s for s in spec.get("sites", []) if s.get("name") != site_name]
        if sites:
            spec["sites"] = sites
        else:
            spec.pop("sites", None)
        save_linked_registry(root, data)

    def operate(self, op, options, panel):
        if op == "expose":
            info, verified, revision = self.snapshot()
            require(verified and options.get("revision") == revision, "服务已变化，请刷新。")
            require(self.port > 0, "当前服务未监听 TCP 端口，无法绑定 HTTP 域名。")
            require(panel.platform()["nginx"], "请先安装 Nginx。")
            name = normalize(options.get("site"))
            require(options.get("confirm") == name, "请确认要绑定的域名。")
            sid = panel.create(name)
            ext = panel.vhost / "extension" / name
            target = ext / "rustsite.conf"
            key = key_for(self.key)
            write(target, proxy(key, self.port), 0o644)
            try:
                panel.reload()
            except Exception:
                remove_file(target)
                with contextlib.suppress(Exception):
                    panel.delete_site_wrapper(name, sid)
                raise Problem("Nginx 配置检查未通过，已回滚站点绑定。")
            path = panel.store / "linked-services.json"
            data = json.loads(path.read_text("utf8"))
            spec = data[self.key]
            spec.setdefault("sites", []).append({"name": name, "id": sid, "managed": True})
            save_linked_registry(panel.store, data)
            panel.audit("expose", name)
            return {"message": "已绑定域名并配置反向代理。"}
        if op in WEB_ACTIONS:
            sites = linked_sites(self)
            require(op in WEB_READ_ACTIONS or len(sites) == 1 or options.get("site"), "请指定要修改的网站。")
            site = next((r for r in sites if r["domain"] == options.get("site", sites[0]["domain"])), None) if sites else None
            require(site, "此服务没有对应的网站入口。")
            if op not in WEB_READ_ACTIONS:
                _, verified, revision = self.snapshot()
                require(verified and options.get("revision") == revision, "服务已变化，请刷新。")
            if op == "unbind":
                req_port = options.get("port")
                alias, port = normalize_binding(options.get("alias"), req_port if req_port is not None else None)
                require(options.get("confirm") in (alias, "%s:%d" % (alias, port)), "请确认要删除的域名。")
                _, conf_text = site_config(panel, site)
                require(options.get("digest") == config_digest(conf_text), "配置已变化，请刷新后再试。")
                doms = panel.domains(site) if site["site_id"] else [{"name": site["domain"], "port": 443}]
                unique_hosts = {d["name"].lower() for d in doms} | {
                    h.lower() for h in " ".join(re.findall(r"(?m)^\s*server_name\s+([^;]+);", conf_text)).split()}
                if len(unique_hosts) <= 1 or (not site["site_id"]):
                    if site.get("managed") and site["site_id"]:
                        target = panel.vhost / "extension" / site["domain"] / "rustsite.conf"
                        remove_file(target)
                        panel.delete_site_wrapper(site["domain"], site["site_id"])
                        self.remove_linked_site(panel.store, site["domain"])
                        panel.audit("unbind", alias)
                        return {"message": "已删除域名，Rust 服务继续运行。"}
                    self.remove_linked_site(panel.store, site["domain"])
                    panel.audit("unbind", alias)
                    return {"message": "已解除该域名与当前 Rust 服务的关联。"}
            result = website_edit(panel, site, op, options)
            if op in WEB_READ_ACTIONS:
                return result
            panel.audit(op, site["domain"])
            return {"message": result}
        require(op in ("probe", "logs", "start", "stop", "restart", "serviceSettings", "switchRelease",
                       "serviceBoot", "unlink"), "系统服务仅支持启停、重启、检查、日志与移出列表。")
        info, valid, revision = self.snapshot()
        if op == "unlink":
            require(options.get("confirm") == self.key and options.get("revision") == revision,
                    "请确认服务名称并刷新后再移出。")
            unlink_service(panel.store, self.key)
            panel.audit("unlink", self.key)
            return {"message": "已从 Rust 管理列表移出，原系统服务和网站继续正常运行。"}
        require(valid, "原服务或运行文件已变化，请管理员核对后操作。")
        if op == "serviceSettings":
            return {"releases": service_releases(self), "directory": str(Path(self.entry).resolve().parent),
                    "enabled": info.get("UnitFileState") == "enabled"}
        if op == "logs":
            return {"text": scrub(self.logs(), {"current": {}})}
        if op == "probe":
            return check_running(self, "localhost", self.release)
        require(revision == options.get("revision"), "服务已变化，请刷新后再操作。")
        if op == "serviceBoot":
            enable = options.get("enable")
            require(type(enable) is bool and info.get("UnitFileState") in ("enabled", "disabled"), "该单元不支持切换自启。")
            run("systemctl", "enable" if enable else "disable", self.name)
            panel.audit(op, self.key)
            require(self.status().get("UnitFileState") == ("enabled" if enable else "disabled"), "更改未确认，请刷新。")
            return {"message": "开机启动设置已更新。"}
        if op == "switchRelease":
            require(info["ActiveState"] == "active", "请在服务运行时切换目录。")
            result = switch_release(self, options)
            panel.audit(op, self.key)
            return {"message": result}
        require(info["ActiveState"] in (("inactive", "failed") if op == "start" else ("active",)),
                "当前服务状态不允许该操作，请刷新。")
        run("systemctl", op, self.name, timeout=30)
        panel.audit(op, self.key)
        for _ in range(25):
            if op == "stop":
                if self.status().get("ActiveState") == "inactive":
                    return {"message": "已停止原服务，开机启动设置保持不变。"}
            elif check_running(self, "localhost", self.release)["healthy"]:
                return {"message": "原服务已运行，检查通过。"}
            time.sleep(0.2)
        raise Problem("操作已提交，状态检查未通过，请刷新并查看日志。")


RUST_STRONG_MARKERS = (b"/rustc/", b"rust_begin_unwind", b"core::panicking::",
                       b"std::rt::lang_start", b"__rust_alloc", b"rust_eh_personality")
RUST_COMBO_MARKERS = (b"rust_panic", b"__rust_", b".cargo", b"panic_fmt", b"src/main.rs")


def is_rust_elf(path, cache=None):
    try:
        p = Path(path)
        st = p.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size < 4096 or st.st_size > 256 * MIB:
            return False
        key = (st.st_dev, st.st_ino, st.st_mtime_ns)
        if cache is not None and key in cache:
            return cache[key]
        found = False
        saw_rustc = False
        saw_combo = False
        with p.open("rb") as fh:
            head = fh.read(4)
            if head != b"\x7fELF":
                if cache is not None:
                    cache[key] = False
                return False
            overlap = b""
            scanned = 0
            limit = 64 * MIB
            while scanned < limit:
                chunk = fh.read(512 * 1024)
                if not chunk:
                    break
                scanned += len(chunk)
                buf = overlap + chunk
                if any(m in buf for m in RUST_STRONG_MARKERS):
                    found = True
                    break
                if not saw_rustc and b"rustc" in buf:
                    saw_rustc = True
                if not saw_combo and any(m in buf for m in RUST_COMBO_MARKERS):
                    saw_combo = True
                if saw_rustc and saw_combo:
                    found = True
                    break
                overlap = buf[-64:]
        if cache is not None:
            cache[key] = found
        return found
    except OSError:
        return False


def system_socket_inodes():
    tcp_map = {}
    unix_map = {}
    for table, v6 in ((Path("/proc/net/tcp"), False), (Path("/proc/net/tcp6"), True)):
        if not table.is_file():
            continue
        with contextlib.suppress(OSError):
            with table.open() as fh:
                next(fh, None)
                for line in fh:
                    row = line.split()
                    if len(row) < 10 or row[3] != "0A":
                        continue
                    ip_hex, port_hex = row[1].split(":")
                    port = int(port_hex, 16)
                    if v6:
                        addr = "::1" if ip_hex == "00000000000000000000000001000000" else "::" if ip_hex == "0" * 32 else "ipv6"
                    else:
                        addr = "127.0.0.1" if ip_hex == "0100007F" else "0.0.0.0" if ip_hex == "00000000" else "ipv4"
                    tcp_map["socket:[%s]" % row[9]] = {"port": port, "addr": addr}
    unix_table = Path("/proc/net/unix")
    if unix_table.is_file():
        with contextlib.suppress(OSError):
            with unix_table.open() as fh:
                next(fh, None)
                for line in fh:
                    row = line.split()
                    if len(row) >= 8 and row[3] == "00010000" and row[5] == "01":
                        unix_map["socket:[%s]" % row[6]] = row[7]
    return tcp_map, unix_map


def pid_listeners(pid, tcp_map, unix_map):
    ports, sockets = [], []
    seen_ports, seen_socks = set(), set()
    fd_dir = Path("/proc", str(pid), "fd")
    with contextlib.suppress(OSError):
        for fd in fd_dir.iterdir():
            with contextlib.suppress(OSError):
                target = os.readlink(fd)
                if target in tcp_map:
                    item = tcp_map[target]
                    key = (item["port"], item["addr"])
                    if key not in seen_ports:
                        seen_ports.add(key)
                        ports.append(item)
                elif target in unix_map:
                    sock = unix_map[target]
                    if sock not in seen_socks:
                        seen_socks.add(sock)
                        sockets.append(sock)
    ports.sort(key=lambda x: (x["addr"] not in ("127.0.0.1", "::1"), x["port"]))
    return ports, sorted(sockets)


def scan_nginx_site_map(panel):
    port_sites = {}
    unix_sites = {}
    db_sites = {}
    db_domains = {}
    with contextlib.suppress(Exception):
        for row in panel.public.M("sites").field("id,name,ps").select() or []:
            if isinstance(row, dict) and row.get("name"):
                db_sites[row["name"]] = {"id": int(row["id"]), "name": row["name"], "note": row.get("ps", "")}
        for row in panel.public.M("domain").field("pid,name,port").select() or []:
            if isinstance(row, dict) and row.get("pid") is not None:
                db_domains.setdefault(int(row["pid"]), []).append(row["name"])
    if not panel.vhost.is_dir():
        return port_sites, unix_sites
    for conf in sorted(panel.vhost.glob("*.conf")):
        if conf.is_symlink() or not conf.is_file() or conf.stat().st_size >= 2048 * 1024:
            continue
        site_name = conf.stem
        try:
            normalize(site_name)
        except Problem:
            continue
        text = conf.read_text("utf8", "replace")
        ext_dir = panel.vhost / "extension" / site_name
        full_text = text
        if ext_dir.is_dir() and ext_dir.resolve() == ext_dir:
            for extra in sorted(ext_dir.glob("*.conf")):
                if not extra.is_symlink() and extra.is_file() and extra.stat().st_size < 512 * 1024:
                    full_text += "\n" + extra.read_text("utf8", "replace")
        found_ports = {int(m) for m in re.findall(r"proxy_pass\s+https?://(?:127\.0\.0\.1|localhost):(\d+)", full_text)}
        found_unix = set(re.findall(r"proxy_pass\s+https?://unix:(/[^:; \t\n]+)", full_text))
        if not found_ports and not found_unix:
            continue
        db_info = db_sites.get(site_name)
        sid = db_info["id"] if db_info else None
        doms = sorted(set((db_domains.get(sid, []) if sid else []) +
                          " ".join(re.findall(r"(?m)^\s*server_name\s+([^;]+);", text)).split()))
        # Prefer direct root proxy sites over redirect-only companion sites when ordering defaults.
        is_redirect = bool(re.search(r"location\s+/\s*\{[^}]*return\s+30[1278]\s+", text))
        entry = {
            "name": site_name,
            "id": sid,
            "domains": doms or [site_name],
            "note": db_info["note"] if db_info else "",
            "redirectOnly": is_redirect,
            "complex": len(re.findall(r"(?m)^\s*server\s*\{", text)) != 1,
        }
        for p in found_ports:
            port_sites.setdefault(p, []).append(entry)
        for u in found_unix:
            unix_sites.setdefault(u, []).append(entry)
    for mapping in (port_sites, unix_sites):
        for k in mapping:
            mapping[k].sort(key=lambda s: (s["redirectOnly"], s["id"] is None, s["complex"], s["name"]))
    return port_sites, unix_sites


def unit_exec_binary(unit_file, real_exe):
    try:
        text = unit_file.read_text("utf8", "replace")
    except OSError:
        return real_exe
    for match in re.finditer(r"(?m)^\s*ExecStart\s*=\s*(.+)$", text):
        cmd = match[1].strip().lstrip("-@+:!")
        if not cmd:
            continue
        parts = cmd.split()
        token = parts[1] if len(parts) > 1 and parts[0] in ("/usr/bin/env", "env") else parts[0]
        token = token.strip("\"'")
        if token.startswith("/") and os.path.realpath(token) == real_exe:
            return token
    return real_exe


def can_switch_releases(entry_path, user):
    if user in ("", "root", "0"):
        return False
    link = Path(entry_path).parent
    if not link.is_symlink():
        return False
    folder = link.parent / "releases"
    return folder.is_dir() and folder.resolve() == folder


def discover_services(panel, root):
    raw_linked = {}
    linked_path = root / "linked-services.json"
    if linked_path.is_file() and not linked_path.is_symlink():
        with contextlib.suppress(OSError, ValueError):
            raw_linked = json.loads(linked_path.read_text("utf8"))
    plugin_units = {}
    for rec_path in root.glob("brs-*/record.json"):
        with contextlib.suppress(OSError, ValueError):
            rec = json.loads(rec_path.read_text("utf8"))
            for suffix in (".service", "-b.service"):
                plugin_units[rec_path.parent.name + suffix] = rec.get("webDomain") or rec.get("domain", "")

    tcp_map, unix_map = system_socket_inodes()
    port_sites, unix_sites = scan_nginx_site_map(panel)
    elf_cache = {}
    seen_pids = set()
    items = []

    list_out = run("systemctl", "list-units", "--type=service", "--state=running",
                   "--no-legend", "--no-pager", "--plain", check=False)
    unit_names = [line.split()[0] for line in list_out.splitlines() if line.strip() and line.split()[0].endswith(".service")]

    for offset in range(0, len(unit_names), 40):
        batch = unit_names[offset:offset + 40]
        show_out = run("systemctl", "show", *batch,
                       "--property=Id,FragmentPath,LoadState,MainPID,ActiveState,UnitFileState,"
                       "MemoryCurrent,User,WorkingDirectory,Description", check=False)
        for block in show_out.split("\n\n"):
            if not block.strip():
                continue
            info = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            uname = info.get("Id", "")
            pid = info.get("MainPID", "0")
            if not uname.endswith(".service") or not pid.isdigit() or int(pid) < 2:
                continue
            pid_int = int(pid)
            seen_pids.add(pid_int)
            exe_link = Path("/proc", pid, "exe")
            try:
                real_exe = os.path.realpath(exe_link)
            except OSError:
                continue
            if not real_exe.startswith("/") or real_exe.endswith(" (deleted)") or not is_rust_elf(real_exe, elf_cache):
                continue
            key = uname[:-8]
            frag = Path(info.get("FragmentPath") or "")
            unit_valid = (frag.parent in UNIT_DIRS and not frag.is_symlink() and frag.is_file()
                          and frag.stat().st_uid == 0 and not frag.stat().st_mode & 0o022
                          and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", key)))
            entry = unit_exec_binary(frag, real_exe) if unit_valid else real_exe
            ports, sockets = pid_listeners(pid_int, tcp_map, unix_map)
            primary_port = ports[0]["port"] if ports else 0
            matched_sites = []
            seen_site_names = set()
            for p_item in ports:
                for s in port_sites.get(p_item["port"], []):
                    if s["name"] not in seen_site_names:
                        seen_site_names.add(s["name"])
                        matched_sites.append(s)
            for u_sock in sockets:
                for s in unix_sites.get(u_sock, []):
                    if s["name"] not in seen_site_names:
                        seen_site_names.add(s["name"])
                        matched_sites.append(s)
            if uname in plugin_units:
                managed = "plugin"
            elif key in raw_linked:
                managed = "linked"
            else:
                managed = "none"
            linked_spec = raw_linked.get(key) or {}
            linked_site_names = [s.get("name") for s in linked_spec.get("sites", []) if isinstance(s, dict)]
            has_new_sites = managed == "linked" and any(s["name"] not in linked_site_names for s in matched_sites)
            mem_raw = info.get("MemoryCurrent", "")
            rss = int(mem_raw) if mem_raw.isdigit() and int(mem_raw) < (1 << 60) else 0
            user = info.get("User", "") or "root"
            items.append({
                "kind": "systemd",
                "service": key,
                "unit": uname,
                "description": info.get("Description", ""),
                "pid": pid_int,
                "rss": rss,
                "user": user,
                "entry": entry,
                "realExe": real_exe,
                "cwd": info.get("WorkingDirectory") or str(Path(entry).parent),
                "ports": ports,
                "port": primary_port,
                "sockets": sockets,
                "enabled": info.get("UnitFileState") == "enabled",
                "switch": can_switch_releases(entry, user),
                "discoveredSites": matched_sites,
                "linkedSites": linked_site_names,
                "hasNewSites": has_new_sites,
                "managed": managed,
                "pluginDomain": plugin_units.get(uname, ""),
                "takeoverable": unit_valid and managed != "plugin" and not key.startswith("brs-"),
                "reason": "" if (unit_valid and managed != "plugin") else (
                    "已由本插件托管" if managed == "plugin" else "服务名或 unit 文件权限不符合安全接管条件"),
            })

    # Also detect standalone non-systemd Rust listener processes (read-only discovery).
    proc_root = Path("/proc")
    if proc_root.is_dir():
        for child in proc_root.iterdir():
            if not child.name.isdigit():
                continue
            pid_int = int(child.name)
            if pid_int < 2 or pid_int in seen_pids:
                continue
            ports, sockets = pid_listeners(pid_int, tcp_map, unix_map)
            if not ports and not sockets:
                continue
            try:
                real_exe = os.path.realpath(child / "exe")
                cwd = os.path.realpath(child / "cwd")
            except OSError:
                continue
            if not real_exe.startswith("/") or real_exe.endswith(" (deleted)") or not is_rust_elf(real_exe, elf_cache):
                continue
            matched_sites = []
            seen_site_names = set()
            for p_item in ports:
                for s in port_sites.get(p_item["port"], []):
                    if s["name"] not in seen_site_names:
                        seen_site_names.add(s["name"])
                        matched_sites.append(s)
            items.append({
                "kind": "process",
                "service": Path(real_exe).name,
                "unit": "",
                "description": "独立运行进程（未由 systemd 托管）",
                "pid": pid_int,
                "rss": 0,
                "user": "",
                "entry": real_exe,
                "realExe": real_exe,
                "cwd": cwd,
                "ports": ports,
                "port": ports[0]["port"] if ports else 0,
                "sockets": sockets,
                "enabled": False,
                "switch": False,
                "discoveredSites": matched_sites,
                "linkedSites": [],
                "hasNewSites": False,
                "managed": "none",
                "pluginDomain": "",
                "takeoverable": False,
                "reason": "非 systemd 服务，无法无损接管；可记录路径和端口后通过「添加站点」重新托管。",
            })

    rank = lambda x: (0 if (x["managed"] == "none" and x["takeoverable"]) else
                      1 if x["hasNewSites"] else
                      2 if x["managed"] == "linked" else
                      3 if x["kind"] == "process" else 4,
                      0 if x["discoveredSites"] else 1, x["service"])
    items.sort(key=rank)
    return {"items": items, "scannedAt": int(time.time())}


def save_linked_registry(root, data):
    path = root / "linked-services.json"
    if path.exists():
        require(not path.is_symlink() and path.stat().st_uid == os.geteuid()
                and not path.stat().st_mode & 0o077, "原服务清单权限异常。")
    write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", 0o600)


def takeover_service(panel, root, options):
    unit = options.get("unit", "")
    require(isinstance(unit, str) and 0 < len(unit) <= 60, "请选择要接管的 Rust 系统服务。")
    key = unit[:-8] if unit.endswith(".service") else unit
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", key) and not key.startswith("brs-"),
            "服务名称无效。")
    scan = discover_services(panel, root)
    item = next((x for x in scan["items"] if x["kind"] == "systemd" and x["service"] == key), None)
    require(item and item["takeoverable"], "未检测到可接管的运行中 Rust 系统服务，请重新扫描。")
    discovered_map = {s["name"]: s for s in item["discoveredSites"]}
    chosen_names = options.get("sites")
    if chosen_names is None:
        chosen_names = [s["name"] for s in item["discoveredSites"]]
    else:
        require(isinstance(chosen_names, list) and len(chosen_names) <= 50 and
                all(isinstance(s, str) and s in discovered_map for s in chosen_names),
                "所选关联站点不在自动发现范围内，请重新扫描。")
    primary = options.get("primarySite") or ""
    if primary:
        require(isinstance(primary, str) and primary in discovered_map, "所选主站点无效。")
        chosen_names = [primary] + [s for s in chosen_names if s != primary]
    dedup_sites = []
    seen = set()
    for sname in chosen_names:
        if sname not in seen:
            seen.add(sname)
            dedup_sites.append({"name": sname, "id": discovered_map[sname]["id"]})
    path = root / "linked-services.json"
    data = json.loads(path.read_text("utf8")) if path.exists() else {}
    require(isinstance(data, dict), "原服务清单格式异常。")
    already = key in data
    spec = {"port": item["port"], "entry": item["entry"]}
    if item["switch"]:
        spec["switch"] = True
    if dedup_sites:
        spec["sites"] = dedup_sites
    data[key] = spec
    save_linked_registry(root, data)
    panel.audit("takeover", key)
    return {
        "message": ("已更新 %s 的关联站点配置，服务未重启。" if already else "已接管 %s，原进程与网站均未中断。") % key,
        "service": key,
        "spec": spec,
    }


def unlink_service(root, key):
    path = root / "linked-services.json"
    require(path.exists() and not path.is_symlink(), "原服务清单不存在。")
    data = json.loads(path.read_text("utf8"))
    require(isinstance(data, dict) and key in data, "未在接管列表中找到该服务。")
    del data[key]
    save_linked_registry(root, data)


def linked_services(root):
    path = root / "linked-services.json"
    if not path.exists():
        return {}
    require(not path.is_symlink() and path.stat().st_uid == os.geteuid()
            and not path.stat().st_mode & 0o077, "原服务清单权限异常。")
    return {name: LinkedService(name, spec) for name, spec in json.loads(path.read_text("utf8")).items()}


def elapsed(retiring):
    return max(0, int(time.time() - retiring["started"]))


def established(port):
    for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
        try:
            with table.open() as stream:
                next(stream, None)
                for line in stream:
                    row = line.split()
                    if row[3] == "01" and int(row[1].split(":")[1], 16) == port:
                        return True
        except FileNotFoundError:
            if table.name == "tcp":
                return True
        except (OSError, ValueError, IndexError):
            return True
    return False


def nginx_exiting(workers):
    # A buffered upload reaches the old port only after its body is complete, so
    # an idle port is not enough while a pre-reload worker still serves clients.
    for pid in workers:
        with contextlib.suppress(OSError):
            if Path("/proc", pid, "cmdline").read_bytes().startswith(b"nginx: worker process"):
                return True
    return False


def loopback(release):
    name = (release.get("app") or {}).get("originEnv")
    if not name:
        return False
    value = release["env"].get(name, "")
    try:
        host = urllib.parse.urlsplit(value if "://" in value else "//" + value).hostname or ""
    except ValueError:
        return True
    if host.rstrip(".").lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
        return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback
    except ValueError:
        return False


def memory_check(system, old):
    usage = system.status().get("MemoryCurrent", "")
    need = int(usage) if usage.isdigit() and int(usage) < 1 << 60 else 0
    if old.get("memory"):
        need = min(need, old["memory"] * MIB)
    try:
        info = {line.split(":")[0]: int(line.split()[1]) * 1024
                for line in Path("/proc/meminfo").read_text().splitlines()
                if line.startswith(("MemTotal:", "MemAvailable:"))}
        enough = info["MemAvailable"] >= max(64 * MIB, need) + max(128 * MIB, info["MemTotal"] // 20)
    except (OSError, KeyError, ValueError, IndexError):
        enough = False
    require(enough, "可用内存不足以同时运行两个版本，请释放内存或勾选「直接重启」。")


def alive(system, domain, release):
    """One slow answer must not be mistaken for a dead process."""
    for attempt in range(5):
        if check_running(system, domain, release)["healthy"]:
            return True
        time.sleep(POLL)
    return False


def linger(port, workers):
    deadline = time.monotonic() + WITHDRAW
    while time.monotonic() < deadline and (established(port) or nginx_exiting(workers)):
        time.sleep(POLL)


def ready(system, domain, release):
    deadline = time.monotonic() + READY_TIMEOUT
    count, pid = 0, None
    while time.monotonic() < deadline:
        result = check_running(system, domain, release)
        if result["healthy"]:
            count = count + 1 if pid == result.get("pid") else 1
            pid = result.get("pid")
            if count >= 3:
                return
        else:
            count = 0
            if system.status().get("ActiveState") == "failed":
                break
        time.sleep(POLL)
    raise Problem("新版未能连续三次通过健康检查。")


def drain_name(directory, token):
    return "brs-drain-" + directory.name[-16:] + "-" + token[:8]


class Manager:
    def __init__(self, panel, root=ROOT, system=System):
        self.panel = panel
        self.root = root
        self.panel.store = root
        self.system = system
        # Set only by the private worker, never from a browser field.
        self.compiled = None

    def records(self):
        for path in self.root.glob("brs-*/record.json"):
            yield json.loads(path.read_text("utf8"))

    def system_for(self, directory, record):
        return self.system(directory, "b") if (record or {}).get("slot") == "b" else self.system(directory)

    def used_ports(self, domain):
        used = set()
        for item in self.records():
            if item["domain"] != domain:
                used.update(item.get("ports", {}).values())
                used.add(item["current"]["port"])
                if item.get("retiring"):
                    used.add(item["retiring"]["port"])
        # An interrupted switch may have left Nginx pointing at an unsaved port.
        for path in self.root.glob("brs-*/pending.json"):
            if path.parent.name != key_for(domain):
                with contextlib.suppress(OSError, ValueError):
                    intent = json.loads(path.read_text("utf8")).get("smooth")
                    if intent:
                        used.add(intent["port"])
        return used

    def start_drain(self, directory, retiring):
        run("systemd-run", "--quiet", "--collect", "--unit=" + drain_name(directory, retiring["token"]),
            PANEL / "pyenv/bin/python", "-IB", Path(__file__).resolve(), "drain",
            self.root, directory.name, retiring["token"])

    def schedule(self, directory, retiring):
        try:
            self.start_drain(directory, retiring)
        except Exception:
            print("旧版收尾任务未能启动：" + directory.name, file=sys.stderr)

    def finish(self, directory, record):
        del record["retiring"]
        self.save(directory, record)
        self.prune(directory, record)

    def settle(self, directory, record):
        retiring = record.get("retiring")
        if not retiring or (directory / "pending.json").exists():
            return
        old = self.system_for(directory, retiring)
        if old.status().get("ActiveState") in ("inactive", "failed"):
            self.finish(directory, record)
        elif elapsed(retiring) >= retiring["limit"] + 60:
            state = run("systemctl", "show", drain_name(directory, retiring["token"]), "-p", "ActiveState", "--value", check=False)
            if state not in ("active", "activating", "reloading", "deactivating"):
                self.schedule(directory, retiring)

    def settle_all(self):
        names = []
        for record in self.records():
            self.settle(self.root / key_for(record["domain"]), record)
            if record.get("retiring"):
                names.append(record["domain"])
        return names

    def drain(self, directory, token):
        def read():
            record = json.loads((directory / "record.json").read_text("utf8"))
            retiring = record.get("retiring")
            if retiring and retiring["token"] == token and retiring["slot"] != record.get("slot", "a"):
                return record

        idle = None
        while True:
            record = read()
            if not record:
                return
            retiring = record["retiring"]
            age = elapsed(retiring)
            if age >= retiring["limit"]:
                break
            if (age < DRAIN_MIN or established(retiring["port"])
                    or nginx_exiting(retiring.get("workers", []))):
                idle = None
            elif idle is None:
                idle = time.monotonic()
            elif time.monotonic() - idle >= DRAIN_IDLE:
                break
            time.sleep(POLL)
        pending = directory / "pending.json"
        old = self.system_for(directory, retiring)
        while True:
            record = read()
            if not record or pending.exists():
                return
            # Keep the only working process until the new one is repaired. Probe
            # without the lock first, so that a repair is never turned away.
            if alive(self.system_for(directory, record), web_record(record)["domain"], record["current"]):
                with (self.root / "lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    record = read()
                    if not record or pending.exists():
                        return
                    if check_running(self.system_for(directory, record), web_record(record)["domain"],
                                     record["current"])["healthy"]:
                        old.stop_async()
                        break
            time.sleep(REPAIR)
        deadline = time.monotonic() + STOP_TIMEOUT
        while time.monotonic() < deadline:
            if not read():
                return
            if old.status().get("ActiveState") in ("inactive", "failed"):
                with (self.root / "lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    record = read()
                    if record and not pending.exists() and old.status().get("ActiveState") in ("inactive", "failed"):
                        self.finish(directory, record)
                return
            time.sleep(POLL)
        raise Problem("旧版停止超时，请查看服务日志并重试。")

    def dashboard(self):
        sites = [decorate(self.panel, service.summary(), linked_sites(service))
                 for service in linked_services(self.root).values()]
        for record in self.records():
            folder = self.root / key_for(record["domain"])
            item = summarize(record, self.system_for(folder, record))
            item["pending"] = (folder / "pending.json").exists()
            record = web_record(record)
            decorate(self.panel, item, [record] if is_site(record) else [])
            if not is_site(record):
                item["route"] = True
                sites.append(item)
                continue
            try:
                target = self.panel.check(record["domain"], record["site_id"], folder.name)
                want = None if item["mode"] == "detached" else route_config(
                    folder, record["current"], item["port"] if item["mode"] == "running" else 0)
                item["route"] = (target.read_text("utf8") if target.exists() else None) == want
            except (OSError, Problem):
                item["route"] = False
            sites.append(item)
        return {"platform": self.panel.platform(), "sites": sorted(sites, key=lambda x: x["domain"]),
                "managerVersion": quick.MANAGER, "appSchemas": [quick.SCHEMA],
                "build": build_status(self.root)}

    def app_options(self, options, record):
        fresh = options["op"] == "appInstall"
        keys = {"op", "kind", "domain", "ticket", "size", "sourceDir", "fingerprint", "consent", "allowBuild"}
        if fresh and options.get("kind") == "website":
            keys.add("enableHttps")
            require(type(options.get("enableHttps", True)) is bool, "请选择是否开启 HTTPS。")
        keys |= {"inputs", "database", "browserSandbox"} if fresh else {"revision", "direct"}
        require(set(options) <= keys and options.get("consent") is True
                and options.get("kind") in ("website", "project"), "请核对安装参数并确认应用来源可信。")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            info = application_tree(self.root, options, Path(tmp) / "app")
        check_application(info, options, record)
        if "browserSandbox" in options:
            require(type(options["browserSandbox"]) is bool and info["app"]["id"] == "baiyun-browser",
                    "仅白云浏览器可申请此沙箱配置。")
        if info["cargo"]:
            require(options.get("allowBuild") is True, "请确认允许把所列源码发送至已配置的构建节点。")
        # No client-supplied entry, environment, flags, version or database mappings.
        return dict(options, trusted=True, cargo=info["cargo"], entry=info["entry"],
                    check=info["app"]["check"])

    def app_preview(self, options):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            info = application_tree(self.root, options, Path(tmp) / "app")
        if info["app"].get("mysql"):
            info["mysql"] = self.panel.mysql_info()
        return info

    def dispatch(self, options, stream=None):
        request = options.get("op")
        op = {"appInstall": "create", "appUpdate": "publish"}.get(request, request)
        web_ops = WEB_ACTIONS + ("appHttps", "serviceSettings", "serviceBoot", "switchRelease", "expose")
        require(op in ("marketCheck", "marketDownload", "managerUpgrade", "networkRead", "networkSave", "networkTest", "overview", "appCatalog", "appInspect", "buildStatus", "browse", "inspect", "discover", "takeover", "unlink",
                       "web", "upload", "uploadLimits", "uploadStatus", "uploadCancel", "importPackage", "create", "publish", "settings", "rollback", "start", "restart",
                       "stop", "detach", "restore", "logs", "probe", "recover")
                + web_ops, "不支持的操作。")
        self.root.mkdir(mode=0o700, exist_ok=True)
        require(not self.root.is_symlink() and self.root.stat().st_uid == os.geteuid()
                and self.root.stat().st_mode & 0o077 == 0, "私有数据目录的属主或权限异常，已暂停操作。")
        if op in ("overview", "marketCheck"):
            if any(record.get("retiring") for record in self.records()):
                # After a reboot nothing else would clear a finished retirement.
                with (self.root / "lock").open("a") as lock, contextlib.suppress(BlockingIOError, Problem):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.settle_all()
        if op in ("marketCheck", "marketDownload", "managerUpgrade", "networkRead", "networkSave", "networkTest"):
            spec = importlib.util.spec_from_file_location("rustsite_market", Path(__file__).with_name("market.py"))
            market = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(market)
            backend = types.SimpleNamespace(**globals())
            if op == "marketCheck":
                return market.check(self, backend, options.get("refresh") is True)
            if op.startswith("network"):
                return market.network_settings(self, backend, options)
        if op == "overview":
            return self.dashboard()
        if op == "appCatalog":
            return json.loads(Path(__file__).with_name("catalog.json").read_text("utf8"))
        if op == "discover":
            return discover_services(self.panel, self.root)
        if op == "buildStatus":
            status = build_status(self.root)
            require(status and options.get("id") == status["id"], "任务已更新，请返回项目列表查看。")
            return status
        if op == "browse":
            return browse(options)
        with (self.root / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem("另一个项目操作正在执行，请稍后重试。")
            if op in ("marketDownload", "managerUpgrade"):
                return market.install(self, backend, options)
            if op == "takeover":
                return takeover_service(self.panel, self.root, options)
            if op == "uploadLimits":
                uploads = upload_dir(self.root)
                expire_uploads(uploads)
                return {"available": upload_capacity(uploads), "chunkSize": CHUNK}
            if op in ("uploadStatus", "uploadCancel"):
                return upload_status(self.root, options)
            if op == "importPackage":
                return import_package(self.root, options)
            if op == "upload":
                return receive(self.root, options, stream)
            if op == "appInspect":
                return self.app_preview(options)
            if op == "inspect":
                with tempfile.TemporaryDirectory(dir=str(self.root)) as temp:
                    return self.materialize(Path(temp) / "web", options, True)
            kind = options.get("kind", "website")
            require(kind in ("project", "website"), "请选择项目或网站。")
            website = kind == "website"
            domain = (normalize if website else project_name)(options.get("domain"))
            directory = self.root / key_for(domain)
            record_path = directory / "record.json"
            record = json.loads(record_path.read_text("utf8")) if record_path.exists() else None
            linked = linked_services(self.root).get(domain)
            if linked:
                require(not record and not website, "该名称已被原服务占用。")
                return linked.operate(op, options, self.panel)
            require(op != "unlink", "仅已接管的原系统服务支持移出列表，托管项目请使用「解除托管」。")
            system = self.system_for(directory, record)
            if op == "create":
                require(not record, "此项目已在列表中，请使用「发布新版」。")
            else:
                require(record and record["domain"] == domain and is_site(record) == website,
                        "找不到该项目，请刷新列表。")
                if op == "logs":
                    return {"text": scrub(system.logs(), record)}
                if op == "probe":
                    return check_running(system, web_record(record)["domain"] if website or record.get("webDomain") else "localhost", record["current"])
                if op in WEB_READ_ACTIONS:
                    require(website or record.get("webDomain"), "尚未绑定网站。")
                    return website_edit(self.panel, web_record(record), op, options)
                require(record["revision"] == options.get("revision"), "项目已在其他窗口修改，请刷新列表后重新操作。")
            platform_info = self.panel.platform()
            require(platform_info["systemd"] and (not website or platform_info["nginx"]),
                    "请确认服务器支持 systemd。网站还需安装 Nginx。")
            system.check()
            pending = directory / "pending.json"
            if pending.exists():
                require(op in ("recover", "create"), "上次操作被中断，请先点击「恢复管理」。")
                intent = json.loads(pending.read_text("utf8"))
                if intent.get("smooth"):
                    self.recover_smooth(directory, record, intent["smooth"])
                else:
                    self.apply(system, record)
                pending.unlink()
                if record and record.get("retiring"):
                    self.schedule(directory, record["retiring"])
                if record:
                    self.prune(directory, record)
                    return {"message": "已恢复上一次保存的配置。"}
            if record and record.get("retiring"):
                self.settle(directory, record)
                retiring = record.get("retiring")
                if op == "recover":
                    if retiring:
                        self.schedule(directory, retiring)
                    return {"message": "已检查旧版收尾状态。"}
                # A dead new release must stay repairable while the old one is kept running.
                if (retiring and op in ("publish", "settings", "rollback", "restart", "start")
                        and alive(system, web_record(record)["domain"], record["current"])):
                    raise Problem("旧版正在收尾，约 %d 秒后再试。" % max(1, retiring["limit"] - elapsed(retiring)))
            require(op != "recover", "恢复操作已完成，请刷新列表。")
            if op in ("publish", "settings", "rollback", "restart", "create"):
                require(type(options.get("direct", False)) is bool, "请选择是否直接重启。")
                if "smooth" in options or "drainSeconds" in options:
                    require(op in ("create", "publish", "settings") and request not in ("appUpdate", "appInstall")
                            and not (record and app_summary(record)), "应用的平滑更新方式由清单指定。")
                    seconds = options.get("drainSeconds", 60)
                    require(type(options.get("smooth", False)) is bool and type(seconds) is int
                            and 5 <= seconds <= 600, "请选择平滑更新方式，收尾时间为 5 到 600 秒。")
            if record and (website or record.get("webDomain")) and op != "stop":
                self.panel.check(web_record(record)["domain"], record["site_id"], directory.name)
            if op in web_ops:
                if op == "appHttps":
                    result = self.panel.app_https(record, options)
                    self.panel.audit(op, domain)
                    return result
                if op == "expose":
                    require(platform_info["nginx"], "请先安装 Nginx。")
                    name = normalize(options.get("site"))
                    require(not website and not record.get("webDomain") and record["mode"] == "running"
                            and record["current"]["check"] == "http" and options.get("confirm") == name
                            and check_running(system, name, record["current"])["healthy"],
                            "请先确认服务使用 HTTP、运行正常，并确认新站域名。")
                    sid = self.panel.create(name)
                    candidate = dict(record, webDomain=name, site_id=sid, revision=secrets.token_hex(12))
                    try:
                        self.panel.route(web_record(candidate), candidate["current"]["port"])
                    except Exception:
                        with contextlib.suppress(Exception):
                            self.panel.delete_site_wrapper(name, sid)
                        raise
                    record.update(webDomain=name, site_id=sid, revision=candidate["revision"])
                    self.save(directory, record)
                    result = "已绑定域名并配置反向代理。"
                elif op == "unbind":
                    require(website or record.get("webDomain"), "尚未绑定域名。")
                    wrec = web_record(record)
                    info = self.panel.web_info(wrec)
                    req_port = options.get("port")
                    alias, port = normalize_binding(options.get("alias"), req_port if req_port is not None else None)
                    require(options.get("confirm") in (alias, "%s:%d" % (alias, port))
                            and {"name": alias, "port": port} in info["domains"], "请确认要删除的域名。")
                    if len(info["domains"]) <= 1:
                        target = self.panel.check(wrec["domain"], record["site_id"], directory.name)
                        remove_file(target)
                        self.panel.delete_site_wrapper(wrec["domain"], record["site_id"])
                        record.update(kind="project", site_id=None, revision=secrets.token_hex(12))
                        record.pop("webDomain", None)
                        self.save(directory, record)
                        result = "已删除最后一个域名，Rust 服务继续运行。"
                    else:
                        result = website_edit(self.panel, wrec, op, options)
                else:
                    require(op in WEB_ACTIONS and (website or record.get("webDomain")), "操作不适用于此项目。")
                    result = website_edit(self.panel, web_record(record), op, options)
                self.panel.audit(op, domain)
                return {"message": result}
            if request in ("appInstall", "appUpdate") and not self.compiled:
                options = self.app_options(options, record)
            if op == "publish" and app_summary(record):
                require(request == "appUpdate", "这是快捷安装的应用，请使用「更新应用」导入同一应用的新版包。")
            if op in ("create", "publish") and options.get("cargo") is True and not self.compiled:
                require(not record or record["mode"] != "detached", "请先恢复托管。")
                if website and not record:
                    self.panel.preflight(domain)
                return start_build(self.root, options, domain)
            if not record:
                if website:
                    self.panel.preflight(domain)
                directory.mkdir(mode=0o700, exist_ok=True)
                (directory / "releases").mkdir(mode=0o700, exist_ok=True)
            try:
                result = self.change(directory, system, op, domain, record, options)
            finally:
                if not pending.exists():
                    saved = json.loads(record_path.read_text("utf8")) if record_path.exists() else {}
                    self.prune(directory, saved)
            with contextlib.suppress(Exception):
                self.panel.audit(op, domain)
            return result

    @staticmethod
    def prune(directory, saved):
        keep = {r["id"] for r in (saved.get("current"), saved.get("previous")) if r}
        if saved.get("retiring"):
            keep.add(saved["retiring"]["release"])
        static = public_path(directory, {"id": ""})
        for base in (directory / "releases", static):
            if not base.is_dir() or base.resolve() != base:
                continue
            for path in base.iterdir():
                if path.name not in keep and re.fullmatch("[a-f0-9]{24}", path.name):
                    shutil.rmtree(path)

    def materialize(self, web, options, inspecting=False):
        ticket, source_dir = options.get("ticket", ""), options.get("sourceDir", "")
        entry = options.get("entry", "")
        sample = options.get("sample") is True
        require(sum(map(bool, (ticket, source_dir, sample))) == 1, "请选择一种程序来源。")
        if self.compiled is not None:
            path, info = self.compiled
            require((source_dir or ticket) and options.get("cargo") is True and info["target"] == entry and
                    info["source"] == options.get("fingerprint"), "编译任务与项目不一致。")
            os.rename(path, web)
            program = entry.split("/")[1]
            release = describe(web, program)
            require(release["sha256"] == info["sha256"], "编译结果摘要不一致，已停止发布。")
            return dict(release, sourceDir=source_dir, cargo=info, fingerprint=info["source"])
        if source_dir:
            require(inspecting or options.get("trusted") is True, "请先确认项目文件来源可信。")
            if has_manifest(source_dir):
                require(inspecting, "检测到 Rust 源码，请先识别并确认编译目标。")
                count, fingerprint = snapshot(source_dir, web, cargo=True)
                return dict(cargo_info(web, count, fingerprint), sourceDir=source_dir,
                            builder=bool(builder(self.root)))
            count, fingerprint = snapshot(source_dir, web)
            require(inspecting or options.get("fingerprint") == fingerprint,
                    "目录内容已变化，请重新识别并确认运行文件。")
            return dict(describe(web, entry, inspecting), sourceDir=source_dir,
                        fingerprint=fingerprint, skipped=count)
        if ticket:
            source = application_file(self.root, options)
        else:
            require(self.panel.platform()["sample"], "当前架构没有内置程序。")
            source = SAMPLE
        try:
            release = unpack(source, web, entry, inspecting)
            if ticket and "app" in release:
                release["fingerprint"] = sha_file(source)
            return release
        finally:
            if ticket and not inspecting:
                remove_file(source)

    def prepare(self, directory, options, previous, kind):
        version_id = secrets.token_hex(12)
        folder = directory / "releases" / version_id
        folder.mkdir(mode=0o700)
        web = folder / "web"
        release = self.materialize(web, options)
        if options.get("op") in ("appInstall", "appUpdate"):
            require(release.get("app") and release.get("fingerprint") == options["fingerprint"]
                    and release["app"]["check"] == options["check"], "程序与识别结果不一致，请重新选择。")
        else:
            require("app" not in release, "检测到快捷安装包，请从列表上方的「快捷安装」或项目的「更新应用」导入。")
        # Privileges come from the operator, never from rustsite.json.
        if (release.get("app") or {}).get("id") == "baiyun-browser":
            release["browserSandbox"] = (options.get("browserSandbox") is True
                                         if options.get("op") == "appInstall"
                                         else previous.get("browserSandbox") is True)
        sample = options.get("sample") is True
        label = options.get("version") or release["version"] or ("内置欢迎站" if sample else "发布于 " + time.strftime("%m-%d %H:%M:%S"))
        require(isinstance(label, str) and len(label) <= 48 and label.isprintable(), "版本名称最长 48 字。")
        release.update(id=version_id, version=label, date=time.strftime("%Y-%m-%d %H:%M:%S"), sample=sample)
        frontend(directory, web, release, options, kind)
        return configure(release, options, previous)

    @staticmethod
    def save(directory, record):
        write(directory / "record.json", json.dumps(record, ensure_ascii=False))

    @staticmethod
    def boot(system, current):
        if current.get("boot", True):
            system.enable()
        else:
            system.disable()

    def confirmed_route(self, record, before):
        site = web_record(record)
        if self.panel.route(site, site["current"]["port"]) is False:
            # The proxy file may have been replaced before a crash, without a reload.
            self.panel.reload()
        require(self.panel.reloaded(before), "未确认 Nginx 已重载。")

    def restore_traffic(self, system, record, routed=True):
        """Nginx must reach a healthy saved release before anything else is stopped."""
        domain, current = web_record(record)["domain"], record["current"]
        if not alive(system, domain, current):
            system.start(current)
            ready(system, domain, current)
        before = self.panel.workers() if routed else set()
        if routed:
            self.confirmed_route(record, before)
        return before

    def recover_smooth(self, directory, record, intent):
        system = self.system_for(directory, record)
        before = self.restore_traffic(system, record)
        self.boot(system, record["current"])
        if record.get("slot", "a") == intent["slot"]:
            if record.get("retiring"):
                other = self.system_for(directory, record["retiring"])
                other.check()
                other.disable()
        else:
            linger(intent["port"], before)
            self.system_for(directory, intent).stop(remove=True)

    def smooth(self, directory, system, op, record, new, options):
        old, current = record["current"], new["current"]
        site = web_record(new)
        if (op not in ("publish", "settings", "rollback", "restart") or not is_site(site)
                or record["mode"] != "running" or options.get("direct") or record.get("retiring")
                or any(r.get("check", "http") != "http" for r in (old, current))
                or not quick.can_overlap(old, current) or loopback(old) or loopback(current)
                or not alive(system, site["domain"], old)):
            return False
        memory_check(system, old)
        slot = record.get("slot", "a")
        target = "b" if slot == "a" else "a"
        ports = dict(record.get("ports", {}))
        ports[slot] = old["port"]
        if op in ("publish", "settings") and current["port"] != old["port"]:
            port = current["port"]  # already checked by change()
        else:
            used = self.used_ports(record["domain"]) | {old["port"]}
            try:
                port = choose_port(ports.get(target, 0), used)
            except Problem:
                port = choose_port(0, used)
        ports[target] = port
        current = dict(current, port=port)
        new.update(slot=target, ports=ports, current=current)
        candidate = self.system_for(directory, new)
        candidate.check()
        pending = directory / "pending.json"
        write(pending, json.dumps(dict(op=op, revision=new["revision"], smooth=dict(slot=target, port=port))))
        routed = False
        try:
            if candidate.status().get("ActiveState") not in ("inactive", "failed"):
                candidate.stop()
            candidate.start(current)
            ready(candidate, site["domain"], current)
            before = self.panel.workers()
            routed = True
            self.confirmed_route(new, before)
            self.panel.proxy_health(web_record(new))
            require(check_running(candidate, site["domain"], current)["healthy"], "切换后新版健康检查失败。")
            self.boot(candidate, current)
            policy = quick.update_policy(current) or quick.update_policy(old)
            new["retiring"] = dict(slot=slot, port=old["port"], release=old["id"], version=old["version"],
                                   token=secrets.token_hex(16), started=time.time(), limit=policy["drainSeconds"],
                                   workers=sorted(before))
            self.save(directory, new)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Problem) else "平滑更新未完成，请检查服务日志。"
            # A writer can fail after os.replace. Never roll back a committed record.
            saved = json.loads((directory / "record.json").read_text("utf8"))
            if saved["revision"] != new["revision"]:
                try:
                    before = self.restore_traffic(system, record, routed)
                    if routed:
                        linger(port, before)
                    candidate.stop(remove=True)
                    pending.unlink()
                except Exception:
                    raise Problem(reason + " 未确认恢复完成，请检查 Nginx 并点击「恢复管理」。")
                raise Problem(reason + " 旧版一直在服务。")
        try:
            system.disable()
            pending.unlink()
        except Exception:
            raise Problem("新版已接手，请点击「恢复管理」完成旧版收尾。")
        self.schedule(directory, new["retiring"])
        return True

    def apply(self, system, record):
        if not record:
            system.stop(remove=True)
            return
        record = web_record(record)
        website = is_site(record)
        require(not website or record["current"].get("check", "http") == "http", "已有域名的网站必须使用 HTTP 检查。")
        if record["mode"] == "running":
            current = record["current"]
            system.start(current)
            system.healthy(record["domain"] if website else "localhost", current)
            self.boot(system, current)
            if website:
                self.panel.route(record, current["port"])
        else:
            detached = record["mode"] == "detached"
            if website:
                try:
                    self.panel.route(record, None if detached else 0)
                except Problem:
                    if detached:
                        raise
                    try:
                        self.panel.check(record["domain"], record["site_id"], system.key)
                    except Problem:
                        pass
                    else:
                        raise
            system.stop(remove=detached)
            if record.get("ports"):
                other = {"slot": "a" if record["slot"] == "b" else "b"}
                self.system_for(self.root / site_key(record), other).stop(remove=detached)

    def change(self, directory, system, op, domain, record, options):
        old = record["current"] if record else {}
        kind = options.get("kind", "website")
        new = dict(record or {"domain": domain, "kind": kind, "site_id": None, "previous": None})
        new.update(mode="running", revision=secrets.token_hex(12))
        if new.get("webDomain"):
            kind = "website"
        if record and record["mode"] == "detached":
            require(op == "restore", "请先恢复托管。")
        if op in ("create", "publish", "settings"):
            if op == "settings":
                active = configure(old, options, old)
            else:
                active = self.prepare(directory, options, old, kind)
                if options.get("op") in ("appInstall", "appUpdate"):
                    check_application(active, options, record)
            active = runtime_options(active, options, old, kind, directory / "releases" / active["id"] / "web")
            if not active.get("app"):
                policy = quick.update_policy(old)
                if options.get("smooth", bool(policy)) and active["check"] == "http":
                    active["update"] = dict(mode="smooth", drainSeconds=options.get(
                        "drainSeconds", (policy or {}).get("drainSeconds", 60)))
                else:
                    active.pop("update", None)
            chosen = options.get("port", old.get("port", 0))
            if active["check"] == "worker":
                chosen = 0
            elif not chosen or chosen != old.get("port"):
                used = self.used_ports(domain)
                chosen = choose_port(chosen, used)
            active["port"] = chosen
            if old.get("https_only"):
                active["https_only"] = True
            new["current"] = active
            if op == "settings":
                require(active != old, "配置没有变化。")
            else:
                new["previous"] = old or None
        elif op == "rollback":
            require(record.get("previous"), "还没有可以恢复的上一版。")
            new.update(current=record["previous"], previous=old)
        elif op == "stop":
            new["mode"] = "stopped"
        elif op == "detach":
            require(options.get("confirm") == domain, "请准确输入项目名或域名后再解除托管。")
            new["mode"] = "detached"
        elif op == "restore" and new.get("slot") == "b":
            new["slot"] = "a"  # no unit is left after detach, so return to the 3.2.x layout

        if record and self.smooth(directory, system, op, record, new, options):
            result = {"message": "新版已接手，旧版正在处理完剩余请求。", "smooth": True}
            if options.get("op") == "appUpdate":
                active = new["current"]
                result.update(updated=True, domain=domain, kind=new["kind"], revision=new["revision"],
                              version=active["version"], port=active["port"], app=active["app"],
                              httpsOnly=bool(active.get("https_only")))
            return result
        if op in ("stop", "detach"):
            new.pop("retiring", None)
        if new.get("ports"):
            slot = new["slot"]
            if op == "rollback" and new["current"]["port"] and old["port"]:
                new["current"] = dict(new["current"], port=old["port"])
            new["ports"] = {k: v for k, v in new["ports"].items() if v != new["current"]["port"]}
            new["ports"][slot] = new["current"]["port"]

        installing = options.get("op") == "appInstall"
        initial_env, created_db = {}, None
        if installing:
            app = active["app"]
            values, initial_env = quick.parameters(app, options.get("inputs", {}), options.get("database"))
            # Older API clients follow appInstall with appHttps and expect a protected origin.
            secure = is_site(new) and options.get("enableHttps", True)
            if app.get("originEnv"):
                values[app["originEnv"]] = ("https://" if secure else "http://") + domain if is_site(new) else "http://127.0.0.1:%s" % active["port"]
            if app.get("mysql"):
                self.panel.mysql_info()
                database = options["database"]
                if database["mode"] == "auto":
                    database = self.panel.app_database(domain)
                    created_db = database["name"]
                else:
                    self.panel.check_empty_database(database)
                db_values = dict(database, host="127.0.0.1", port="3306")
                values.update({env: db_values[key] for key, env in app["mysql"].items()})
            active["env"] = values
            if secure:
                active["https_only"] = True
        pending = directory / "pending.json"
        write(pending, json.dumps({"op": op, "revision": new["revision"]}))
        try:
            if initial_env:
                # The build machine and saved release records never receive initialization values.
                temporary = dict(active, env=dict(active["env"], **initial_env))
                try:
                    system.start(temporary)
                    system.healthy(domain if is_site(new) else "localhost", temporary)
                finally:
                    write(directory / "environment", environment(directory.name, active))
            if not record and is_site(new):
                system.start(new["current"])
                system.healthy(domain, new["current"])
                new["site_id"] = self.panel.create(domain)
                record = dict(new, mode="detached")
                self.save(directory, record)
                self.boot(system, new["current"])
                self.panel.route(new, new["current"]["port"])
            else:
                self.apply(self.system_for(directory, new), new)
            self.save(directory, new)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Problem) else "发布未完成，请检查面板服务和运行日志。"
            if created_db:
                reason += " 已保留本次数据库 %s，请先检查站点列表和数据库，勿反复创建。" % created_db
            try:
                self.apply(system, record)
            except Exception:
                raise Problem(reason + " 自动恢复未完成，请检查运行日志并点击「恢复管理」。")
            pending.unlink()
            if record and op == "create":
                raise Problem(reason + " 已保留新建的宝塔网站，修复后可点「恢复托管」。")
            raise Problem(reason + (" 已恢复原有配置。" if record else " 没有启用新程序。"))
        pending.unlink()
        if installing or options.get("op") == "appUpdate":
            return {"message": "应用已启动并通过检查。", "updated": not installing, "domain": domain, "kind": new["kind"],
                    "revision": new["revision"], "version": active["version"], "port": active["port"],
                    "app": active["app"], "httpsOnly": bool(active.get("https_only"))}
        messages = {"create": "网站已启动。解析域名后，点「管理 → SSL」申请证书。" if is_site(new)
                    else "项目已启动，无需域名。可在「管理」检查进程和运行日志。",
                    "publish": "新版已通过检查，可在项目概况恢复上一版。", "rollback": "已恢复上一版程序及其配置。",
                    "detach": "已解除托管，历史版本、数据与原目录均保留。",
                    "stop": "已停止程序并关闭开机启动。" + ("网站暂时返回 503。" if is_site(new) else ""),
                    "settings": "配置已保存，程序已通过启动检查。"}
        return {"message": messages.get(op, "程序已启动并通过检查。")}

if __name__ == "__main__":
    if (len(sys.argv) == 5 and sys.argv[1] == "drain" and re.fullmatch("brs-[0-9a-f]{16}", sys.argv[3])
            and re.fullmatch("[0-9a-f]{32}", sys.argv[4])):
        root = Path(sys.argv[2])
        Manager(Baota(None), root).drain(root / sys.argv[3], sys.argv[4])
