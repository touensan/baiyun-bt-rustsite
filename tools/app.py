"""Create a standalone application ZIP from an explicit list of files. No Cargo execution."""
import argparse
import shutil
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rustsite"))
import manager as m


def pack(root, output, binary=None):
    root = root.absolute()
    m.require(root.resolve() == root, "请选择真实项目目录。")
    meta = m.quick.read(root / "rustsite.json")
    m.require("app" in meta, "需要 app 清单。")
    m.valid_args(meta.get("args", []))
    files = {"rustsite.json": root / "rustsite.json"}
    if binary:
        header = m.elf(binary)
        m.require(header.startswith(b"\x7fELF\x02\x01\x01") and header[18:20] in (b"\x3e\0", b"\xb7\0"),
                  "需要 Linux x86_64 或 aarch64 的 ELF 程序。")
        files[meta["entry"]] = binary
    else:
        m.require((root / "Cargo.toml").is_file() and (root / "Cargo.lock").is_file(), "源码需要 Cargo.toml 和 Cargo.lock。")
    # Skip build products, dependencies and hidden directories even for source exports.
    import os
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in {
            "target", "node_modules", "__pycache__", "data", "backup", "backups", "logs", "private",
            "upload", "uploads", "credentials", "secrets", "cache"}]
        for name in names:
            path = Path(folder) / name
            rel = path.relative_to(root)
            if name.startswith(".") or name in ("README.md", "rustsite.json"):
                continue
            if (m.runtime_asset(rel.as_posix()) if binary else m.source_file(rel)):
                m.safe_path(rel.as_posix())
                files[rel.as_posix()] = path
    m.require(all(p.is_file() and p.absolute() == p.resolve() for p in files.values()),
              "打包文件不能是链接。")
    m.require(len(files) <= 5000 and (binary or sum(p.stat().st_size for p in files.values()) <= 64 * m.MIB), "请精简项目文件。")
    if not binary:
        m.require(any(name.endswith(".rs") for name in files), "源码包缺少 .rs 文件。")
    with output.open("xb") as dest:
        try:
            with zipfile.ZipFile(dest, "w") as archive:
                for name, path in sorted(files.items()):
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = (0o100755 if path == binary else 0o100644) << 16
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    entry.file_size = path.stat().st_size
                    with path.open("rb") as src, archive.open(entry, "w") as target:
                        shutil.copyfileobj(src, target, 1024 * 1024)
                    print(name)
            dest.flush()
        except BaseException:
            output.unlink()
            raise
    print(m.sha_file(output), output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("output", type=Path)
    origin = cli.add_mutually_exclusive_group(required=True)
    origin.add_argument("--binary", type=Path)
    origin.add_argument("--source", action="store_true")
    args = cli.parse_args()
    try:
        pack(args.project, args.output, args.binary)
    except m.Problem as error:
        sys.exit(str(error))
