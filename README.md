# 白云宝塔 Rust 站点管理插件

简体中文 · [English](README.en.md) · [下载 rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/download/v2.7.0/rustsite.zip) · [API 参考](API.md)

在宝塔面板里管理 Rust 网站、接口和后台服务。**2.7.0 已内置 [RustIDC](https://github.com/touensan/RustIDC)**，要搭云服务网站时直接点「安装 RustIDC」，普通 Rust 项目照常点「添加站点」。

## 先看需要装什么

- **管理器**使用宝塔 Linux 面板 13.x 主账号、x86_64（AMD64）、systemd。网站需要 Nginx（验证版本 1.24.0），独立后台进程无需绑定域名。面板自带 Python，单装管理器无需 MySQL。
- **预编译程序**无需安装 Rust、Cargo 或 Node.js。打包本插件使用 Rust 1.98.1 和 musl。只有从源码构建自己的项目时才需要匹配项目的 Rust 工具链和独立 SSH 构建机。[构建说明](BUILD.md)
- **用内置 RustIDC 建站**请在软件商店启动本机 MySQL（3306、InnoDB），推荐 **8.4**，也支持 8.0 和 5.7.43 起的 5.7。数据库和账号由插件创建。准备一个已解析、没有建过站的域名，放行网站 80/443。不要开放公网数据库端口。网站和数据库所在磁盘建议各留 21 GiB 以上可用空间并保留超过 10% 的空间和 inode。
- **用 AI 自动安装**需要执行机有 Python 3.10+，面板提供可信 HTTPS 地址和可访问的端口。手动安装无需开启 API。

已用 RustIDC v0.1.0 在 **MySQL 5.7.43、8.0.46、8.4.13** 的独立空库验证建表、创建管理员和去掉初始密码配置后重启。其他小版本没有逐一验证。一键安装不支持 MySQL 5.6、5.7.42 及更早版本、9.x、MariaDB、PostgreSQL、SQLite 或远程数据库。已有博客无需改库或换版本，环境不兼容时另选服务器。

![软件商店运行环境示意](docs/images/guide-environment.png)

## 全自动安装

**[宝塔 API Skill](https://github.com/touensan/baota-api-skill) 可以用 Codex 或 Claude Code 全自动安装本管理器，也可以连同 RustIDC 一起装。** 如果你更习惯在面板里点按钮，直接看[手动安装](#手动安装)。

### 第一步　把这段话发给 Codex 或 Claude Code

在自己信任、能访问宝塔的电脑上操作。需要 Python 3.10 或更新版本。下面这一步只装本地工具并查出口 IP。

```text
请从 https://github.com/touensan/baota-api-skill
下载 v1.0.0，检查源码，按当前客户端安装一次。
Codex 用 python3 install.py codex
Claude Code 用 python3 install.py claude
不要覆盖已有 Skill。进入 baota-panel 目录读 SKILL.md，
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

只装管理器就发这一段。请将面板地址和端口换成自己的。

```text
我授权在 https://panel.example.com:8888 通过宝塔 API
全自动安装 Rust 站点管理器 2.7.0。用 baota-panel 的
deploy.py manager，先检查面板，再加 --apply 安装。
密钥用安全输入或私有文件，聊天里不要显示密钥。
如果已安装就告诉我版本，不覆盖旧插件。
验证管理器接口。到这里结束，不建站、不建库。
```

想搭 RustIDC 网站可以[直接复制整站安装提示词](https://github.com/touensan/baota-api-skill#全自动安装-rustidc)，不用先跑一遍管理器安装。

安装后移除本次临时加入的 IP。若只为这一次安装开启 API，且没有其他服务依赖它，可以关回去。请把接口密钥当作面板管理权限保管。[宝塔官方 API 说明](https://docs.bt.cn/user-guide/config/common/panel-api)

## 手动安装

1. 下载 **[rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/download/v2.7.0/rustsite.zip)**，保持原样，别解压。GitHub 提供的 Source code 是源码，不能导入面板。
2. 打开宝塔「软件商店 → 第三方应用 → 导入插件」，上传这个 ZIP，核对名称「Rust 站点管理」和版本 2.7.0 后确认。已经安装 2.6.0 时，请先备份配置、数据库并保留旧包，再导入新版本。

![从第三方应用导入 ZIP](docs/images/guide-import.png)

3. 在「软件商店 → 已安装」点「Rust 站点管理」旁的「设置」。

![站点管理器顶部的添加站点、安装 RustIDC 和扫描接管入口](docs/images/plugin-start.png)

### 安装 RustIDC 网站

点 **安装 RustIDC**。环境检查通过后，填写新域名、管理员邮箱和登录密码，勾选授权，点「安装并开启 HTTPS」。插件会校验内置网站包，创建专用数据库、配置启动、清除初始管理员变量，再申请免费证书。不会创建默认密码。

![内置 RustIDC 一键安装表单](docs/images/form-desktop.png)

成功后点「打开运营后台」。如提示证书未完成，先检查域名解析与 80、443 端口，再点「重试 HTTPS」。已关窗口时从列表点「继续 HTTPS」。保留原站和数据库，避免重复安装。[完整安装和换标教程](https://github.com/touensan/RustIDC/blob/main/docs/baota.md)

### 管理其他 Rust 程序

第一次可以点「添加站点 → 暂不绑定」，填一个项目名，选择「内置示例」并创建。在「运行概况」检查服务。准备好域名后到「域名管理」绑定，再到「SSL 证书」检查覆盖情况。运行中的 Rust 项目可点「扫描接管」。

![日间模式下的网站、API 和后台服务列表](docs/images/rustsite-2.6-list-light.png)

宝塔导航图是操作示意，安装表单使用管理器 2.7.0 和示例数据。通用管理界面以 2.6 为例。已验证面板 13.0.0 只读签名接口、隔离装卸、实际程序与 Nginx。隔离安装使用模拟的宝塔写入接口和临时证书，未在公网执行真实签发。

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

截图均使用示例数据。修改共享服务会影响关联域名。操作前请备份业务数据、证书与站点配置。只运行可信程序，勿将面板密钥、私钥或未脱敏日志提交到 Issue。

## 服务器推荐 · 推广

[![雨云新人优惠，邀请码 awa](docs/images/rainyun-offer.png)](https://www.rainyun.com/awa_?s=rustbt)

[前往雨云注册](https://www.rainyun.com/awa_?s=rustbt)，邀请码 **`awa`**。折扣和适用产品以活动及结算页面为准。

## 许可

[MIT](LICENSE) · [内置网站的许可与第三方资源](https://github.com/touensan/RustIDC/blob/v0.1.0/NOTICE.md) · 社区第三方插件，与宝塔官方无隶属关系。
