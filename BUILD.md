# 在哪里编译 Rust 应用

**手上有开发者提供的 Linux 成品 ZIP？** 直接回到[快捷安装](README.md#快捷安装应用)上传，服务器不需要 Rust。下面的内容供修改源码或发布应用的开发者参考。

有源码时，可以[自己编译再上传](#自己编译再上传)，也可以[让管理器编译](#让管理器编译)。电脑、现有服务器和其他可信机器都可以用来编译。选哪台看资源余量和目标环境，无需另外买服务器。

## 怎样判断机器够不够用

先看这台机器平时还要干什么。以下是选配和预留空间的**建议起点**，实际消耗取决于项目大小、依赖、缓存和并行数。

| 打算做什么 | 参考配置 | 怎么选 |
| --- | --- | --- |
| 只运行成品 | 小网站可从 2 核、4 GB 内存、60 GB SSD 起步 | 按应用和数据库要求选择，跳过编译检查 |
| 自己编译 Pulse 这类小工具 | 2 核、4 GB 内存，约 10 GiB 空闲磁盘 | 内存紧张时先用 `-j 1` |
| 编译依赖多、带前端的项目 | 4 核、8 GB 内存，至少预留 30 GiB | 先用 `-j 2`，看首次完整编译的内存和磁盘峰值 |
| 同一台服务器还在跑网站和数据库 | 建议 4 核、8 GB 内存起步 | 先看业务高峰用量。编译会抢占资源，余量少就换到电脑上编译 |

例如一台 2 核 4 GB 的服务器已经跑着 WordPress 和 MySQL，只剩 1.5 GiB 可用内存。即使应用很小，管理器也会暂停自动编译。可以用自己的电脑编译，回来只上传成品 ZIP。

## 自己编译再上传

以 [Pulse](examples/pulse/README.md) 为例，目标服务器为 Linux x86_64。在自己的电脑上准备 Linux x86_64 环境，Windows 可以使用 [WSL](https://learn.microsoft.com/zh-cn/windows/wsl/about)，也可使用匹配目标架构的 Linux 虚拟机。直接在已有 Linux 服务器上编译时，选业务空闲时段，在网站目录以外的开发目录操作。

1. 安装项目所需的 Rust 工具链、C 编译工具和 Python 3。示例用 Rust 1.98.1。检查 `rustc -vV` 的 `host` 和服务器的 `uname -m`，选对 [Rust 编译目标](https://doc.rust-lang.org/rustc/platform-support.html)。Windows 的 `.exe` 和 macOS 的原生程序不能直接上传到 Linux 运行。
2. 取得本仓库源码，在根目录执行下面的命令。Pulse 没有第三方依赖，使用标准 Cargo 输出目录。其他项目请按其说明准备依赖和前端资源。

```sh
rustup target add x86_64-unknown-linux-musl
cargo build --manifest-path examples/pulse/Cargo.toml --release --locked \
  --target x86_64-unknown-linux-musl --jobs 2
python3 tools/app.py examples/pulse pulse-linux-x86_64.zip \
  --binary examples/pulse/target/x86_64-unknown-linux-musl/release/pulse
```

3. 核对工具打印的文件和 SHA-256。打开 ZIP，第一层应有 `pulse` 和 `rustsite.json`。在宝塔「Rust 站点管理 → 快捷安装」上传 `pulse-linux-x86_64.zip`，保留项目名，点「安装并启动」。在运行概况查看健康检查结果。
4. 给自己的应用打包时，换成自己的项目目录和二进制路径，照着[最小清单](QUICKSTART.md#最小示例)写入口和版本。已有成品的项目可直接从上面的打包命令开始。

电脑只需能把 ZIP 上传到面板，面板无需连接电脑。自己运行 [Cargo](https://doc.rust-lang.org/cargo/commands/cargo-build.html) 时可自行调整并行数。下方管理器的任务限制只适用于自动编译。

## 让管理器编译

适用于符合[快捷安装规范](QUICKSTART.md#已经有源码或构建产物)的 Cargo 源码 ZIP 或服务器目录。面板里的「隔离构建机」是运行编译任务的 Linux 环境。管理器通过 SSH 调用它，在临时目录中用受限账号编译。**同一台服务器也能承担这个角色**，但同机也要配置 SSH 和隔离工具，单装 Rust 还不够。

### 管理器自动编译的资源检查

在准备编译的机器上看**当时可用的资源**。管理器 3.0 系列会在编译前执行以下检查。

| 项目 | 通过条件 |
| --- | --- |
| CPU | 最近 1 分钟的平均负载小于逻辑 CPU 数 × 0.85。2 核低于 1.70，4 核低于 3.40 |
| 内存 | `/proc/meminfo` 中 `MemAvailable` 大于 2,500,000 KiB，约 2.38 GiB。建议至少留 3 GiB 可用 |
| 磁盘 | 编译目录和 `/tmp` 所在的文件系统都可写。各自可用空间至少为 23 GiB 与「总容量的 10% 加 3 GiB」中的较大值 |
| 文件数量 | 支持 inode 统计的文件系统，剩余 inode 须超过 10% |

例如 60 GiB 的盘至少要空出 23 GiB，500 GiB 的盘至少要空出 53 GiB。两个目录在同一分区时只看这一个分区，不用把门槛加两次。编译产生的实际文件可能更多。面板所在主机还会单独检查上传和发布的空间。

以下只读命令适用于已建好默认编译目录的 Linux 环境。先看 CPU 数、平均负载的第一个值和可用内存，再看两处的剩余空间和 inode。尚未建目录时，把它换成准备使用的磁盘挂载点。

```sh
getconf _NPROCESSORS_ONLN
cat /proc/loadavg
grep '^MemAvailable:' /proc/meminfo
df -h /var/cache/rustsite-builder /tmp
df -i /var/cache/rustsite-builder /tmp
```

**还要考虑单次任务的上限。** 管理器一次执行一个源码任务。编译时使用 2 个 Cargo 并行任务，每次 Cargo 调用的 [systemd 配额](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html)为 200% CPU（相当于 2 核）、2 GiB 内存、最长 1,100 秒，面板端整个任务上限为 30 分钟。给服务器加内存不会自动调高这个配额。超过单次上限、需要特殊系统库或要构建前端的项目，建议自行编译后上传成品。

[核对资源检查与配额](rustsite/remote_cargo.py) · [核对面板任务限制](rustsite/manager.py)

### 配置同机或远程编译

此节由管理员配置一次。自动编译目标为 `x86_64-unknown-linux-musl`。如果不方便配置这些权限，直接使用前面的成品包流程。

**第一步，在运行编译任务的机器上准备工具。** 使用 Linux x86_64、systemd、可用的 Linux 命名空间，以及支持 `--perms` 的 bubblewrap。以下示例适用于 Debian 或 Ubuntu，需已通过可信来源安装 rustup，能访问依赖镜像 `rsproxy.cn`。示例由 root 执行。已有工具链和目录先核对，不覆盖。

```sh
apt-get update
apt-get install python3 gcc musl-tools musl-dev zstd binutils bubblewrap util-linux tar ca-certificates
rustup toolchain install 1.98.1 --profile minimal
rustup target add x86_64-unknown-linux-musl --toolchain 1.98.1
install -d -m 700 /var/cache/rustsite-builder /opt/rustsite-builder
toolchain="$(dirname "$(dirname "$(rustup which --toolchain 1.98.1 rustc)")")"
test -x "$toolchain/bin/cargo" && ln -sT "$toolchain" /opt/rustsite-builder/rust
```

`/var/cache/rustsite-builder` 由 root 持有，权限 700。工具链指向 root 持有的完整目录。已有专用构建流水线的环境沿用其目录和容量保护规则。依赖获取阶段需要联网，正式编译阶段禁用网络。

**第二步，在宝塔服务器上选择编译位置。** 面板主机需要 `/usr/bin/ssh`、`/usr/bin/zstd`、`/usr/bin/readelf` 和能解析 TOML 的面板 Python（3.11+ 或已装 tomli）。为面板服务账号配置 SSH 别名 `rust-builder`。

- **用宝塔服务器自己编译**时，别名指向 `127.0.0.1` 和本机 SSH 实际端口，确保 SSH 服务接受本机连接。无需为此向公网开放新端口。
- **用其他机器编译**时，别名指向面板可访问的可信 Linux 主机。只有这个流程需要由面板发起连接。

例如面板服务账号的 SSH 配置中，已有允许本机访问的专用密钥时，可以这样定义同机别名。按实际端口和密钥路径修改，保留已有配置。远程编译时将 `HostName` 换成目标机器的地址。

```sshconfig
Host rust-builder
    HostName 127.0.0.1
    Port 22
    User root
    IdentityFile ~/.ssh/rust-builder
    IdentitiesOnly yes
    StrictHostKeyChecking yes
```

自动编译使用 root 权限启动隔离任务。使用专用密钥和严格的主机指纹校验。不要为了编译放宽现有登录策略。先打开一次管理器，核对主机指纹并测试连接。下面的命令适用于 root 运行的面板。第一行应返回 `0` 和 Rust 版本。确认成功后再执行第二行创建配置，已有文件时停止。

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes rust-builder 'id -u && /opt/rustsite-builder/rust/bin/rustc -V'
(umask 077; set -C; printf '%s\n' '{"sshAlias":"rust-builder"}' > /opt/bt-rust-sites/builder.json)
```

`builder.json` 须属于面板服务账号，权限 600。浏览器不能指定 SSH 目标。停用时可将配置文件移出管理器目录。

**第三步，用小项目试一次。** 下载 [Pulse 源码 ZIP](examples/pulse/README.md#下载应用包)，选「快捷安装」，确认文件清单、编译位置和发送授权，在项目列表的「编译任务」中查看结果。若已装过 Pulse，测试时另取项目名。只编译并运行可信代码。

[SSH 与任务状态](rustsite/cargo_job.py) · [发布自己的应用](QUICKSTART.md) · [回到安装教程](README.md)

## 构建管理器插件本身 / Build the plugin

在隔离的 Linux x86_64 构建环境中准备 Python 3、Pillow、librsvg、Cairo、Rust 和 musl 目标。以下步骤生成透明图标，编译示例程序，并调用打包脚本。构建结果在 `output/rustsite.zip`。

Use an isolated Linux x86_64 build environment with Python 3, Pillow, librsvg, Cairo, Rust and the musl target. From the repository root, render the icon and build the sample. Verify the sample before using it as the packaging reference.

3.0.1 用 Python 3.10.12 打包，沿用 3.0.0 中用 Rust 1.98.1 和 Pillow 12.2.0 构建的示例程序和图标。`tools/package.py` 只打入插件清单和通用示例，禁止附带应用 ZIP。应用开发者请看[应用打包说明](QUICKSTART.md)。

```sh
python3 tools/render_icon.py
rustc --edition 2021 --target x86_64-unknown-linux-musl -O -C strip=symbols tools/welcome.rs -o rustsite/welcome
file rustsite/welcome
mkdir -p sample-verified
cp rustsite/welcome sample-verified/welcome
python3 tools/package.py
sha256sum output/rustsite.zip
```

测试涉及 systemd、Nginx 与安装路径，请仅在隔离测试机运行。Run integration and install tests only on a disposable test host.
