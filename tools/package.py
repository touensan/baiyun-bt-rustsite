"""Bundle only the plugin payload on the isolated build host."""
import hashlib
import json
import re
import stat
import zipfile
from pathlib import Path

package = Path("rustsite")
out = Path("output")
out.mkdir(exist_ok=True)
files = ["market.py", "info.json", "install.sh", "icon.svg", "icon.png", "welcome",
         "quick.py", "catalog.json", "index.html", "rustsite_main.py", "manager.py", "cargo_job.py", "remote_cargo.py"]
meta = json.loads((package / "info.json").read_text())
assert meta["name"] == "rustsite" and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", meta["versions"])
assert (package / "icon.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
assert (package / "welcome").read_bytes() == Path("sample-verified/welcome").read_bytes()
assert f'MANAGER = "{meta["versions"]}"' in (package / "quick.py").read_text().splitlines()
assert not any(name.endswith(".zip") for name in files)
path = out / "rustsite.zip"
with zipfile.ZipFile(path, "w") as archive:
    for name in sorted(files):
        resource = package / name
        assert resource.is_file() and not resource.is_symlink()
        item = zipfile.ZipInfo(resource.as_posix(), date_time=(2026, 12, 28, 0, 0, 0))
        item.external_attr = (stat.S_IFREG | (0o700 if name == "install.sh" else 0o600)) << 16
        archive.writestr(item, resource.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
with zipfile.ZipFile(path) as archive:
    assert archive.testzip() is None
    assert set(archive.namelist()) == {"rustsite/" + n for n in files}
    for name in archive.namelist():
        assert archive.read(name) == Path(name).read_bytes()
print("ZIP verified", path, hashlib.sha256(path.read_bytes()).hexdigest())
