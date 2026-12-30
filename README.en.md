# Baiyun Rust Site Manager for BT Panel

[简体中文](README.md) · English · [Download rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip) · [API quick start](API.en.md)

Deploy Rust websites, APIs and background workers from BT Panel on Linux. Each service appears once, whether it has several domains or none. The plugin interface is in Chinese.

## Requirements and automatic installation

Use BT Linux Panel 13.x as the primary administrator, Linux x86_64 and systemd. Sites need Nginx (tested with 1.24.0). The manager needs no database. Prebuilt apps require no Rust installation. The optional sample uses Rust 1.98.1. Internal services work without a domain or Nginx. Version 3.0.1 is a standalone plugin of about 334 KB. Applications are distributed separately.

Applications that request MySQL use local InnoDB on port 3306. Use MySQL 8.4 for new sites. The wizard also accepts 8.0 and 5.7 from 5.7.43. Empty database startup and restart of the [RustIDC application](https://github.com/touensan/RustIDC) passed on 8.4.13, 8.0.46 and 5.7.43. MariaDB, remote databases and other engines are outside the wizard’s supported range.

Use [Baota API Skill](https://github.com/touensan/baota-api-skill) with Codex or Claude Code and Python 3.10+ for automatic installation. [Enable the API and allow only the caller’s egress IP](README.md#全自动安装). Keep the key out of chat. The Skill reuses compatible managers. Installing an app cannot upgrade or downgrade an existing manager.

![Rust projects](docs/images/plugin-start.png)

## Install and try the sample

1. Download **rustsite.zip** from [Releases](https://github.com/touensan/baiyun-bt-rustsite/releases/latest). GitHub’s automatic source archives are for developers.
2. Sign in as the panel administrator. Go to **Software Store → Third-party Apps → Import Plugin** (软件商店 → 第三方应用 → 导入插件) and upload the ZIP.
3. Open **Rust 站点管理 → 设置**. Choose **添加站点** (Add site), then **暂不绑定** (No domain yet). Enter a name, select **内置示例** (Built-in sample) and start the service.
4. Check **运行概况** (Overview). When DNS is ready, add domains under **域名管理** and check coverage under **SSL 证书**.

Tested on BT Linux Panel 13.0.0 with x86_64 Linux, systemd and Nginx. Prebuilt executables run without a Rust installation. **Cargo builds require a separately configured SSH build host and compatible tooling.** No hosted build service is included. See [Build notes](BUILD.md).

## Quick install

Open **应用市场** (App catalog), follow the open source project link, download its application ZIP and return to **导入安装** (Import). Alternatively, choose **快捷安装** (Quick install) for any compatible package. Choose the [Pulse binary](examples/pulse/README.md) to try a local service without a domain. Websites need DNS, Nginx and ports 80 and 443. Only apps that request MySQL show database options.

Version 3.0.1 adds [RustPan](https://github.com/touensan/RustPan), a self-hosted file sharing service with paid downloads, storage plans and AI moderation. Select **下载应用包**, download `rustpan-linux-x86_64.zip` and return to the RustPan card to choose **导入安装**. With automatic database creation, you only need your domain and an administrator password. Users on 3.0.0 can [download the ZIP](https://github.com/touensan/RustPan/releases/latest/download/rustpan-linux-x86_64.zip) and use **快捷安装** directly.

![Catalog showing RustIDC, RustPan and Pulse](docs/images/app-market.png)

To update an app, back up your data and select **运行概况 → 更新应用**. Updates require the same application ID and a higher application version. Downgrades require a separate rollback. Database migrations must be backed up independently. [Manifest format, Cargo source and binary packaging](QUICKSTART.md) · [Submit a project](APPS.md)

## Manage a service

| Task | Where to start |
|---|---|
| Adopt a running process | Select 扫描接管, verify the unit, ports and domains, then register it without restarting the process. |
| Manage aliases | Enter one domain per line. Wildcards and custom ports are supported. The Rust service can continue running after its last domain is removed. |
| Set up HTTPS | Request a certificate, paste a PEM pair or deploy from the panel certificate store. Check expiry dates and coverage. |
| Maintain a release | Inspect logs, run health checks, switch available versions, edit routes and restore configuration. Available actions depend on how the service was deployed. |

![Three domains attached to one service](docs/images/rustsite-2.6-domains.png)

<details>
<summary>Dark mode</summary>

![Service list in dark mode](docs/images/rustsite-2.6-list-dark.png)

</details>

Screenshots use sample data. Restarting a shared service affects all associated domains. Back up application data, certificates and site configuration before making changes. Run only trusted software. Keep credentials, private keys and raw logs out of public issues.

## Server offer · Referral

[Get 50% off when signing up for RainYun servers](https://www.rainyun.com/awa_?s=rustbt). Enter invitation code **awa** at registration for additional offers. RainYun’s current promotion terms apply.

## License

[MIT](LICENSE). Independent community plugin, unaffiliated with BT Panel.
