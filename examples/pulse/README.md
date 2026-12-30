# Pulse · 无域名 Rust 服务示例

这是一个可运行的本机 HTTP 健康检查服务。读取管理器分配的 `PORT`，监听 `127.0.0.1`，返回健康状态和运行秒数。无需域名、Nginx、MySQL 或额外输入。

## 下载应用包

宝塔 Linux 13.x、systemd 和 Rust 站点管理器 3.0.0 或兼容新版。已装管理器直接导入应用。两个 ZIP 任选一个。

- [Linux x86_64 成品包](https://github.com/touensan/baiyun-bt-rustsite/releases/download/pulse-v1.0.0/pulse-linux-x86_64.zip) 适合普通站长，使用 Rust 1.98.1 编译，不用安装 Rust。
- [Cargo 源码包](https://github.com/touensan/baiyun-bt-rustsite/releases/download/pulse-v1.0.0/pulse-source.zip) 适合[已配置同机或远程编译](../../BUILD.md#配置同机或远程编译)的面板。也可以[在电脑上编译再上传成品](../../BUILD.md#自己编译再上传)。

[文件摘要](https://github.com/touensan/baiyun-bt-rustsite/releases/download/pulse-v1.0.0/SHA256SUMS) · [程序源码](src/main.rs) · [安装清单](rustsite.json)

在管理器选「快捷安装」，上传其中一个应用 ZIP。保留项目名 `pulse`，确认来源，点「安装并启动」。在「运行概况」点「检查运行状态」。本机访问 `http://127.0.0.1:分配的端口/health` 可看到 `ok` 和 `uptime_seconds`。

![只需确认项目名](../../docs/images/app-local.png)

[把自己的应用接入快捷安装](../../QUICKSTART.md)
