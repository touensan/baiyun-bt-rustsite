# 快捷安装应用市场

在宝塔 Rust 站点管理器 3.0.0 或兼容新版里点「应用市场」。从开源项目的发布页下载独立应用 ZIP，回到「导入安装」选文件。已有管理器不用重新安装。程序列表只提供项目入口，不锁定应用版本。

![应用市场与项目入口](docs/images/app-market.png)

## 可以安装的项目

- **[RustIDC](https://github.com/touensan/RustIDC)** 提供云服务官网、控制台与运营后台。需要域名、Nginx 和本机 MySQL。[下载名称包含 rustsite 的应用包](https://github.com/touensan/RustIDC/releases/latest) · [安装说明](https://github.com/touensan/RustIDC/blob/main/docs/baota.md)
- **[Pulse](examples/pulse/README.md)** 提供本机健康检查与运行时长接口。无需域名和数据库。可下载[独立成品和源码](examples/pulse/README.md#下载应用包)体验两种安装方式。

市场采用随插件发布的[本地目录](rustsite/catalog.json)。此页面可先行收录新项目。尚未收录的应用也可以通过「快捷安装」导入。管理器不会主动联系第三方下载或执行应用。

## 提交项目

在自己的公开仓库里按[规范 1](QUICKSTART.md)制作应用包，发布 SHA-256、系统要求、数据库兼容范围、升级与备份说明。请提供实际可下载的应用文件，避免附带宝塔管理器、密钥或业务数据。

向本仓库提交修改 [catalog.json](rustsite/catalog.json) 和此页的 Pull Request。为项目提供唯一 `id`、`name`、`category`、`description`、`requirements`、`project` 和 `packages`。两个地址分别指向 GitHub 源码和该项目的长期发布入口，推荐使用 `/releases/latest`。不要在目录里填写版本号、安装命令或用户输入的下载地址。

站长可自行核对项目源码、许可与文件摘要。收录只表明项目声明了适配方式。
