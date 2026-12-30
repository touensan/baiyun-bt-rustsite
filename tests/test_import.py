"""Publish packages through authenticated Manager operations in a private test tree."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import manager as m
from test_sites import Panel, Process, package


class Imports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.project = self.base / "projects"
        self.project.mkdir()
        roots = patch.object(m, "PROJECT_ROOTS", (self.project,))
        roots.start()
        self.addCleanup(roots.stop)
        self.root = self.base / "private"
        self.call = m.Manager(Panel(self.base), self.root, Process).dispatch

    def test_server_file_is_a_snapshot(self):
        data = package([("server", m.SAMPLE.read_bytes())])
        good = self.project / "安装包.zip"
        good.write_bytes(data)
        link = self.project / "unsafe.zip"
        link.symlink_to(good)
        self.assertEqual(self.call(dict(op="browse", packages=True, path=str(self.project)))["files"],
                         [dict(path=str(good), size=len(data))])
        result = self.call(dict(op="importPackage", path=str(good)))
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        good.write_bytes(b"replaced")
        preview = self.call(dict(op="inspect", size=len(data), ticket=result["ticket"]))
        self.assertEqual(preview["entry"], "server")
        self.call(dict(op="uploadCancel", ticket=result["ticket"]))
        self.assertFalse(any((self.root / "uploads").iterdir()))
        for path in (good, link, self.project, m.SAMPLE, self.project / "../x.zip"):
            with self.assertRaises(m.Problem):
                self.call(dict(op="importPackage", path=str(path)))
        good.write_bytes(m.SAMPLE.read_bytes())
        copied = self.call(dict(op="importPackage", path=str(good)))
        self.assertEqual(copied["sha256"], m.sha_file(m.SAMPLE))
        os.link(good, self.project / "other.zip")
        with self.assertRaises(m.Problem):
            self.call(dict(op="importPackage", path=str(good)))

    def test_resume_and_cancel(self):
        data = b"x" * m.CHUNK
        request = dict(op="upload", offset=0, size=m.CHUNK + 4)
        with self.assertRaises(m.Problem):
            self.call(dict(request, chunkSha256="bad"), io.BytesIO(data))
        part = self.call(request, io.BytesIO(data))
        request.update(part)
        self.assertEqual(self.call(dict(request, op="uploadStatus"))["offset"], m.CHUNK)
        with self.assertRaises(m.Problem):
            self.call(dict(request, size=m.CHUNK + 3), io.BytesIO(b"bad"))
        with self.assertRaises(m.Problem):
            self.call(dict(request, size=m.CHUNK, op="inspect"))
        self.call(dict(request, chunkSha256=hashlib.sha256(b"done").hexdigest()), io.BytesIO(b"done"))
        self.assertEqual(self.call(dict(request, op="uploadStatus"))["offset"], request["size"])
        self.assertEqual(m.application_file(self.root, request).read_bytes(), data + b"done")
        self.call(dict(request, op="uploadCancel"))
        with self.assertRaises(m.Problem):
            self.call(dict(request, op="uploadStatus"))
        with self.assertRaises(m.Problem):
            self.call(dict(op="uploadCancel", ticket="../lock"))
        other = self.call(dict(op="upload", offset=0, size=m.CHUNK + 1), io.BytesIO(data))
        self.call(dict(op="uploadCancel", ticket=other["ticket"]))
        self.assertFalse(any((self.root / "uploads").iterdir()))

    def test_preflight_guards(self):
        self.assertEqual(self.call(dict(op="uploadLimits"))["chunkSize"], m.CHUNK)
        with patch.object(m, "upload_capacity", return_value=2):
            with self.assertRaisesRegex(m.Problem, "磁盘"):
                self.call(dict(op="upload", size=3, offset=0), io.BytesIO(b"bad"))
            source = self.project / "x.zip"
            source.write_bytes(package([("large", b"A" * 10000)]))
            with self.assertRaisesRegex(m.Problem, "磁盘"):
                m.unpack(source, self.base / "extract")
            self.assertFalse((self.base / "extract/large").exists())
        with self.assertRaises(m.Problem):
            self.call(dict(op="upload", size=1 << 60, offset=0), io.BytesIO(b"x"))

    @unittest.skipUnless(os.environ.get("TEST_LARGE_IMPORT") == "1", "opt-in 2 GiB ZIP64 test")
    def test_zip64_upload_and_install(self):
        # A real ZIP64 stored member with sparse zero runs keeps the test disk footprint small.
        path = self.project / "large.zip"
        meta = dict(entry="demo", version="1.0.0", app=dict(schema=1, id="demo", access="internal"))
        with path.open("w+b") as output:
            class Sparse:
                tell, seek, flush = output.tell, output.seek, output.flush

                def write(self, data):
                    m.write_block(output, data)
                    return len(data)

            with zipfile.ZipFile(Sparse(), "w") as archive:
                archive.write(m.SAMPLE, "demo")
                archive.writestr("rustsite.json", json.dumps(meta))
                with archive.open("data/padding", "w", force_zip64=True) as f:
                    block = bytes(m.CHUNK)
                    for _ in range(1025):
                        f.write(block)
                    f.write(b"finish")
        size = path.stat().st_size
        self.assertGreater(size, 2**31)
        snapshot = self.call(dict(op="importPackage", path=str(path)))
        self.call(dict(op="uploadCancel", ticket=snapshot["ticket"]))
        opts = dict(op="upload", size=size, offset=0)
        with path.open("rb") as source:
            while opts["offset"] < size:
                part = self.call(opts, io.BytesIO(source.read(m.CHUNK)))
                opts.update(part)
                if opts["offset"] == m.CHUNK * 1024:
                    self.assertEqual(self.call(dict(opts, op="uploadStatus"))["offset"], 2**31)
        args = dict(ticket=opts["ticket"], size=size)
        info = self.call(dict(args, op="appInspect"))
        self.assertEqual(info["fingerprint"], snapshot["sha256"])
        self.call(dict(args, op="appInstall", domain="demo", kind="project", consent=True,
                       fingerprint=info["fingerprint"]))
        file, = self.root.glob("brs-*/releases/*/web/data/padding")
        self.assertEqual(file.stat().st_size, 1025 * m.CHUNK + 6)
        with file.open("rb") as f:
            f.seek(-6, os.SEEK_END)
            self.assertEqual(f.read(), b"finish")
        print("ZIP64 bytes", size, "member bytes", file.stat().st_size, "SHA256", info["fingerprint"])
