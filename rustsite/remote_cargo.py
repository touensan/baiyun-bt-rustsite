"""Executed on the configured build node over SSH. No panel credentials or runtime options are sent."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess as sp
import sys
import tarfile
import tempfile
from pathlib import Path

PIPE = Path("/root/.codex/build-pipeline")
# Choose once. Never switch profiles to work around an existing node's limits or a build failure.
MANAGED = PIPE.exists()
BASE = Path("/www/cache/codex-build" if MANAGED else "/var/cache/rustsite-builder")
ART = PIPE / "bin/codex-artifact"
TOOL = (BASE / "toolchains/rustup-1.98.1/toolchains/1.98.1-x86_64-unknown-linux-gnu"
        if MANAGED else Path("/opt/rustsite-builder/rust"))
TARGET = "x86_64-unknown-linux-musl"
LIMIT = 256 * 1024 * 1024
RUSTFLAGS = "-C target-feature=+crt-static"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/nonexistent", "LC_ALL": "C", "CODEX_BUILD_ARTIFACT_BACKEND": "local",
       "CODEX_BUILD_ARTIFACT_ROOT": str(BASE / "artifacts"), "CODEX_BUILD_CACHE_ROOT": str(BASE / "cache")}


class Failure(Exception):
    pass


def check(ok, msg="构建请求校验失败，请重新识别源码。"):
    if not ok:
        raise Failure(msg)


def notice(stage, **fields):
    print(json.dumps(dict(stage=stage, **fields)), flush=True)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command(*args, env=ENV):
    result = sp.run(list(map(str, args)), env=env, stdin=sp.DEVNULL, stdout=sp.PIPE,
                    stderr=sp.DEVNULL, timeout=180)
    check(result.returncode not in (50, 80), "构建区达到容量保护线，已暂停。请管理员清理旧构建文件。")
    check(result.returncode == 0, "构建机工具或归档异常，请检查构建流水线和可用空间。")
    return result.stdout.decode().strip()


def preflight():
    check(TOOL.joinpath("bin/rustc").is_file() and (TOOL / "lib/rustlib" / TARGET).is_dir(),
          "构建机缺少 Rust 或 Linux musl 目标。")
    for path in (BASE, Path("/tmp")):
        fs = os.statvfs(path)
        disk = shutil.disk_usage(path)
        check(not fs.f_flag & os.ST_RDONLY and disk.free >= max(23 * 1024**3, disk.total // 10 + 3 * 1024**3)
              and (not fs.f_files or fs.f_favail > fs.f_files // 10), "构建机磁盘空间或 inode 不足。")
    mem = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1])
    check(mem > 2500000 and os.getloadavg()[0] < 0.85 * os.cpu_count(),
          "构建机当前负载较高或内存不足，请稍后重试。")
    if MANAGED:
        command(PIPE / "bin/codex-build-budget", "check", 3 * 1024**3)
    else:
        check(BASE.is_dir() and not BASE.is_symlink() and BASE.stat().st_uid == 0
              and not BASE.stat().st_mode & 0o077 and TOOL.resolve().stat().st_uid == 0
              and all(shutil.which(x) for x in ("zstd", "bwrap", "musl-gcc", "readelf", "systemd-run")),
              "请检查独立构建机的缓存目录权限、Rust 工具链、musl、zstd 和 bubblewrap。")


def receive(request, source):
    files = request["files"]
    check(0 < len(files) <= 5000 and re.fullmatch("brs-[0-9a-f]{16}", request["project"]))
    total = 0
    hashes = {}
    for name, size, digest in files:
        total += size
        check(0 <= size and total <= 64 * 1024**2 and len(name) < 240 and name not in hashes and
              all(p and not p.startswith(".") and p.isprintable() and "\\" not in p for p in name.split("/")))
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            while size:
                part = sys.stdin.buffer.read(min(131072, size))
                check(part, "源码传输中断，请重试。")
                size -= len(part)
                out.write(part)
        path.chmod(0o644)
        hashes[name] = sha(path)
        check(hashes[name] == digest, "源码校验不一致，请重新选择。")
    check("Cargo.toml" in hashes and hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
          == request["source"])
    for current, _, _ in os.walk(source):
        os.chmod(current, 0o755)
    target = request["target"].split("/")
    check(len(target) == 2 and all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,95}", s) for s in target))
    check(all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_+.-]{0,63}", f) for f in request["features"]))
    return target


def cargo(work, home, args, network=False, writable=False):
    # Only Cargo's dependency resolution has network. Rustc, build scripts and
    # procedural macros see a read-only source tree, no network and no host home.
    source = work / "src"
    out = work / "target"
    cmd = ["systemd-run", "--quiet", "--pipe", "--wait", "--collect", "-p", "MemoryMax=2G",
           "-p", "CPUQuota=200%", "-p", "TasksMax=120", "-p", "RuntimeMaxSec=1100",
           "-p", "LimitFSIZE=536870912", "-p", "Nice=10", "-p", "KillMode=control-group",
           "/usr/bin/bwrap", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
           "--die-with-parent", "--new-session", "--clearenv", "--ro-bind", "/usr", "/usr",
           "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
           "--ro-bind", str(TOOL), "/rust", "--dev", "/dev", "--proc", "/proc",
           "--perms", "01777", "--tmpfs", "/tmp",
           "--bind" if writable else "--ro-bind", str(source), "/src", "--chdir", "/src",
           "--bind" if network else "--ro-bind", str(home), "/cargo", "--bind", str(out), "/target"]
    if network:
        check(args[0] in ("generate-lockfile", "fetch"))
        cmd += ["--perms", "0755", "--dir", "/etc", "--perms", "0755", "--dir", "/etc/ssl",
                "--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf",
                "--ro-bind", "/etc/ssl/certs", "/etc/ssl/certs"]
    else:
        cmd += ["--unshare-net"]
    for k, v in {"PATH": "/rust/bin:/usr/bin", "HOME": "/tmp", "CARGO_HOME": "/cargo",
                 "CARGO_TARGET_DIR": "/target", "CARGO_HTTP_TIMEOUT": "35", "CARGO_NET_RETRY": "2",
                 "CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER": "rust-lld",
                 "CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_RUSTFLAGS": RUSTFLAGS,
                 "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER": "gcc", "HOST_CC": "gcc",
                 "CC_x86_64_unknown_linux_musl": "musl-gcc", "CARGO_INCREMENTAL": "0",
                 "LC_ALL": "C", "CARGO_TERM_COLOR": "never"}.items():
        cmd.extend(["--setenv", k, v])
    cmd += ["/usr/bin/setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
            "--no-new-privs", "--bounding-set=-all", "/rust/bin/cargo", "--config", 'source.crates-io.replace-with="mirror"',
            "--config", 'source.mirror.registry="sparse+https://rsproxy.cn/index/"'] + args
    # Drain output continuously, retaining only diagnostics. Never forward printed
    # source lines, custom build output, ANSI codes, environment or shell commands.
    errors = []
    with sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, env=ENV) as proc:
        while True:
            raw = proc.stdout.readline(8192)
            if not raw:
                break
            line = raw.decode("utf8", "replace").strip()
            if (re.match(r"^(error(\[E\d+\])?:|-->\s+[^ ]+\.rs:\d+|failed to (download|get|select)|no matching package)", line)
                    and not re.search(r"(?i)(://|password|token|key|secret|authorization|cookie)", line)):
                errors.append("".join(c for c in line if c.isprintable())[:220])
                errors = errors[:8]
        if proc.wait():
            hint = ("依赖解析失败，请检查 Cargo.toml、Cargo.lock 和镜像连通性。" if network else
                    "编译失败，请检查源码、Cargo 特性或 musl 依赖。")
            raise Failure(hint + ("\n" + "\n".join(errors) if errors else ""))


def prepare_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    check(not path.is_symlink() and path.is_dir())
    os.chown(path, 65534, 65534)


def verify_binary(work, binary):
    # Build output is untrusted. Resolve each component without following links.
    base = work / "target"
    for part in (TARGET, "release"):
        base = base / part
        check(stat.S_ISDIR(base.lstat().st_mode))
    path = base / binary
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_size <= LIMIT, "编译产物不是普通程序或超过 256 MiB。")
    folder = work / "output"
    folder.mkdir()
    shutil.copyfile(path, folder / "program")
    (folder / "program").chmod(0o600)
    headers = command("readelf", "-Wl", folder / "program")
    check("LOAD" in headers and "INTERP" not in headers and "NEEDED" not in
          command("readelf", "-Wd", folder / "program"), "未得到可直接运行的静态 Linux 程序。")
    return folder


def send_portable(work, output, key, lock_sha, compiler):
    # The isolated SSH helper sends the same one-file archive as a managed builder.
    # No shared writable build tree or persistent application data on a standalone host.
    bundle = work / "artifact.tar.zst"
    command("tar", "--sort=name", "--mtime=@0", "--owner=0", "--group=0", "--zstd",
            "-cf", bundle, "-C", output, ".")
    size = bundle.stat().st_size
    check(0 < size <= LIMIT + 1048576)
    notice("result", size=size, sha256=sha(output / "program"), bundle=sha(bundle),
           fingerprint=key, cache=False, lock=lock_sha, compiler=compiler)
    with bundle.open("rb") as stream:
        shutil.copyfileobj(stream, sys.stdout.buffer, 131072)


def build(work, request):
    source = work / "src"
    source.mkdir()
    pkg, binary = receive(request, source)
    notice("deps")
    project = "bt-rustsite-" + request["project"]
    prepare_dir(work / "target")
    lock = source / "Cargo.lock"
    if not lock.exists():
        resolver = work / "resolver"
        prepare_dir(resolver)
        os.chown(source, 65534, 65534)
        cargo(work, resolver, ["generate-lockfile"], network=True, writable=True)
        check(lock.is_file() and not lock.is_symlink() and lock.stat().st_size <= 2 * 1024**2)
        lock.chmod(0o644)
    lock_sha = sha(lock)
    flags = ["build", "--release", "--frozen", "--target", TARGET, "--jobs", "2",
             "--package", pkg, "--bin", binary]
    if request["features"]:
        flags += ["--features", ",".join(request["features"])]
    if request["noDefault"]:
        flags += ["--no-default-features"]
    archive = work / "source.tar"
    with tarfile.open(archive, "w") as tar:
        for p in sorted(source.rglob("*")):
            if p.is_file():
                check(not p.is_symlink())
                item = tarfile.TarInfo(p.relative_to(source).as_posix())
                item.size = p.stat().st_size
                with p.open("rb") as content:
                    tar.addfile(item, content)
    compiler = command(TOOL / "bin/rustc", "-V")
    spec = {"recipe": 2, "rustc": compiler, "cargo": command(TOOL / "bin/cargo", "-V"), "target": TARGET,
            "linker": "rust-lld", "rustflags": RUSTFLAGS, "gcc": command("musl-gcc", "-dumpfullversion"),
            "musl": command("dpkg-query", "-W", "musl"),
            "lock": lock_sha, "flags": flags, "command": ["cargo"] + flags}
    (work / "spec.json").write_text(json.dumps(spec, sort_keys=True))
    if not MANAGED:
        key = hashlib.sha256((sha(archive) + sha(work / "spec.json")).encode("ascii")).hexdigest()
        home = work / "dependencies"
        prepare_dir(home)
        cargo(work, home, ["fetch", "--locked", "--target", TARGET], network=True)
        notice("compile")
        cargo(work, home, flags)
        output = verify_binary(work, binary)
        notice("archive")
        return send_portable(work, output, key, lock_sha, compiler)
    key = command(ART, "fingerprint", archive, work / "spec.json")
    store = BASE / "artifacts" / project / key / TARGET
    hit = (store / "manifest.json").is_file()
    if not hit:
        base = command("/bin/sh", "-ec", '. /root/.codex/build-pipeline/cache-env.sh; '
                       'codex_cache_env rust "$1" rustc-1.98.1 "$2"', "cargo-cache", project,
                       TARGET + "-" + lock_sha)
        home = Path(base) / "cargo-home"
        prepare_dir(home)
        cargo(work, home, ["fetch", "--locked", "--target", TARGET], network=True)
        notice("compile")
        cargo(work, home, flags)
        output = verify_binary(work, binary)
        notice("archive")
        command(ART, "publish", project, key, TARGET, output)
    manifest = json.loads((store / "manifest.json").read_text())
    bundle = store / "artifact.tar.zst"
    size = bundle.stat().st_size
    check(manifest["bundleSha256"] == sha(bundle) and manifest["fingerprint"] == key and
          manifest["platform"] == TARGET and manifest["project"] == project and size <= LIMIT + 1048576)
    digest = re.fullmatch(r"([0-9a-f]{64})  \./program\n", (store / "files.sha256").read_text())
    check(digest and (hit or digest[1] == sha(output / "program")))
    notice("result", size=size, sha256=digest[1], bundle=manifest["bundleSha256"],
           fingerprint=key, cache=hit, lock=lock_sha, compiler=compiler)
    with bundle.open("rb") as stream:
        shutil.copyfileobj(stream, sys.stdout.buffer, 131072)


def main():
    request = json.loads(sys.stdin.buffer.readline(2560000))
    notice("capacity")
    preflight()
    notice("send")
    with tempfile.TemporaryDirectory(prefix="rustsite.", dir=BASE) as folder:
        build(Path(folder), request)


if __name__ == "__main__":
    try:
        main()
    except Failure as exc:
        notice("error", message=str(exc))
    except Exception as exc:
        notice("error", message="构建环境未就绪，请检查工具链或任务资源限制（%s）。" % type(exc).__name__)

