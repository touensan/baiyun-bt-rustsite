# 白云宝塔 Rust 站点管理插件

[插件官网](https://btrust.whiteyun.com/) · 简体中文 · [English](README.en.md) · [下载管理器](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip) · [在线应用市场](https://btrust.whiteyun.com/#market) · [应用投稿](APPS.md#提交项目) · [开发者适配指南](QUICKSTART.md) · [API](API.md)

在宝塔里管理 Rust 网站、接口和后台进程。可以直接添加自己的程序，或接管正在运行的服务。**管理器只装一次**，插件包不含任何市场应用。进入应用市场即可在线安装，也可导入独立应用包。

**会用宝塔面板安装 WordPress，就能照着这份图文教程装好 Rust 站点管理器。**

## 在线安装和自动检查更新

3.3.0 的应用市场新增 RustDNS，图标随签名目录自动更新并保存在本机，断网时继续显示。3.2.0 及以上用户可以在「检查更新」中确认升级。

3.2.0 起，打开项目列表时自动检查管理器及有应用 ID 和版本号的项目。启用 cron 且支持 /etc/cron.d 的服务器还会每 6 小时检查一次。打开应用市场后每分钟刷新。只下载公共目录，不上传本机项目清单。普通接管服务不会按名称猜测版本。

点击「检查更新」或「有更新」查看版本与说明。选择升级后按提示确认。更新管理器会保留旧目录，应用更新继续使用原有发布与健康检查。升级前请另行备份数据库、配置和上传文件。3.1.x 用户请先手动导入一次最新安装包。

在线功能需要面板 Python 支持 cryptography 的 Ed25519 校验。签名不通过或网络中断时会使用有效缓存或内置清单，仍能手动导入。管理器只接受目录中已签名的固定版本链接，下载时核对 SHA-256。欢迎向 [wsygxb@qq.com](mailto:wsygxb@qq.com) 投稿。

## 国内服务器怎么下载

安装包都放在 GitHub，海外服务器可以直接在线安装。国内服务器连 GitHub 经常很慢，甚至完全下载不了。3.4.0 起，管理器会查询服务器的 IP 归属地。服务器在中国大陆时，应用市场会优先推荐夸克网盘。

1. 点应用卡片上的「夸克下载」，把 ZIP 存到自己的电脑，不要解压。
2. 回到应用市场点「导入 ZIP」，选择刚下载的文件。管理器自己的 rustsite.zip 要到宝塔「软件商店 / 第三方应用」导入。

想继续在线安装，可以打开「下载线路」，点「测速并选最快」。管理器会逐条试下载，选用最快的那条。

- 内置几个公益 GitHub 代理，可用名单随签名目录更新。也可以添加其他公益代理，或填自己搭的地址，例如用 [gh-proxy](https://github.com/hunshcn/gh-proxy) 搭建。代理要支持「代理地址/https://github.com/…」这种格式，最多添加 10 个。
- 公益代理由第三方运营，可能随时失效，也能看到服务器 IP 和下载的文件名。管理器默认不使用代理，只有你选了才会走。
- 从哪条线路下载，都要核对签名目录里的 SHA-256。内容对不上就取消安装。
- 归属地查询会访问 net.whiteyun.com，只用来判断服务器是否在中国大陆，结果在本机缓存一天，不上传项目清单。查询失败时按原来的方式显示。

## 网站平滑更新

从 3.3.0 起，更新网站时，管理器可以先让新版在另一个本机端口启动。等新版连续通过健康检查，Nginx 再把新请求交给它。旧版留在后台处理手上的请求，默认最多等 60 秒再通知它退出。超过时限的上传、下载和长连接仍可能断开，大文件网站请把等待时间调长。

- **快捷安装的应用**照常点「更新应用」。管理器按[应用声明](QUICKSTART.md#支持平滑更新)判断两个版本能否一起运行。普通发布的网站，请先向开发者确认两个进程能共用数据、不会重复扣费或执行任务，再在发布或运行设置中勾选「平滑更新」。回退、保存运行设置和重启也会按条件平滑切换。
- **更新时要多留一份程序的内存。** 内存不足时会提示并暂停操作。可以释放内存后重试，也可以勾选「直接重启」，期间访问会短暂中断。
- 未确认兼容、旧程序不健康、未绑定域名、站点地址变量指向本机回环地址、TCP 服务、后台任务和扫描接管的服务仍按原方式重启。旧版收尾期间请等它退出再更新。

**降级到 3.2.x 前**，等所有网站收尾完成，逐个查看 `/opt/bt-rust-sites/brs-*/record.json` 的顶层 `slot`。没有这个字段或值为 `a` 就在第一个运行位置。若为 `b`，已开启平滑更新的网站平滑重启一次即可回到 `a`。其他项目在 3.3.0 中「解除托管」再「恢复托管」，会短暂中断。全部回到 `a`、没有「需恢复」或「收尾中」的项目后再降级。直接重启不会换位置，切勿手改记录。

## 导入大安装包

在「快捷安装」中，可以多选或拖入多个应用 ZIP。文件按队列分片上传，可暂停、继续、重试或移除。保留当前窗口即可续传，刷新后需重新选择。上传完成后逐个查看应用、版本和摘要，分别确认安装。更新已有项目时一次选择一个匹配的包。

已通过 SCP 或网盘将包放到服务器？在服务器文件选择器中浏览，或输入完整路径。可用根目录为 `/www/projects`、`/www/rust`、`/opt/rust-projects` 和 `/www/wwwroot`，建议放在非公开目录。单独的 Linux 可执行文件从「添加站点」导入。

3.1.0 按磁盘可用空间检查成品包，不再设固定上传或展开字节上限。空间预算包含上传副本、解压和原版本保留。分区需保留至少 20 GiB 且超过 10% 可用空间和 10% 可用 inode。ZIP 最多 5000 项，中央目录最多 16 MiB。源码仍限 64 MiB。反向代理需允许 2 MiB 分片及表单开销。

## 准备一台服务器

**已有服务器？** 装好宝塔面板后，直接[核对运行环境](#先看需要装什么)。

**如果还没买服务器，我们极力推荐[雨云](https://www.rainyun.com/awa_?s=rustbt)。** 购买云服务器（RCS）时选 Linux x86_64，支持预装宝塔时可以直接勾选。等服务器运行后，从控制台点「管理面板」就能进入宝塔。[雨云开机与面板图解](https://www.rainyun.com/docs/products/rcs/buy/start)

[![雨云新人优惠，邀请码 awa](docs/images/rainyun-offer.png)](https://www.rainyun.com/awa_?s=rustbt)

[前往雨云注册](https://www.rainyun.com/awa_?s=rustbt)（推广链接），邀请码 **`awa`**。注册未满 3 个月并绑定微信的用户可按[活动规则](https://www.rainyun.com/docs/platform/reward/agent)领取首月五折券，适用产品和实际折扣以结算页为准。

第一次搭小型网站，可以从 **2 核、4 GB 内存、60 GB SSD** 起步，选[普通独立公网 IPv4](https://www.rainyun.com/docs/products/rcs/manual/ip)。用成品包时按应用运行需求选配置就够了。[新服务器没有预装宝塔时怎么装](https://docs.bt.cn/getting-started/quick-installation-of-bt-panel)

## 先看需要装什么

- **管理 Rust 程序**需要宝塔 Linux 面板 **13.x** 主账号、Linux x86_64（AMD64）和 systemd。宝塔自带 Python。只跑内部服务时可以没有域名、Nginx 和数据库。
- **对外建站**另需 Nginx（验证版本 1.24.0）、已解析的空闲域名、网站端口 80 和 443。如果域名已被其他网站使用，请换一个空闲子域名。
- **运行成品包**无需安装 Rust、Cargo 或 Node.js。示例用 Rust 1.98.1 编译。有源码的开发者可用自己的电脑或服务器[编译好再上传](BUILD.md#自己编译再上传)。
- **需要数据库的应用**可在宝塔软件商店启动本机 MySQL（3306、InnoDB），推荐 **8.4**，也支持 8.0 和自 5.7.43 起的 5.7。具体还要符合应用自身要求。网站和数据库所在磁盘建议各留 21 GiB 以上可用空间，并保留超过 10% 的空间和 inode。
- **用 AI 自动安装**需要执行机有 Python 3.10+，面板提供可信 HTTPS 地址和可访问的端口。手动安装无需开启 API。

<details>
<summary>查看 MySQL 验证版本和限制</summary>

已用 RustIDC v0.1.0 在 **MySQL 5.7.43、8.0.46、8.4.13** 的独立空库验证建表、创建管理员和去掉初始密码配置后重启。其他小版本没有逐一验证。一键安装不支持 MySQL 5.6、5.7.42 及更早版本、9.x、MariaDB、PostgreSQL、SQLite 或远程数据库。如果现有 MySQL 版本不兼容，请另选服务器，避免影响其他网站。

</details>

选择[手动安装](#手动安装)或[让 Codex、Claude Code 全自动安装](#全自动安装)。已经装好管理器，可直接看[快捷安装应用](#快捷安装应用)。

## 手动安装

1. 下载 **[rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip)**，保持原样，别解压。[校验文件](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip.sha256)供核对。GitHub 的 Source code 不能直接导入。
2. 打开宝塔「软件商店 → 第三方应用 → 导入插件」，上传这个 ZIP。核对名称「Rust 站点管理」和版本后确认。已有兼容版本就跳过。使用 2.6.0 或 2.7.0 时，先备份配置、站点数据和数据库，保留旧包，再单独升级管理器。

如果中国大陆的服务器从 GitHub 下载缓慢或连接不稳定，可在电脑上从[夸克网盘下载 rustsite.zip](https://pan.quark.cn/s/d9a378e2fe28)，再手动上传到宝塔。

![在宝塔第三方应用导入管理器](docs/images/guide-import.png)

3. 在「软件商店 → 已安装」点「Rust 站点管理」旁的「设置」。**管理自己的项目**就选「添加站点」或「扫描接管」。已运行的服务在列表里管理，无需接入市场。

![默认进入 Rust 项目列表](docs/images/plugin-start.png)

第一次可以点「添加站点 → 暂不绑定」，填一个项目名，选择「内置示例」并创建。在「运行概况」检查服务。准备好域名后到「域名管理」绑定，再到「SSL 证书」检查覆盖情况。运行中的 Rust 项目可点「扫描接管」。

![日间模式下的网站、API 和后台服务列表](docs/images/rustsite-2.6-list-light.png)

## 快捷安装应用

### 1. 从开源项目下载

打开 **应用市场**，选择「在线安装」或「GitHub 下载」。各项目单独发版，第一次建议选 **Linux 成品 ZIP**。

- **[RustPan](https://github.com/touensan/RustPan)**　搭建自己的外链网盘，支持付费下载、会员空间和 AI 审核。下载 `rustpan-linux-x86_64.zip`。[网盘安装图解](https://github.com/touensan/RustPan/blob/main/docs/baota.md)
- **[RustDNS](https://github.com/touensan/RustDNS)**　搭建二级域名分发与 DNS 管理站，支持积分收费和 23 个 DNS 平台。下载 `rustdns-linux-x86_64.zip`。[安装图文](https://github.com/touensan/RustDNS#用宝塔安装)
- **[RustIDC](https://github.com/touensan/RustIDC)**　搭建云服务官网、用户控制台和运营后台。下载名称中带 `rustsite` 的应用包。
- **[白云浏览器](https://github.com/touensan/baiyun-rust-browser)**　[下载应用 ZIP](https://github.com/touensan/baiyun-rust-browser/releases/latest/download/baiyun-browser-linux-x86_64.zip)。核对来源后，在首次安装时勾选浏览器沙箱权限。已有 Chrome 或 Chromium 会直接复用，缺少内核时由应用从 Google 官方源下载。
- **[Pulse](examples/pulse/README.md)**　在本机试运行一个服务，不用准备域名或数据库。

3.0.1 的市场新增了 RustPan。已装 3.0.0 的站长也可以[直接下载网盘 ZIP](https://github.com/touensan/RustPan/releases/latest/download/rustpan-linux-x86_64.zip)，在项目列表点「快捷安装」。

![管理器应用市场中的 RustIDC、RustPan 和 Pulse](docs/images/app-market.png)

### 2. 回来导入

点项目旁的 **导入安装 → 选择 ZIP 文件**。已有文件也可以从首页点「快捷安装」。这里上传的是应用开发者提供的 ZIP。请把 `rustsite.zip` 留在宝塔软件商店使用。

![导入成品包或源码包，也可以选择服务器目录](docs/images/app-pick.png)

<details>
<summary>手里只有源码，怎样判断在哪台机器上编译？</summary>

- **自己编译**可以用桌面电脑、现有服务器或其他开发环境。小工具可从 2 核、4 GB 内存开始，依赖多的项目建议 4 核、8 GB 内存并预留 30 GiB 磁盘。编译出匹配服务器架构的 Linux 程序，做成应用 ZIP 后上传。[跟着 Pulse 示例操作](BUILD.md#自己编译再上传)
- **让管理器编译**时，图里的「隔离构建机」可以是宝塔所在的服务器，也可以是另一台机器。管理员先配置 SSH 和隔离环境，再导入源码包。要看现有服务运行后剩下多少内存、CPU 和磁盘。[查看性能要求和配置方法](BUILD.md#管理器自动编译的资源检查)

</details>

### 3. 只填应用需要的内容

**本机服务**不需要域名。下面的 Pulse 连数据库也不需要，保留项目名，确认来源后点「安装并启动」。支持两种访问方式的应用，可选「仅本机访问」或「网站」。

![无需域名的内部服务](docs/images/app-local.png)

**网站**填已解析的域名。需要 MySQL 时，默认自动创建独立数据库和账号。已有专用空库可以选「使用本机已有的空库」，填库名、账号和密码。不要使用其他网站的数据库或 root 账号。其余输入项由应用决定。从 3.1.1 起，默认点「安装并启动」即可通过 HTTP 访问。需要 HTTPS 时勾选「申请免费证书并强制跳转到 HTTPS」，也可稍后在「SSL 证书」中单独配置。HTTP 连接未加密，登录前建议先启用 HTTPS。

<details>
<summary>查看网站示例和证书重试方法</summary>

![按安装清单生成的建站表单](docs/images/form-desktop.png)

仅勾选 HTTPS 后，若提示证书未完成，先检查域名解析与 80、443 端口，再点「重试 HTTPS」。已关窗口时从列表点「继续 HTTPS」。保留原站和数据库，避免重复安装。[RustIDC 图文教程](https://github.com/touensan/RustIDC/blob/main/docs/baota.md)

</details>

### 更新已有应用

先备份项目和数据库。进入该项目的「运行概况 → 更新应用」，选同一应用的新版 ZIP。普通更新只接受更高版本。恢复旧程序需要明确选择回退，数据库需单独恢复。安装和更新应用都不会替换管理器。应用要求更新的管理器或不支持当前规范时会停止。

开发者只需让程序读取 `PORT`，在成品或源码旁放一份 `rustsite.json` 描述入口、应用 ID 和版本。可按需声明数据库、表单及健康检查。[最小示例](QUICKSTART.md#最小示例) · [制作两种应用包](QUICKSTART.md#已经有源码或构建产物) · [申请收录项目](APPS.md#提交项目)

## 全自动安装

**[宝塔 API Skill](https://github.com/touensan/baota-api-skill) 可以用 Codex 或 Claude Code 全自动安装本管理器，也可在获得授权后独立导入应用。** 如果你更习惯在面板里点按钮，直接看[手动安装](#手动安装)。

### 第一步　把这段话发给 Codex 或 Claude Code

在自己信任、能访问宝塔的电脑上操作。需要 Python 3.10 或更新版本。下面这一步只装本地工具并查出口 IP。

```text
请从 https://github.com/touensan/baota-api-skill
从 Releases 下载最新正式版，检查源码，按当前客户端安装一次。
Codex 用 python3 install.py codex
Claude Code 用 python3 install.py claude
已有同名 Skill 就保留它。进入本次下载的 baota-panel 目录读 SKILL.md，
运行 python3 bt_api.py public-ip，告诉我白名单该填的 IP。
只装本地 Skill，等我配置好宝塔再连。
```

### 第二步　开启接口，设置授权 IP

用主账号进入宝塔左侧 **设置 → 常用设置**，找到「API 接口」，打开开关，点 **API 接口配置**。有些版本显示为「面板 API」。如果本来就开着，直接进入配置，不要重置密钥。

![在设置里开启 API 接口并打开配置](docs/images/guide-api.png)

在「IP 白名单」末尾另起一行，填助手刚查到的 **执行机公网 IP**，点「保存」。在电脑上运行助手就填电脑的出口 IP，在远程开发机上运行就填开发机的出口 IP。图中的 `203.0.113.24` 仅为示例。保留原有授权，不填 `*` 或全网地址。

![配置面板 API，填写执行机 IP 并保存](docs/images/guide-ip.png)

把「接口密钥」复制到助手提供的**安全输入框**或你控制的私有文件。不要把它发进聊天、截图或 Issue。面板地址只保留 `https://域名:端口`，去掉登录入口路径。没有安全输入框时，按[本机隐藏输入说明](https://github.com/touensan/baota-api-skill#密钥怎么交给工具)操作。远程面板需有受信任的 HTTPS 证书。

### 第三步　替换示例后发送安装指令

只装管理器就发这一段。请将面板地址和端口换成自己的。宝塔 API Skill 从 2.1.0 起默认安装最新正式版。升级前请备份配置、站点数据和数据库，保留旧包。若新版遇到问题，可从[发布记录](https://github.com/touensan/baiyun-bt-rustsite/releases) 下载上一版 rustsite.zip，确认数据兼容后手动导入，必要时恢复升级前的备份。

```text
我授权在 https://panel.example.com:8888 通过宝塔 API
全自动安装最新正式版 Rust 站点管理器。用 baota-panel 的
deploy.py manager，先检查面板，再加 --apply 安装。
密钥用安全输入或私有文件，聊天里不要显示密钥。
如果已安装就告诉我版本，不覆盖旧插件。
验证管理器接口。到这里结束，不建站、不建库。
```

要装内部服务可参考[无域名应用提示词](https://github.com/touensan/baota-api-skill#安装无域名应用)。想搭 RustIDC 网站可以[直接复制整站安装提示词](https://github.com/touensan/baota-api-skill#全自动安装-rustidc)，不用先跑一遍管理器安装。

安装后移除本次临时加入的 IP。若只为这一次安装开启 API，且没有其他服务依赖它，可以关回去。请把接口密钥当作面板管理权限保管。[宝塔官方 API 说明](https://docs.bt.cn/user-guide/config/common/panel-api)

## 日常管理

- **程序已经在运行**　在「扫描接管」核对服务、端口和域名。接管只登记管理关系，不重启原进程。
- **多个域名共用一套程序**　每行填写一个域名，支持通配符和自定义端口。删去最后一个域名仍可保留 Rust 进程。
- **部署 HTTPS**　申请免费证书、导入 PEM 或从宝塔证书夹部署，检查证书有效期和覆盖范围。
- **发布与排查**　查看日志、检查健康状态、切换可用版本、管理路由和恢复配置。可用操作取决于服务来源。

![一个服务管理多个域名](docs/images/rustsite-2.6-domains.png)

<details>
<summary>夜间模式</summary>

![夜间模式的服务列表](docs/images/rustsite-2.6-list-dark.png)

</details>

宝塔导航图是操作示意。市场截图取自 3.0.1，其他快捷安装图取自 3.0.0，通用管理界面部分沿用 2.6，均使用示例数据。已验证面板 13.0.0 只读签名接口、隔离装卸、实际程序与 Nginx。隔离安装使用模拟的宝塔写入接口和临时证书，未在公网执行真实签发。

修改共享服务会影响关联域名。操作前请备份业务数据、证书与站点配置。只运行可信程序，勿将面板密钥、私钥或未脱敏日志提交到 Issue。

## 许可

[MIT](LICENSE) · 社区第三方插件，与宝塔官方无隶属关系。

问题反馈：[wsygxb@qq.com](mailto:wsygxb@qq.com)

<details>
<summary>微信</summary>

<img src="docs/contact/wechat-feedback.jpg" width="240" alt="微信二维码">

</details>
