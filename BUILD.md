# 从源码构建 / Build from source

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

## 为源码导入配置独立构建机

使用成品包直接跳过本节。仅在需要从 Cargo 源码安装时，由服务器管理员在可信的独立 Linux x86_64 构建机和面板主机上各配置一次。普通用户只需在面板上传 ZIP。管理器没有公共编译服务。

**构建机**建议使用专用 Debian 或 Ubuntu，systemd、root 管理、支持 Linux 命名空间。安装 Python 3、GCC、musl、zstd、binutils、util-linux、tar、ca-certificates 和支持 `--perms` 的 bubblewrap。使用可信来源安装 rustup，确认可以访问依赖镜像 `rsproxy.cn`。示例在空白构建机上以 root 执行。已有目录和工具链先核对，不覆盖。

```sh
apt-get update
apt-get install python3 gcc musl-tools musl-dev zstd binutils bubblewrap util-linux tar ca-certificates
rustup toolchain install 1.98.1 --profile minimal
rustup target add x86_64-unknown-linux-musl --toolchain 1.98.1
install -d -m 700 /var/cache/rustsite-builder /opt/rustsite-builder
toolchain="$(dirname "$(dirname "$(rustup which --toolchain 1.98.1 rustc)")")"
test -x "$toolchain/bin/cargo" && ln -sT "$toolchain" /opt/rustsite-builder/rust
```

`/var/cache/rustsite-builder` 由 root 持有，权限 700。工具链指向 root 持有的完整目录。缓存盘和 `/tmp` 需可写，建议各留 24 GiB 以上可用空间且大于总容量的 10% 加 3 GiB，inode 剩余超过 10%，可用内存至少 2.5 GiB。构建脚本通过 systemd 限制资源，编译阶段禁用网络，在隔离目录以低权限运行。普通独立构建机使用任务临时目录。安装了专用构建流水线的节点沿用其缓存及归档规则，检查失败时停止。

**面板主机**需要 `/usr/bin/ssh`、`/usr/bin/zstd`、`/usr/bin/readelf` 和能解析 TOML 的面板 Python（3.11+ 或已装 tomli）。为面板服务账号配置 SSH 别名 `rust-builder`，目标是专用构建机的 root。使用专用密钥，核对主机指纹并保留严格校验。该连接具有管理权限，只授权可信主机。先打开一次管理器，再确认面板服务账号能无交互访问构建机。以下示例适用于 root 运行的面板，无现成配置时创建。

```sh
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes rust-builder 'id -u && /opt/rustsite-builder/rust/bin/rustc -V'
(umask 077; set -C; printf '%s\n' '{"sshAlias":"rust-builder"}' > /opt/bt-rust-sites/builder.json)
```

`builder.json` 须属于面板服务账号，权限 600。取消配置可将这个文件移出管理器目录。浏览器不能指定 SSH 目标。用 [Pulse 源码 ZIP](examples/pulse/README.md#下载应用包)试装，确认文件列表和发送授权后查看构建进度。无法识别工具链、磁盘不足或源码不符合规范时请查看具体提示，也可直接改用成品包。

- [配置检查](rustsite/manager.py)
- [SSH 与任务状态](rustsite/cargo_job.py)
- [构建环境与隔离](rustsite/remote_cargo.py)

测试涉及 systemd、Nginx 与安装路径，请仅在隔离测试机运行。Run integration and install tests only on a disposable test host.
