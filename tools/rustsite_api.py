"""RustSite 3.1 client. Requires requests. Pass the panel URL and secret from a private store."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

import requests


class RustSite:
    def __init__(self, panel, key):
        url = urlsplit(panel)
        if (not key or not url.hostname or url.username or url.password or url.query or url.fragment
                or url.path not in ("", "/") or (url.scheme != "https" and
                not (url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost")))):
            raise ValueError("请提供 HTTPS 面板根地址和 API 密钥。HTTP 仅限本机回环。")
        self.url = panel.rstrip("/") + "/plugin?action=a&name=rustsite&s=manage"
        self._key_hash = hashlib.md5(key.encode()).hexdigest()

    def call(self, op, *, chunk=None, **options):
        stamp = str(int(time.time()))
        token = hashlib.md5((stamp + self._key_hash).encode()).hexdigest()
        body = json.dumps(dict(options, op=op), ensure_ascii=False).encode()
        files = {"options": ("options.json", body, "application/json")}
        if chunk is not None:
            files["chunk"] = ("part.bin", chunk, "application/octet-stream")
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(self.url, data={"request_time": stamp, "request_token": token},
                                    files=files, timeout=(10, 300), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError("面板 HTTP %s，请检查地址和 API 权限。" % response.status_code)
        try:
            result = response.json()
        except ValueError:
            raise RuntimeError("面板没有返回 JSON，请检查 API 认证。") from None
        if not isinstance(result, dict) or result.get("status") is not True:
            raise RuntimeError(result.get("msg", "请求失败") if isinstance(result, dict) else "面板响应异常")
        return result["data"]

    def upload(self, path):
        path = Path(path)
        size = path.stat().st_size
        if not path.is_file() or size <= 0:
            raise ValueError("请选择非空发布文件。")
        offset, ticket = 0, ""
        with path.open("rb") as stream:
            while offset < size:
                part = stream.read(min(size - offset, 2 * 1024**2))
                if not part:
                    raise RuntimeError("文件在上传时发生变化。")
                reply = self.call("upload", chunk=part, chunkSha256=hashlib.sha256(part).hexdigest(), size=size, offset=offset, ticket=ticket)
                offset += len(part)
                if reply["offset"] != offset or (ticket and ticket != reply["ticket"]):
                    raise RuntimeError("分片响应异常。")
                ticket = reply["ticket"]
        return {"ticket": ticket, "size": size}


if __name__ == "__main__":
    client = RustSite(os.environ["BT_PANEL_URL"], os.environ["BT_API_KEY"])
    options = json.load(sys.stdin)
    print(json.dumps(client.call(**options), ensure_ascii=False, indent=2))
