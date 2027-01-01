# 快捷安装应用市场

打开宝塔「Rust 站点管理 → 应用市场」选择在线安装，或从 [官网](https://btrust.whiteyun.com/#market) 下载 ZIP 后导入。管理器和应用各自独立更新。

![应用市场与项目入口](docs/images/app-market.png)

## 可以安装的项目

- **[RustIDC](https://github.com/touensan/RustIDC)** 提供云服务官网、控制台与运营后台。需要域名、Nginx 和本机 MySQL。[下载名称包含 rustsite 的应用包](https://github.com/touensan/RustIDC/releases/latest) · [安装说明](https://github.com/touensan/RustIDC/blob/main/docs/baota.md)
- **[RustPan](https://github.com/touensan/RustPan)** 白云Rust外链网盘支持图片和音视频外链、付费下载、付费空间、AI 文件审核与离线语音识别。需要域名、Nginx 和本机 MySQL。默认自动建库，填写域名和管理员密码即可。[下载 Linux x86_64 成品 ZIP](https://github.com/touensan/RustPan/releases/latest/download/rustpan-linux-x86_64.zip) · [SHA-256](https://github.com/touensan/RustPan/releases/latest/download/SHA256SUMS) · [安装图解与动图](https://github.com/touensan/RustPan/blob/main/docs/baota.md)
- **[RustDNS](https://github.com/touensan/RustDNS)** 白云二级域名分发与 DNS 管理系统，支持积分收费、易支付和开放 API，可接入 23 个 DNS 平台。需要域名、Nginx、本机 MySQL，系统为 Debian 12、Ubuntu 22.04 或更新版本。[下载 Linux x86_64 成品 ZIP](https://github.com/touensan/RustDNS/releases/latest/download/rustdns-linux-x86_64.zip) · [SHA-256](https://github.com/touensan/RustDNS/releases/latest/download/SHA256SUMS) · [安装图文](https://github.com/touensan/RustDNS#用宝塔安装)
- **[白云浏览器](https://github.com/touensan/baiyun-rust-browser)**　[下载应用 ZIP](https://github.com/touensan/baiyun-rust-browser/releases/latest/download/baiyun-browser-linux-x86_64.zip)。核对来源后，在首次安装时勾选浏览器沙箱权限。已有 Chrome 或 Chromium 会直接复用，缺少内核时由应用从 Google 官方源下载。
- **[Pulse](examples/pulse/README.md)** 提供本机健康检查与运行时长接口。无需域名和数据库。可下载[独立成品和源码](examples/pulse/README.md#下载应用包)体验两种安装方式。

3.2.0 自动读取签名目录，断网可使用缓存或内置列表。3.3.0 起，应用图标也随目录更新并缓存在本机。安装和更新均需确认。国内服务器下载不了 GitHub 时，见[国内服务器怎么下载](README.md#国内服务器怎么下载)。

## 提交项目

投稿邮箱 [wsygxb@qq.com](mailto:wsygxb@qq.com)。

在自己的公开仓库里按[规范 1](QUICKSTART.md)制作应用包，发布 SHA-256、系统要求、数据库兼容范围、升级与备份说明。请提供实际可下载的应用文件，避免附带宝塔管理器、密钥或业务数据。

向本仓库提交修改 [catalog.json](rustsite/catalog.json) 和此页的 Pull Request。投稿时附一个不超过 64 KB 的 SVG 图标。为项目提供唯一 `id`、`name`、`category`、`description`、`requirements`、`project` 和 `packages`。两个地址分别指向 GitHub 源码和该项目的长期发布入口，推荐使用 `/releases/latest`。不要在目录里填写版本号、安装命令或用户输入的下载地址。

站长可自行核对项目源码、许可与文件摘要。收录只表明项目声明了适配方式。
