# 白云宝塔Rust站点管理插件

简体中文 · [English](README.en.md) · [下载 rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip) · [宝塔 API](API.md)

在宝塔 Linux 面板中部署和维护 Rust 网站、API 和后台服务。一个服务只占一行，可以绑定多个域名，也可以不绑定域名。

![日间模式下的网站、API 和后台服务列表](docs/images/rustsite-2.6-list-light.png)

## 第一次安装

1. 前往 [Releases](https://github.com/touensan/baiyun-bt-rustsite/releases/latest)，下载附件 **rustsite.zip**。GitHub 自动生成的 Source code 压缩包仅供阅读源码。
2. 使用宝塔主账号打开「软件商店 → 第三方应用 → 导入插件」，上传下载的 ZIP。
3. 打开「Rust 站点管理 → 设置」。第一次使用可以选择「添加站点 → 暂不绑定」，填写名称，选「内置示例」并创建。
4. 打开「运行概况」检查服务。准备好域名后，在「域名管理」绑定，再到「SSL 证书」检查覆盖情况。

已验证环境为宝塔 Linux 面板 13.0.0、x86_64、systemd 和 Nginx。运行预编译程序无需安装 Rust。**Cargo 源码编译需要单独配置兼容的 SSH 构建节点和构建工具**，安装包不提供公共构建服务。详见 [构建说明](BUILD.md)。

## 日常管理

| 场景 | 操作 |
|---|---|
| 程序已经在运行 | 在「扫描接管」核对服务、端口和域名。接管只登记管理关系，不重启原进程。 |
| 多个域名共用一套程序 | 每行填写一个域名，支持通配符和自定义端口。删去最后一个域名仍可保留 Rust 进程。 |
| 部署 HTTPS | 申请免费证书、导入 PEM 或从宝塔证书夹部署，检查证书有效期和覆盖范围。 |
| 发布与排查 | 查看日志、检查健康状态、切换可用版本、管理路由和恢复配置。可用操作取决于服务来源。 |

![一个服务管理多个域名](docs/images/rustsite-2.6-domains.png)

<details>
<summary>夜间模式</summary>

![夜间模式的服务列表](docs/images/rustsite-2.6-list-dark.png)

</details>

截图均使用示例数据。修改共享服务会影响关联域名。操作前请备份业务数据、证书与站点配置。只运行可信程序，勿将面板密钥、私钥或未脱敏日志提交到 Issue。

## 服务器推荐 · 推广

[雨云服务器注册五折优惠](https://www.rainyun.com/awa_?s=rustbt) · 注册时填写邀请码 **awa**，享更多优惠。具体以雨云活动页面为准。

## 许可

[MIT](LICENSE) · 社区第三方插件，与宝塔官方无隶属关系。
