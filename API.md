# Rust 站点管理 3.4 · 宝塔原生 API

同一个 POST 入口处理插件操作。启用 API 时仅授权实际执行机的公网 IP，密钥仅放在受信任的设备上。可直接使用[宝塔 API Skill](https://github.com/touensan/baota-api-skill) 自动导入管理器和独立应用。[配图和提示词](README.md#全自动安装)

## 3.4.0 下载线路

| 操作 | 参数 | 返回 |
| --- | --- | --- |
| `networkRead` | 无 | `line` 当前代理，空字符串为直连 GitHub。`custom` 自己添加的代理，`builtin` 内置代理，`mainland` 服务器是否在中国大陆，查不到为 `null`。 |
| `networkSave` | `line`、`custom`（数组，最多 10 个） | 保存后的同样内容。`line` 不在列表里时会自动加入 `custom`。 |
| `networkTest` | 同上，不保存 | `results[]`，每项有 `line`、`ok`，可用时还有 `seconds`。每条线路都会下载一次管理器安装包并核对 SHA-256，约需 10 至 30 秒。 |

`marketCheck` 增加 `mainland` 和 `line`。`marketDownload`、`managerUpgrade` 使用已保存的线路。代理地址以 `http://` 或 `https://` 开头，不能带账号和参数。

## 3.3.0 平滑更新

| 请求字段 | 适用操作 | 说明 |
| --- | --- | --- |
| `direct` | `publish`、`appUpdate`、`settings`、`rollback`、`restart` | 布尔值，默认 `false`。传 `true` 仅本次直接重启，保留平滑更新设置。内存不足时操作会被拒绝，请先征得站长同意再选择直接重启。 |
| `smooth` | 普通网站的 `create`、`publish`、`settings` | 布尔值。确认可双开后传 `true`，传 `false` 关闭。新建默认关闭，以后省略则继承。首次启动不切换。 |
| `drainSeconds` | 同 `smooth` | 旧连接等待上限，整数 5 至 600 秒，初始默认 60，省略沿用原设置。 |

应用包由 [app.update](QUICKSTART.md#支持平滑更新) 决定策略，`appInstall` 和 `appUpdate` 不接受 `smooth`、`drainSeconds`，运行设置也不能覆盖应用声明。

`overview.sites[]` 中，管理器发布的项目增加以下字段：

| 字段 | 含义 |
| --- | --- |
| `slot` | 当前运行位置 `a` 或 `b`，旧记录默认 `a`。切换后重新读取 `port`。 |
| `smooth` | 布尔值，当前版本是否启用了平滑策略。实际切换还取决于两个版本的兼容性、域名、HTTP 检查和运行状态。 |
| `rollbackSmooth` | 布尔值，恢复上一版时两个版本能否平滑切换。 |
| `drainSeconds` | 当前策略的等待秒数，无策略时返回 60。 |
| `update` | `"app"` 由应用清单决定，`"manual"` 为站长开启，`""` 为普通项目未开启。 |
| `retiring` | 无旧版收尾时为 `null`，否则如 `{"version":"1.4.0","seconds":7,"limit":60}`，分别为旧版本、已过秒数、等待上限。 |

成功响应中的 `smooth: true` 表示本次已切换，旧版正在后台收尾。未返回该标记时不要推断已平滑切换。应用包源码构建在 `buildStatus.installed` 查看最终结果。

收尾期间，同一项目拒绝 `publish`、`appUpdate`（含启动构建）、`settings`、`rollback`、`restart`、`start`，传 `direct` 也不能跳过。新版已经停止工作时例外，可以重启、更新或回退来修复，旧版会保留到新版恢复。任一项目仍在收尾时，`managerUpgrade` 会列出项目并拒绝升级。请刷新 `overview`，等 `retiring` 为空再重试。仍可查日志、探测、恢复管理和操作域名或 SSL。`stop`、`detach` 会停止两边的进程。

## 3.2.0 在线更新

同样使用已认证的 manage 入口。marketCheck 可传 refresh=true，返回 source、checked、manager、apps、updates。marketDownload 提交应用 id 和对应 sha256，成功后将 ticket、size 交给 appInspect 继续原有确认流程。managerUpgrade 仅在明确确认后传 id=rustsite、sha256、from（当前版本）和 confirm=true。应用安装接口不能更新管理器。后台计划任务只检查版本。

## 快捷安装接口

3.0.0 使用[应用规范 1](QUICKSTART.md)。原有 2.7 专用安装调用已移除。对 `/plugin?action=a&name=rustsite&s=manage` 发签名 POST。调用时将 JSON 作为 multipart 的 `options` 文件发送。禁止记录表单内容或上传凭据。

1. 读 `overview` 的 `managerVersion`、`appSchemas` 和 `sites[].app`。`appCatalog` 返回本地收录的开源项目和下载入口，无需联网。没有收录也可导入。
2. 用 `upload` 分片上传应用 ZIP，取 `ticket`、`size`。对 `appInspect` 传这两个值，或只传服务器目录 `sourceDir`。核对返回的 `app`、`version`、`cargo` 和 `fingerprint`。成品 ZIP 的指纹为原文件 SHA-256，源码则为文件集合的摘要。
3. `appInstall` 沿用上一步来源，传 `fingerprint`、`consent=true`、`kind` 和 `domain`。内部服务填 `kind=project`，`domain` 写项目名。网站用 `kind=website` 和已解析的域名。`inputs` 是清单声明的变量名和值。需要 MySQL 时另传 `database`，可用 `{"mode":"auto"}`，或 `mode=existing` 加 `name`、`user`、`password`。不要传额外运行参数。
4. 源码需确认 `builder`、核对 `files` 并授权 `allowBuild=true`。收到 `build` 后用 `buildStatus` 和任务 `id` 查询进度。检查 `done`、`success`，完成结果在 `installed`。现场超时先查现状。
5. 从 3.1.1 起，网站在 `appInstall` 显式传布尔值 `enableHttps=false` 即可使用 HTTP，跳过证书步骤。传 `true` 时先保护 HTTP 入口，兼容旧客户端，省略字段也保留此保护。仅选择 HTTPS 的新网站调用 `appHttps`，传 `domain`、最新 `revision`、等于域名的 `confirm` 和 `consent=true`。失败先检查 DNS 与端口，只重试此步。健康检查用 `probe`。
6. 更新用 `appUpdate`。传与新装相同的来源、指纹、项目、授权和最新 `revision`，去掉 `inputs`、`database`。仅接受同一 ID 的更高版本，保留原配置，不重复初始化。回退前另行核对数据库备份。

下面用[Python 客户端](tools/rustsite_api.py)导入已核对来源的 Pulse 成品包。仅在授权安装、项目名空闲时运行。请将 `PULSE_SHA256` 设置为发布者提供的摘要，面板密钥由私密环境提供。

```python
import os
from tools.rustsite_api import RustSite

api = RustSite(os.environ["BT_PANEL_URL"], os.environ["BT_API_KEY"])
ticket = api.upload("pulse-linux-x86_64.zip")
info = api.call("appInspect", **ticket)
if (info["cargo"] or info["app"]["id"] != "pulse"
        or info["fingerprint"] != os.environ["PULSE_SHA256"]):
    raise ValueError("请重新核对文件")
site = api.call("appInstall", **ticket, fingerprint=info["fingerprint"],
                consent=True, kind="project", domain="pulse")
print(site["version"], site["port"])
```

### 2.6 更新要点（通用应用商店标准与全域名可删）

- **全域名可删除（含首个及最后一个域名）**：`unbind` 允许删除任何已绑定域名。删除插件托管站点的最后一个域名时，会自动移除宝塔网站包装并重载 Nginx，但 **保留 Rust 系统服务持续运行（PID 不变）**，站点自动转为无域名服务，后续可随时通过 `expose` 重新绑定域名；删除已接管服务的唯一域名时，托管创建的站点同步移除代理与包装，外部既有站点仅解除关联，均不停止原服务。
- **`expose` 扩展至已接管 TCP 服务**：已接管的系统服务只要监听 TCP 端口，也可通过 `expose` 直接绑定新域名并创建反向代理。
- **`issue` 不再强制包含站点初始域名**：选择任意已绑定的非通配符域名即可申请 Let's Encrypt 证书。
- **通用规范化**：插件界面与报错文案完全面向公开分发与宝塔官方应用商店，不含特定服务器/私有域名硬编码或多余说明标签；支持平滑视图/标签切换动画与点击反馈（遵循 `prefers-reduced-motion`）。

### 2.5 操作（自动发现接管、完整 SSL 证书与多域名增强）

| 操作 | 参数和边界 |
|---|---|
| discover | 只读。扫描本机运行中的 Rust systemd 服务与独立监听进程，自动识别监听端口/Unix Socket 及关联的宝塔/Nginx 站点，返回 `items`（含 `service`、`unit`、`port`、`discoveredSites`、`managed`、`takeoverable`） |
| takeover | 写入。传 `unit`（如 `order-api.service`）、可选 `sites`（须在服务端自动发现结果中）和 `primarySite`（排在首位的主站）。无损写入 `/opt/bt-rust-sites/linked-services.json`，不重启原服务 |
| unlink | 原服务写入。传 `kind="project"`、`domain`、`revision`、`confirm=domain`。仅从接管清单移除，不停止原服务和网站 |
| sslGet | 网站只读。返回证书元数据（`issuer`、`issuerO`、`san`、`days`、`expiry`、`covered`、`uncovered`、`canModifyCert`、`canToggleHttps`、`canClose`、`canIssue`、`acmeOrder`）及当前站点自有 PEM/KEY |
| sslSave | 网站写入（须经 multipart `options` 文件提交，禁止表单明文传 `key`）。传 `key`、`csr`、`confirm=站点主域名`、`digest`。校验密钥与证书匹配及证书链，保存前自动备份，失败回滚 |
| sslClose | 网站写入。传 `confirm=站点主域名`、`digest`。仅允许单虚拟主机配置，关闭前备份 Nginx 配置并验证重载 |
| sslCerts | 网站只读。读取宝塔原生「证书夹」，按有效期和与当前站点的域名匹配度智能排序（不返回私钥） |
| sslDeploy | 网站写入。传 `sslHash`（或 `certName`）、`confirm=站点主域名`、`digest`，在服务端从宝塔证书夹取证并一键部署 |
| sslRenew | 网站写入。传 `confirm=站点主域名`、`digest`、可选 `index`，调用宝塔 `acme_v2.renew_cert` 续签并部署 |
| bind / unbind | 支持通配符域名（`*.example.com`）及自定义端口（`app.example.com:8080` 或传 `port` 字段）；拒绝保留端口 21/25/443/888/8888/8443；允许删除任意域名（含最后一个域名，不停止 Rust 进程） |
| issue | 新增支持传 `replace=true` 替换已有证书重新申请 Let's Encrypt（HTTP 文件验证仅限非通配符域名） |

### 2.4 站点操作

从 overview 取原始 kind、domain、revision。一个系统服务可以关联多个网站，websites 数组的第一项为首选入口。传 site 选择网站，不能把服务标识替换为域名。比如先查询 `{"op":"web","kind":"project","domain":"order-api","site":"app.example.org"}`。网站写入同时提交最新 web 返回的 digest 和当前 revision，每次变更后重新查询。绑定多个域名逐个调用 bind，删除附加域名用 unbind。issue、https 的 confirm 填所选站点主域名。

| 操作 | 参数和边界 |
|---|---|
| expose | 运行中的 HTTP 项目或已接管 TCP 服务绑定新域名并自动创建反向代理，site 和 confirm 填新域名 |
| siteMeta | note 和 edate，日期格式 YYYY-MM-DD，永久传空字符串 |
| siteBackup / siteRestore | 备份 Nginx 站点配置。恢复路由传 history 中的 backup 标识和 confirm 主域名 |
| routeEdit | source、target 均为站内路径，精确匹配。移除传 target=null |
| proxyPath | 仅原服务中有 editable 的路由，index 填 editable 数值，target 填上游路径或空串，不能更换主机和端口 |
| serviceSettings | 查询原服务的当前运行目录、候选 releases 和开机启动 |
| serviceBoot | 原服务写入，enable 为布尔值 |
| switchRelease | 原服务写入，directory 从 releases 的 path 选择，confirm 填服务标识。操作会重启共享的服务 |

原服务只通过管理员私有清单 `/opt/bt-rust-sites/linked-services.json` 登记。每个服务的 entry、port 之外可设置 sites 数组，每项包含 name 和宝塔站点 id，独立 Nginx 入口 id 为 null。switch 为 true 时才允许选择同一服务 releases 下已验证的非特权程序目录。不得传入外部自选单元名。

## 先读项目列表

使用 [Python 客户端](tools/rustsite_api.py)，需要 Python 3 和 requests。由密钥管理系统注入环境变量 `BT_PANEL_URL` 和 `BT_API_KEY`，前者为面板根地址，含协议、主机和端口。跨机器使用 HTTPS，示例客户端仅允许回环地址使用 HTTP。请勿向浏览器前端分发密钥。

```sh
echo '{"op":"overview"}' | python3 tools/rustsite_api.py
```

也可以用其他语言直接调用。每次发送 `POST /plugin?action=a&name=rustsite&s=manage`，不带面板登录 Cookie。宝塔先验证 API 开关、IP 白名单及签名。插件校验本次请求的认证结果和时间，允许前后 300 秒。不要在 URL 放签名、密钥或业务配置。

| POST 字段 | 内容 |
| --- | --- |
| request_time | 当前 Unix 秒时间戳，10 位十进制字符串 |
| request_token | 宝塔原生签名 `md5(request_time + md5(API密钥))`，两次均为小写十六进制 |
| options | UTF-8 JSON 对象，最多 128 KiB。可用普通表单字段或 multipart 文件，二选一。带环境变量或证书私钥请用文件，减少被表单日志记录的风险 |
| chunk | 仅上传程序时附加的 multipart 二进制文件 |

返回 JSON 中 `status=true` 才算成功，业务结果在 `data`。失败检查 `msg`，面板也可能拒绝请求并返回非 JSON。原生签名不覆盖请求正文，请保护传输链路。超时后先核实项目或任务状态，避免重复执行写操作。

## 从源码建立项目

本例由管理器执行编译。先[核对资源和配置 SSH](BUILD.md#管理器自动编译的资源检查)。编译环境可在同一台宝塔服务器上，也可在其他可信 Linux 机器上。若已在电脑上编译好，直接[上传成品应用包](#快捷安装接口)。

在项目根目录运行以下 Python 示例，将路径及目标换成自己的项目。确认清单后会把列出的文件传往配置的 SSH 目标，运行配置仅用于部署服务器。

```python
import os, time
from tools.rustsite_api import RustSite

api = RustSite(os.environ["BT_PANEL_URL"], os.environ["BT_API_KEY"])
path = "/www/wwwroot/order-api-src"
scan = api.call("inspect", sourceDir=path)
assert scan.get("cargo") and scan["builder"]
print(scan["files"], scan["targets"])
entry = scan["entry"] or input("输入清单中的 包名/程序名 ").strip()
if entry not in scan["entries"] or input("确认信任源码和依赖并允许传输、编译、运行？输入 YES ") != "YES":
    raise SystemExit()
result = api.call("create", kind="project", domain="order-api",
                  sourceDir=path, entry=entry, fingerprint=scan["fingerprint"],
                  cargo=True, trusted=True, allowBuild=True, check="http")
job = result["build"]
while not job["done"]:
    time.sleep(3)
    job = api.call("buildStatus", id=job["id"])
    print(job["stage"], job["message"])
if not job["success"]:
    raise RuntimeError(job["message"])
```

## 操作和参数

项目定位使用 `kind="project"` 和 `domain="项目名"`，网站使用 `kind="website"` 和 `domain="主域名"`。下面的“写入”都要同时传定位字段和从 `overview` 取得的当前 `revision`。操作后重新读取，旧版本号会被拒绝。创建时不需要版本号。布尔值、数字和数组使用 JSON 原生类型。

| op | 参数和用途 |
| --- | --- |
| overview | 无额外参数。返回 platform、sites 和最近的 build，sites 同时包含网站和独立项目 |
| browse | path 留空列出允许的目录根，传绝对路径列出下级文件夹。packages=true 时额外返回 files，含 path 和 size |
| inspect | 传 sourceDir，或上传返回的 ticket 和 size。返回 entries、entry、fronts 等，目录还返回 fingerprint |
| uploadLimits | 返回当前可写字节 available 与分片大小 chunkSize，解压另计 |
| uploadStatus | 传 ticket、size，返回服务端已收 offset。未完成的上传闲置一小时后可能被清理，仅对原文件续传 |
| uploadCancel | 传 ticket，移除该上传的暂存文件，不删除服务器原文件 |
| importPackage | 传允许目录下的绝对文件路径 path，返回 ticket、size、offset、sha256。只向安装和识别操作传 ticket、size |
| upload | 传总字节数 size 和偏移 offset，首片从 0 开始，后续带上一次返回的 ticket 和 offset。每片 2 MiB，末片取余量，可选 chunkSha256 为本片小写 SHA-256。按实际剩余容量检查。可直接使用 api.upload(path) |
| create | 传定位字段、程序来源和运行参数。网站自动建站，域名必须未占用 |
| publish | 写入。更换程序或重新编译，传新来源和需要的运行参数 |
| buildStatus | 用 create 或 publish 返回的 build.id 作为 id。后台任务完成后检查 done 和 success。一次一个任务，仅保留最近一次状态 |
| settings | 写入。修改运行参数，成功后重启。提交 env 时保留未指定的变量，用 null 删除指定变量 |
| start / stop / restart | 写入。启动、停止或重启当前版本 |
| probe / logs | 仅传定位字段。运行检查或最近 100 行运行日志，分享前检查敏感内容 |
| rollback | 写入。切回上一版程序及其配置，持久数据不回退 |
| detach | 写入。confirm 填项目名或主域名，停止并解除托管，保留数据和宝塔网站 |
| restore | 写入。重新托管已解除的项目 |
| recover | 写入。仅用于 pending 为真的中断事务，恢复已保存的状态 |
| web | 仅传网站定位字段。查询域名列表、证书覆盖、有效期及 HTTPS 状态 |
| bind / unbind | 网站写入。alias 填域名（支持通配符与自定义端口），解绑时另传 confirm 等于 alias，支持删除包括最后一个域名在内的任意域名 |
| issue | 网站写入。申请或替换部署证书，domains 是已解析并绑定的非通配符域名数组。获得明确授权后传 consent=true 和 confirm 等于站点名 |
| https | 网站写入。enable 为布尔值，confirm 等于主域名。开启前证书须有效并覆盖全部域名 |

### 程序来源与参数

- 内置示例传 `sample=true`。服务器目录传 `sourceDir`、`fingerprint`、`entry` 和 `trusted=true`。源码再传 `cargo=true`、`allowBuild=true`，可选 `features` 字符串数组和 `noDefault` 布尔值。
- 上传成品先调用 `receipt = api.upload("release.zip")`，再调用 `scan = api.call("inspect", **receipt)`，确认后把 receipt 中的 ticket、size 和选定的 entry 及 trusted=true 传给创建或发布。上传凭据在发布过程中会被消费。
- 运行参数包括 `check`（http、tcp 或 worker，网站只用 http）、`port`（0 自动）、`health`、`cwd`、`args` 数组、`env` 对象、`boot`、`restart`（no、always、on-failure）、`memory`（MiB）和 `cpu`（100 为一核）。发布可传版本名 `version`。
- 网站前后端分离在创建或发布时传 `frontend` 相对目录、`prefix` 接口前缀、`strip` 是否去掉前缀、`spa` 是否开启单页路由回退。更新时重新传入这些字段。运行及恢复细节见[操作指南](README.md)。

### 更新已有项目

```python
site = next(x for x in api.call("overview")["sites"]
            if x["kind"] == "project" and x["domain"] == "order-api")
ref = {k: site[k] for k in ("kind", "domain", "revision")}
print(api.call("restart", **ref))
```

插件的下线操作是解除托管。永久删除宝塔网站或业务数据不属于插件现有操作。

### 浏览器沙箱

3.1.0 仅在白云浏览器首次 appInstall 时接受布尔值 browserSandbox。核实包来源并经管理员同意后，传 true 允许该服务创建 user、pid、net 命名空间。默认禁止。安装包不能自行声明授权。更新同一应用继承原设置。
