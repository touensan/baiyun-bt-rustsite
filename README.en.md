# Baiyun Rust Site Manager for BT Panel

[简体中文](README.md) · English · [Download rustsite.zip](https://github.com/touensan/baiyun-bt-rustsite/releases/latest/download/rustsite.zip) · [API quick start](API.en.md)

Deploy Rust websites, APIs and background workers from BT Panel on Linux. Each service appears once, whether it has several domains or none. The plugin interface is in Chinese.

![Websites, API servers and background workers in light mode](docs/images/rustsite-2.6-list-light.png)

## Install and try the sample

1. Download **rustsite.zip** from [Releases](https://github.com/touensan/baiyun-bt-rustsite/releases/latest). GitHub’s automatic source archives are for developers.
2. Sign in as the panel administrator. Go to **Software Store → Third-party Apps → Import Plugin** (软件商店 → 第三方应用 → 导入插件) and upload the ZIP.
3. Open **Rust 站点管理 → 设置**. Choose **添加站点** (Add site), then **暂不绑定** (No domain yet). Enter a name, select **内置示例** (Built-in sample) and start the service.
4. Check **运行概况** (Overview). When DNS is ready, add domains under **域名管理** and check coverage under **SSL 证书**.

Tested on BT Linux Panel 13.0.0 with x86_64 Linux, systemd and Nginx. Prebuilt executables run without a Rust installation. **Cargo builds require a separately configured SSH build host and compatible tooling.** No hosted build service is included. See [Build notes](BUILD.md).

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
