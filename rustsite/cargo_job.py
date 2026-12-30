"""Private transient worker. Only Manager.start_build creates its request."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess as sp
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import manager as m

STAGES = {"source": "正在核对源码和启动目标…", "transfer": "正在连接远程构建节点并校验文件…",
          "capacity": "正在检查构建节点的可用空间和资源…", "deps": "正在核对 Cargo.lock 和项目依赖…",
          "compile": "正在隔离环境中编译 Release 版本…", "archive": "正在校验并归档编译结果…",
          "verify": "正在接收 Linux 程序并核对完整性…", "deploy": "正在启动程序并检查运行状态…"}


def transfer(host, work, source, info, options, report):
    # The command and its bootstrap are constant. All untrusted inputs travel as
    # framed data over stdin. Per-file hashes cover the same bytes as the preview.
    script = (HERE / "remote_cargo.py").read_bytes()
    boot = ("import sys,hashlib;src=sys.stdin.buffer.read(%d);"
            "assert hashlib.sha256(src).hexdigest()=='%s';exec(compile(src,'builder','exec'))"
            % (len(script), hashlib.sha256(script).hexdigest()))
    params = {"project": m.key_for(options["domain"]), "target": options["entry"],
              "source": info["fingerprint"], "features": sorted(set(options.get("features", []))),
              "noDefault": options.get("noDefault", False),
              "files": [(n, (source / n).stat().st_size, m.sha_file(source / n)) for n in info["files"]]}
    raw = json.dumps(params, ensure_ascii=False).encode() + b"\n"
    m.require(len(raw) < 2560000, "源码文件列表过长，请精简目录。")
    args = ["/usr/bin/ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=15",
            "-oForwardAgent=no", "-oClearAllForwardings=yes", "-oServerAliveInterval=20",
            "-oServerAliveCountMax=3", host, "/usr/bin/python3 -IB -c " + shlex.quote(boot)]
    env = {"HOME": "/root", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
    report("transfer")
    offline = "未能连接远程构建节点或传输已中断，请检查 SSH 别名、主机校验与网络。"
    bundle = work / "artifact.tar.zst"
    with sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, env=env) as proc:
        try:
            proc.stdin.write(script)
            proc.stdin.write(raw)
            proc.stdin.flush()
            # Wait for the capacity gate before sending any project contents.
            while True:
                line = proc.stdout.readline(8192)
                m.require(line and line.endswith(b"\n"), offline)
                event = json.loads(line)
                stage = event["stage"]
                if stage == "error":
                    raise m.Problem(event["message"][:2000])
                if stage == "result":
                    break
                if stage == "send":
                    report("transfer")
                    for name in info["files"]:
                        with (source / name).open("rb") as part:
                            shutil.copyfileobj(part, proc.stdin, 131072)
                    proc.stdin.close()
                else:
                    m.require(stage in STAGES, offline)
                    report(stage)
            report("verify")
            length = event["size"]
            m.require(0 < length <= m.MAX_UPLOAD + m.MIB, "构建归档过大。")
            m.available(work, length + m.MAX_UPLOAD * 2)
            with bundle.open("xb") as dst:
                while length:
                    block = proc.stdout.read(min(131072, length))
                    m.require(block, offline)
                    length -= len(block)
                    dst.write(block)
            m.require(not proc.stdout.read(1) and proc.wait(timeout=30) == 0, offline)
        except (BrokenPipeError, ValueError, KeyError, sp.TimeoutExpired):
            raise m.Problem(offline)
        finally:
            if proc.poll() is None:
                proc.kill()
    m.require(m.sha_file(bundle) == event["bundle"], "构建归档 SHA-256 不匹配。")
    return dict(target=options["entry"], features=params["features"], noDefault=params["noDefault"],
                source=params["source"], **{k: event[k] for k in ("lock", "cache", "fingerprint", "sha256", "compiler")})


def unpack_artifact(work, path, digest):
    archive = work / "artifact.tar.zst"
    error = "编译产物路径、格式或校验值异常，请重新编译。"
    with sp.Popen(["/usr/bin/zstd", "-qdc", str(archive)], stdin=sp.DEVNULL, stdout=sp.PIPE,
                  stderr=sp.DEVNULL) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
                seen = False
                for item in tar:
                    if item.name == "." and item.isdir() and not seen:
                        continue
                    m.require(not seen and item.name == "./program" and item.isreg()
                              and not item.issparse() and 20 < item.size <= m.MAX_UPLOAD, error)
                    with tar.extractfile(item) as src, path.open("xb") as dst:
                        shutil.copyfileobj(src, dst, 131072)
                    seen = True
                m.require(seen, error)
            while proc.stdout.read(65536):
                pass
            m.require(proc.wait(timeout=15) == 0, error)
        finally:
            if proc.poll() is None:
                proc.kill()
    m.require(m.sha_file(path) == digest, error)
    # Check ELF without executing a program or its loader as the panel account.
    m.require(m.elf(path).startswith(b"\x7fELF\x02\x01\x01"), error)
    program_headers = m.run("/usr/bin/readelf", "-Wl", path)
    m.require("INTERP" not in program_headers and "LOAD" in program_headers, "需要无外部加载器的 Linux musl 程序。")



def execute(manager, options, work, report):
    m.build_options(options)
    host = m.builder(manager.root)
    m.require(host, "构建机配置缺失或权限异常。")
    source = work / "source"
    app = options["op"] in ("appInstall", "appUpdate")
    if app:
        info = m.application_tree(manager.root, options, source)
        m.require(info["cargo"] and info["entry"] == options["entry"] and
                  options["fingerprint"] == info["fingerprint"], "源码已变化，请重新识别。")
        if options.get("ticket"):
            m.remove_file(m.application_file(manager.root, options))
    else:
        skipped, fingerprint = m.snapshot(options["sourceDir"], source, cargo=True)
        m.require(options["fingerprint"] == fingerprint, "识别后源码已变化，请重新识别并确认。")
        info = m.cargo_info(source, skipped, fingerprint)
    m.require(options["entry"] in info["entries"], "未找到所选 Cargo 启动目标。")
    proof = transfer(host, work, source, info, options, report)
    web = work / "web"
    web.mkdir()
    web.chmod(0o755)
    name = options["entry"].split("/")[1]
    unpack_artifact(work, web / name, proof["sha256"])
    if app:
        os.rename(source / "rustsite.json", web / "rustsite.json")
    for filename in info["files"]:
        if m.runtime_asset(filename):
            dst = web / filename
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(source / filename, dst)
    for folder, _, _ in os.walk(web):
        os.chmod(folder, 0o755)
    report("deploy", cache=proof["cache"], compiler=proof["compiler"])
    manager.compiled = (web, proof)
    # Re-acquire the normal publish lock and recheck revision, domain, port,
    # service ownership, website and health. No project lock during compilation.
    try:
        result = manager.dispatch(options)
        if app:
            report("deploy", installed=result)
        return result["message"]
    finally:
        manager.compiled = None


def worker(job):
    if not re.fullmatch("[a-f0-9]{24}", job):
        return
    work = m.ROOT / ("job-" + job)
    status_path = m.ROOT / "build.json"
    status = json.loads(status_path.read_text())
    if status["id"] != job or status["done"]:
        return

    def report(stage, **fields):
        status.update(stage=stage, message=STAGES[stage], **fields)
        m.write(status_path, json.dumps(status))
    try:
        private = work / "request.json"
        options = json.loads(private.read_text())
        private.unlink()
        m.require(options.get("op") in ("create", "publish", "appInstall", "appUpdate") and options.get("cargo") is True
                  and options.get("entry") == status["target"], "无效的编译任务。")
        os.chdir(m.PANEL)
        sys.path[1:1] = [str(m.PANEL), str(m.PANEL / "class")]
        import public
        result = execute(m.Manager(m.Baota(public)), options, work, report)
        status.update(success=True, message=result)
    except m.Problem as exc:
        status.update(message=str(exc))
    except Exception as exc:
        status.update(message="任务未完成，请检查构建环境、面板服务与文件权限（%s）。" % type(exc).__name__)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        status.update(done=True, finished=int(time.time()))
        m.write(status_path, json.dumps(status))


if __name__ == "__main__":
    worker(sys.argv[1])

