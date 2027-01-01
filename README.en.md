# Baiyun Rust Site Manager for BT Panel

[Official website](https://btrust.whiteyun.com/) · [App marketplace](https://btrust.whiteyun.com/#market) · [简体中文](README.md) · English · [Download rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip) · [API quick start](API.en.md)

Deploy Rust websites, APIs and background workers from BT Panel on Linux. Each service appears once, whether it has several domains or none. The plugin interface is in Chinese.

Version 3.3.0 adds RustDNS to the marketplace. App icons now arrive with the signed catalog and stay cached on the panel for offline use. In 3.2.0 or later, open **检查更新** to review and confirm the upgrade.

Quick Install since 3.1.1 starts websites over HTTP by default. Select the optional certificate and HTTPS redirect during setup or configure SSL later. Enable HTTPS before signing in.

## Downloads from mainland China

Packages are hosted on GitHub, which is often slow or unreachable from mainland China. Since 3.4.0 the manager asks net.whiteyun.com whether the server's public IP is in mainland China and, if so, recommends the Quark download followed by a manual ZIP import. The answer is cached locally for a day and no project list is sent.

Open **下载线路** (download line) to keep installing online through a GitHub proxy. It can test every line and pick the fastest. A few public proxies are built in, and you can add up to 10 of your own that accept `proxy/https://github.com/…`. No proxy is used until you choose one. Public proxies belong to third parties and can see the server IP and file names. Every package is still checked against the SHA-256 in the signed catalog.

## Smooth website updates

Since 3.3.0 the manager can start the new version on a second local port while the old one keeps serving visitors. After several successful health checks, Nginx sends new requests to the new version. The old process gets up to 60 seconds by default to finish existing requests before shutdown begins. Long uploads, downloads and persistent connections can still break at shutdown, so raise the limit for sites that handle large files.

For Quick Install apps, use **更新应用** as usual. The manager checks the versions against the [app manifest](QUICKSTART.md#支持平滑更新). For your own website, confirm that two processes can safely share data and avoid duplicate jobs or charges, then select **平滑更新** when publishing or editing runtime settings. The same rules apply to rollbacks, settings changes and restarts.

Allow enough memory for a second copy of the program. If memory is low, the manager pauses the operation. Free memory and retry, or select **直接重启** for a brief interruption. Incompatible versions, unhealthy services, sites without a domain or with a loopback origin, TCP services, workers and services taken over by scanning still use the usual restart procedure. Wait for the old process to exit before updating again.

**Before downgrading to 3.2.x**, wait for all old processes to exit. Check the top-level `slot` in each `/opt/bt-rust-sites/brs-*/record.json`. A missing field or `a` means the first position. For `b`, one smooth restart on 3.3.0 returns a site with smooth updates enabled to `a`. For any other project, choose 解除托管 (detach) and then 恢复托管 (restore), which causes a short interruption. Downgrade only when every project is on `a` and none needs recovery or is still finishing an update. A direct restart keeps the same slot. Never edit the record by hand.

## Import packages in 3.1.0

Select multiple application ZIPs in Quick Install or drag them into the queue. Pause and resume in the same window. Review and approve each installation separately. To use an existing server file, browse under an allowed project root or enter its full path. Import standalone ELF files from Add Site.

Prebuilt packages are checked against free space during upload and extraction. Allow space for the staged copy and rollback. Leave at least 20 GiB and more than 10% of disk space and inodes free. ZIPs can contain up to 5,000 entries with 16 MiB of central directory metadata. Source trees remain limited to 64 MiB.

3.1.0 adds [Baiyun Browser](https://github.com/touensan/baiyun-rust-browser) to the application catalog. Verify the package before granting browser sandbox permissions. If no compatible browser is installed, the application downloads Chrome Headless Shell from Google.

## Prepare a server

Already using BT Panel? [Check the requirements](#requirements-and-automatic-installation) on your existing server.

For a new server, we recommend [RainYun Cloud Server](https://www.rainyun.com/awa_?s=rustbt). Use invitation code **awa** at registration. This is a referral link and we may earn a commission. Check current offers and renewal prices at checkout.

For a small site, consider 2 vCPUs, 4 GB of RAM and 60 GB of SSD storage. Choose Linux x86_64, a [dedicated public IPv4 address](https://www.rainyun.com/docs/products/rcs/manual/ip) for public websites, and the BT Panel preinstall when available. [RainYun setup guide](https://www.rainyun.com/docs/products/rcs/buy/start) · [Install BT Panel on a fresh machine](https://docs.bt.cn/getting-started/quick-installation-of-bt-panel)

## Requirements and automatic installation

Use BT Linux Panel 13.x as the primary administrator, Linux x86_64 and systemd. Sites need Nginx (tested with 1.24.0). The manager needs no database. Prebuilt apps require no Rust installation. The optional sample uses Rust 1.98.1. Internal services work without a domain or Nginx. Version 3.0.1 is a standalone plugin of about 334 KB. Applications are distributed separately.

Applications that request MySQL use local InnoDB on port 3306. Use MySQL 8.4 for new sites. The wizard also accepts 8.0 and 5.7 from 5.7.43. Empty database startup and restart of the [RustIDC application](https://github.com/touensan/RustIDC) passed on 8.4.13, 8.0.46 and 5.7.43. MariaDB, remote databases and other engines are outside the wizard’s supported range.

Use [Baota API Skill](https://github.com/touensan/baota-api-skill) with Codex or Claude Code and Python 3.10+ for automatic installation. [Enable the API and allow only the caller’s egress IP](README.md#全自动安装). Keep the key out of chat. Skill 2.1.0 and later install the latest stable manager by default and reuse compatible installations. Back up settings, site data and databases before upgrading. If an update causes problems, check data compatibility before manually importing the previous rustsite.zip from [Releases](https://github.com/touensan/baiyun-bt-rustsite/releases). Restore the matching backup if needed. Installing an app cannot upgrade or downgrade an existing manager.

![Rust projects](docs/images/plugin-start.png)

## Install and try the sample

1. Download **rustsite.zip** from [Releases](https://github.com/touensan/baiyun-bt-rustsite/releases/latest). GitHub’s automatic source archives are for developers.
2. Sign in as the panel administrator. Go to **Software Store → Third-party Apps → Import Plugin** (软件商店 → 第三方应用 → 导入插件) and upload the ZIP.
3. Open **Rust 站点管理 → 设置**. Choose **添加站点** (Add site), then **暂不绑定** (No domain yet). Enter a name, select **内置示例** (Built-in sample) and start the service.
4. Check **运行概况** (Overview). When DNS is ready, add domains under **域名管理** and check coverage under **SSL 证书**.

Tested on BT Linux Panel 13.0.0 with x86_64 Linux, systemd and Nginx. Prebuilt executables run without a Rust installation. Build your application on your desktop or server and upload a compatible Linux ZIP. For larger projects, start with 4 cores, 8 GB of memory and 30 GiB free disk space. Automatic source builds use an isolated environment over SSH on the panel server itself or on another trusted Linux machine. Check [available resources and per-job limits](BUILD.md#管理器自动编译的资源检查) before enabling this option.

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

## License

[MIT](LICENSE). Independent community plugin, unaffiliated with BT Panel.

Feedback · [wsygxb@qq.com](mailto:wsygxb@qq.com)

<details>
<summary>WeChat</summary>

<img src="docs/contact/wechat-feedback.jpg" width="240" alt="WeChat QR code">

</details>
