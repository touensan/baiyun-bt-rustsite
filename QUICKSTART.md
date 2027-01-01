# 让一个 Rust 程序支持快捷安装

**运行环境**为宝塔 Linux 面板 13.x、Rust 站点管理器 3.0.0 或支持规范 1 的新版、systemd。站长使用成品包无需安装 Rust。网站另需 Nginx、域名与 80/443，内部服务都可省去。

**建议给站长提供成品 ZIP。** 可以在开发电脑、现有服务器或其他合适的机器上编译。小工具可从 2 核、4 GB 内存开始，带前端或依赖较多的项目建议 4 核、8 GB 内存并留出 30 GiB 可用磁盘。详见[怎么估算资源](BUILD.md#怎样判断机器够不够用)和[把电脑上的编译结果打成 ZIP](BUILD.md#自己编译再上传)。

已有 Linux 程序会读 `PORT` 时，通常只需加一份 `rustsite.json`。管理器负责分配端口、生成受限的 systemd 服务、启停、开机启动和健康检查。无需插件代码、安装脚本或注册账号。未收录进[应用市场](APPS.md)也可以直接导入。

## 最小示例

在可执行程序旁边放下面的文件。应用 ID 要长期保持不变。

```json
{
  "entry": "hello",
  "version": "1.0.0",
  "app": {"schema": 1, "id": "hello"}
}
```

把 `hello` 和 `rustsite.json` **选中后一起压成 ZIP**，打开压缩包第一层就能看到这两个文件。不要把它们外面的文件夹一起压进去。管理器默认按 HTTP 检查 `/`。站长可以选「仅本机访问」或「网站」。程序只需像下面这样监听本机。

```rust
let port: u16 = std::env::var("PORT")?.parse()?;
let listener = std::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, port))?;
```

HTTP 服务要在启动后 10 秒内让健康检查路径返回 2xx 或 3xx。非 HTTP 程序可声明 `"check": "tcp"` 检查本机端口，或用 `"check": "worker"` 运行不监听端口的常驻任务。完整可运行示例见 [Pulse 源码](examples/pulse/src/main.rs)、[清单](examples/pulse/rustsite.json)和[两个可下载的示例包](examples/pulse/README.md#下载应用包)。

## 已经有源码或构建产物

两种包共用一份清单。**一份包只装一个应用，不能放入管理器。**

- **成品 ZIP** 的根目录包含清单、与服务器架构匹配的 64 位 Linux ELF 和所需资源。`entry` 是根目录里的文件名。建议发布 x86_64 musl 静态程序。aarch64 程序需要匹配架构的主机，当前自动构建目标只提供 x86_64。随包只读资源可以放在 `public/`、`templates/` 等目录，程序自行提供页面。
- **源码 ZIP** 的根目录包含清单、`Cargo.toml`、`Cargo.lock`、`src/` 等源码。`entry` 是 Cargo 二进制目标名，支持工作区，其名称必须唯一。使用默认特性，依赖支持 crates.io 和项目内相对路径。管理员需先[配置同机或远程编译](BUILD.md#配置同机或远程编译)。管理器列出文件，用户确认后通过 SSH 在配置的环境中隔离编译，再校验和启动成品。也可在「快捷安装 → 选择项目目录」选服务器上的同结构目录。
- 源码流程仅传递 Rust 源文件、Cargo 清单、根锁文件、安装清单、README 及允许的静态资源。前端构建应由开发者提前完成。需要任意额外文件、外部库或特殊构建步骤时，直接发布验证过的成品 ZIP。不要在源码里硬编码密码或 API 密钥。

在 Linux 开发环境中也可使用[打包工具](tools/app.py)。在本仓库根目录执行以下任意一条，换成自己的项目和程序路径。输出文件须不存在。

```sh
python3 tools/app.py examples/pulse pulse-source.zip --source
python3 tools/app.py examples/pulse pulse-linux-x86_64.zip --binary /path/to/target/release/pulse
```

工具不会执行应用或编译源码，逐项打印打包文件和 SHA-256。请检查清单、资源和许可，尤其是静态目录下的配置。3.1.0 起成品包按磁盘实际安全余量检查上传和展开大小，ZIP 最多 5000 项、中央目录最多 16 MiB，源码及资源合计不超过 64 MiB。使用标准 ZIP，去掉隐藏文件、符号链接、私钥、数据库、备份、依赖缓存和 target。应用权限独立于面板，禁止把部署操作做成需要 root 的脚本。

## 按需生成表单

例如一个网站需要可选用现有空库的 MySQL 和首次创建的管理员，开发者可这样声明。

```json
{
  "entry": "shop",
  "version": "1.2.0",
  "health": "/ready",
  "app": {
    "schema": 1,
    "id": "shop",
    "name": "示例商店",
    "minManager": "3.0.0",
    "access": "website",
    "originEnv": "SHOP_URL",
    "mysql": {
      "host": "MYSQL_HOST",
      "port": "MYSQL_PORT",
      "name": "MYSQL_DATABASE",
      "user": "MYSQL_USER",
      "password": "MYSQL_PASSWORD"
    },
    "fields": [
      {"env": "ADMIN_EMAIL", "label": "管理员邮箱", "type": "email", "firstBoot": true},
      {"env": "ADMIN_PASSWORD", "label": "登录密码", "type": "password", "firstBoot": true}
    ],
    "adminPath": "/admin"
  }
}
```

清单最大 8 KiB，UTF-8。`entry`、`version`、`app.schema` 和 `app.id` 必填。其余字段按需使用，未知或重复字段会被拒绝。

| 字段 | 说明 |
| --- | --- |
| `entry`、`health`、`args` | 程序名或目标名、检查路径、固定参数数组。参数可以用 `{port}`，不支持 Shell 指令。 |
| `app.id`、`app.name` | ID 以小写字母开头，最多 48 位，仅用小写字母、数字、横线或下划线。展示名默认取 ID。 |
| `app.check`、`app.access` | 默认 `http` 和 `both`。`website` 必须有域名，`internal` 只在本机运行。`tcp`、`worker` 只支持内部服务。 |
| `app.mysql` | 省略就不访问数据库。提供库名、账号、密码对应的变量名，主机和端口变量可选。 |
| `app.originEnv`、`app.adminPath` | HTTP 应用可指定站点根地址变量，以及以 `/` 开头的站内后台路径。内部地址为回环 HTTP，网站按安装选择使用 HTTP 或 HTTPS。以后变更协议时，请同步检查该变量。 |
| `app.fields` | 最多 16 个必填项。每项写 `env` 和 `label`，类型可选 `text`（默认）、`email`、`password`。密码至少 12 个字符且不超过 128 字节。 |
| `firstBoot` | 默认持续提供。为 `true` 时仅用于第一次启动，检查通过后移除并重启。应用负责初始化并保存密码哈希，重启不能要求再输入。 |

变量名使用大写英文字母开头及大写字母、数字、下划线，不允许重复。`PORT`、`HOST`、`ADDR`、`BIND_ADDR`、`ROCKET_PORT`、`ROCKET_ADDRESS`、`DATA_DIR` 等由管理器提供或保留。工作目录默认是程序所在目录。持久文件写入 `DATA_DIR`，程序目录只读。使用数据库时由应用自行执行可重复的迁移。不要把凭据、安装指令或下载地址写进清单。站长提供的变量值不得写入日志。

支持宝塔本机 MySQL 8.4、8.0 和自 5.7.43 起的 5.7，InnoDB、3306。可自动新建专用库和账号，或使用现成空库与非 root 专用账号。程序应明确标注自己支持的数据库范围。失败时保留新建数据库供检查。参照 [RustIDC 实际清单](https://github.com/touensan/RustIDC/blob/main/deploy/rustsite.json)。

## 版本与升级

- `app.schema` 取数字 `1`，表示安装规范。`app.minManager` 是最低管理器版本，默认 `3.0.0`。管理器低于要求或不能识别规范时停止，用户可另行升级。
- `version` 是应用自己的版本，使用三段非负整数，如 `1.10.0`。更新时比较数值，`1.10.0` 高于 `1.9.9`。应用版本可以是 `1.0.0`，管理器仍然是 `3.0.0` 或更新版本。
- 在项目的「运行概况 → 更新应用」导入更高版本。管理器核对项目修订号和应用 ID，保持数据库映射、地址变量、运行类型与原配置，新增的持久变量要先在运行设置里补齐。数据库和初始化值不会重复创建。若要恢复旧版，用明确的版本回退操作。回退只恢复程序和配置，数据库变更需自行备份恢复。
- 管理器只校验文件结构、架构、版本与导入前后的一致性。应用 ID 和名称不能证明发布者身份。请让站长从项目自己的发布页下载，并提供 SHA-256 让用户核对。

## 支持平滑更新

仅限 HTTP 应用。先完成下面九项自查，再在 `rustsite.json` 的 `app` 里加 `update`。例如 1.5.0 已确认能和 1.4.0 起的旧版一起运行：

```json
{
  "entry": "shop",
  "version": "1.5.0",
  "health": "/ready",
  "app": {
    "schema": 1,
    "id": "shop",
    "check": "http",
    "minManager": "3.3.0",
    "update": {"mode": "smooth", "from": "1.4.0", "drainSeconds": 60}
  }
}
```

- `mode` 可填 `restart`（默认）或 `smooth`。省略整个 `update` 时沿用原来的重启方式，除非另一个版本明确兼容它。声明 `smooth` 必须显式写 `minManager: "3.3.0"` 或更高，市场签名目录中的最低版本也要同步提高。
- `from` 是可选的三段应用版本号，含下限。上例允许从没有声明的 1.4.0、1.4.1 平滑升级到 1.5.0，也允许两者之间反向平滑回退。没有声明的 1.3.9 仍要重启。只有版本较高的一方能作此保证，旧版必须能在迁移后的库上继续运行和重新启动。省略 `from` 时，两个版本都声明了 `smooth` 才能平滑切换。双方都声明时无需比较 `from`。
- `drainSeconds` 是切换后等待旧连接结束的秒数上限，填 5 到 600 的整数，默认 60。旧端口至少保留 5 秒，之后连续 2 秒没有连接即可通知旧进程退出。超过上限仍会发 SIGTERM。不要添加其他子字段。

**旧管理器兼容性**　3.2.1 手动导入带 `update` 的包时，先检查未知字段，即使写了最低版本也会报「应用清单含未知字段，请查阅快捷安装规范。」请先在「检查更新」升级管理器。市场下载会先检查目录的最低版本。3.3.0 起校验清单也先检查最低版本，再检查未知字段。

### 发布前逐项自查

1. 用两个不同的 `PORT` 同时启动新旧程序，共用同一数据库和 `DATA_DIR`。确认没有独占文件锁、互相覆盖的文件或固定的第二个监听端口。
2. 数据库迁移先加后删。新版加列后让旧版继续读写，至少等一个版本并确认旧代码不再依赖旧列后再删改。
3. 保留迁移后的数据库，停掉旧版再启动一次，确认它能正常工作。遇到较新的迁移记录就拒绝启动会导致回退失败。
4. 用数据库锁或租约认领后台任务。双开时跑一轮邮件、扣费、到期处理，核对每项只执行一次。
5. 处理请求和后台任务时发送 SIGTERM，确认程序停止接新请求、停止领新任务，做完或安全交还手上的工作再退出。
6. 两个进程共用签名密钥。登录会话、验证码和上传进度放在共享存储中，切换后验证登录和续传。
7. 等数据库连接成功、迁移完成、依赖就绪后，健康路径才返回 2xx。未就绪时返回 503，避免重定向被当作检查通过。
8. 保留旧页面，切换后再提交表单。新版接口要能处理旧请求，旧脚本文件缺失时给出刷新提示。
9. 主动断开 WebSocket 和 SSE，验证客户端会自动重连并恢复订阅。

### Rust 里怎样收尾

例如使用 Tokio 和 axum 时，可以把 Unix 信号交给 `with_graceful_shutdown`，同时用 `watch` 通知后台循环。下面的 `run_jobs` 由应用实现，收到停止通知后不再领任务，等当前任务完成再返回。

```rust
use tokio::signal::unix::{signal, SignalKind};
let mut term = signal(SignalKind::terminate())?;
let (stop, stopping) = tokio::sync::watch::channel(false);
let jobs = tokio::spawn(run_jobs(stopping));
axum::serve(listener, app).with_graceful_shutdown(async move {
    term.recv().await;
    let _ = stop.send(true);
}).await?;
jobs.await?;
```

声明了 `smooth` 的进程收到 SIGTERM 后，systemd 最多再等 30 秒。给长任务设置超时，来不及做完的保存进度并交还租约。

首次安装和 `firstBoot` 初始化仍走原流程。平滑切换要求正在运行的健康网站已绑定域名、新旧版本都用 HTTP 检查且兼容，`originEnv` 的值不能是回环地址。独立端口、TCP、后台任务、扫描接管的服务和选择「直接重启」的操作仍按原方式重启。内存不足会暂停并提示，站长可以另选直接重启。

[接口调用](API.md#快捷安装接口) · [申请收录](APPS.md#提交项目) · [返回安装说明](README.md)
