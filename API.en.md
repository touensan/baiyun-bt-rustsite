# BT Panel API quick start

[Full operation reference in Chinese](API.md) · [Python client](tools/rustsite_api.py)

Enable panel API access and restrict its IP allowlist. Use HTTPS for remote panels. Keep the API key on a trusted server. The Python client uses the requests package and signs each request to `POST /plugin?action=a&name=rustsite&s=manage`.

```python
import os
from tools.rustsite_api import RustSite

api = RustSite(os.environ["BT_PANEL_URL"], os.environ["BT_API_KEY"])
for item in api.call("overview")["sites"]:
    print(item["domain"], item["state"], item["port"])
```

Use the exact kind and domain returned by overview to identify the service. For a particular website, pass its site value from websites. Before changes, refresh the revision and the website configuration digest. Avoid logging responses containing private keys or environment values. After a timeout, read the current state before retrying a write.

| Area | Operations |
|---|---|
| [Quick install](API.md#快捷安装接口) | appCatalog, appInspect, appInstall, appUpdate, appHttps. Submit options as a multipart file. |
| Inventory | overview, discover, takeover, unlink |
| Deployment | browse, inspect, upload, uploadLimits, uploadStatus, uploadCancel, importPackage, create, publish, buildStatus, rollback |
| Runtime | start, stop, restart, probe, logs, settings, serviceSettings, serviceBoot, switchRelease |
| Website | expose, web, bind, unbind, routeEdit, proxyPath, siteMeta, siteBackup, siteRestore |
| Certificates | issue, https, sslSave, sslClose, sslDeploy, sslRenew |

For large files, call uploadLimits, then send sequential chunks with the original size, the confirmed offset and optionally chunkSha256. Query uploadStatus with ticket and size before retrying. Use uploadCancel to discard a ticket. For server files, browse with packages=true and pass a permitted absolute path to importPackage. Only pass the resulting ticket and size to inspection. Each package needs separate approval.

For a trusted baiyun-browser installation, an operator may explicitly set browserSandbox=true on appInstall to allow user, pid and net namespaces for this service. The default remains restricted.
