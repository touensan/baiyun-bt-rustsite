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

## Smooth updates in 3.3.0

| Request field | Operations | Meaning |
|---|---|---|
| `direct` | `publish`, `appUpdate`, `settings`, `rollback`, `restart` | Boolean, default `false`. Set to `true` for one direct restart without changing the saved policy. If memory is insufficient, the operation fails. Get the operator's approval before retrying with downtime. |
| `smooth` | `create`, `publish`, `settings` for a manually deployed website | Boolean. Enable only if two processes can safely run together. Use `false` to disable. Defaults to off and carries over to subsequent releases when omitted. Initial startup has no handover. |
| `drainSeconds` | Same as `smooth` | Integer from 5 to 600 seconds. Initially 60, then inherited if omitted. |

Quick Install apps use [app.update](QUICKSTART.md#支持平滑更新). Omit `smooth` and `drainSeconds` on `appInstall` and `appUpdate`. Runtime settings cannot override the manifest either.

Each manager-deployed project in `overview.sites[]` includes the following fields.

| Field | Meaning |
|---|---|
| `slot` | Active position, `a` or `b`. Older records default to `a`. Read `port` again after a switch. |
| `smooth` | Boolean indicating whether the current release has a smooth update policy. A switch also requires compatible releases, a domain, HTTP checks and a healthy running service. |
| `rollbackSmooth` | Boolean indicating whether the current and previous releases can switch smoothly during a rollback. |
| `drainSeconds` | Configured wait in seconds, or 60 if no policy applies. |
| `update` | `"app"` for manifest control, `"manual"` for operator opt-in, or `""` for a manual deployment without opt-in. |
| `retiring` | `null` when idle. For example, `{"version":"1.4.0","seconds":7,"limit":60}` gives the old version, elapsed seconds and wait limit. |

A successful operation returns `smooth: true` when the replacement has taken over and the old process is finishing requests. An absent flag gives no such assurance. For Quick Install source builds, read the final result in `buildStatus.installed`.

While the old process is finishing, the project rejects `publish`, `appUpdate` (including build submission), `settings`, `rollback`, `restart` and `start`, even with `direct`. Any such project also blocks `managerUpgrade`, which lists the affected projects. Refresh `overview` and wait for `retiring` to clear. Logs, probes, recovery, domain and SSL operations remain available. Both `stop` and `detach` stop both processes.
