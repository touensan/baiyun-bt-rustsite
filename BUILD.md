# 从源码构建 / Build from source

在隔离的 Linux x86_64 构建环境中准备 Python 3、Pillow、librsvg、Cairo、Rust 和 musl 目标。以下步骤生成透明图标，编译示例程序，并调用打包脚本。构建结果在 `output/rustsite.zip`。

Use an isolated Linux x86_64 build environment with Python 3, Pillow, librsvg, Cairo, Rust and the musl target. From the repository root, render the icon and build the sample. Verify the sample before using it as the packaging reference.

2.7.0 用 Rust 1.98.1、Python 3.10.12 和 Pillow 12.2.0 打包。先下载锁定的 RustIDC v0.1.0 发布包，核对 SHA-256。不要改名后替换为其他版本。网站 ZIP 内保留原作者的 LICENSE 与 NOTICE.md。

The bundle includes the pinned RustIDC release, with its own license and notices. Only use the matching archive.

```sh
curl -fL https://github.com/touensan/RustIDC/releases/download/v0.1.0/rustidc-linux-x86_64.zip -o rustsite/rustidc.zip
echo "febcc6e54090901f89fc5032bc7bc65546a8ab95718c688a3bc9bb3a0e2ea91f  rustsite/rustidc.zip" | sha256sum -c - || exit 1
python3 tools/render_icon.py
rustc --edition 2021 --target x86_64-unknown-linux-musl -O -C strip=symbols tools/welcome.rs -o rustsite/welcome
file rustsite/welcome
mkdir -p sample-verified
cp rustsite/welcome sample-verified/welcome
python3 tools/package.py
sha256sum output/rustsite.zip
```

构建插件本身与通过插件远程编译用户项目是两件事。远程编译需要额外部署构建环境，参考下列文件。未配置时请使用预编译程序或 ZIP 发布包。

Remote compilation of user projects is optional. The ZIP does not provision the build host. Prebuilt applications and release ZIPs work independently of this feature.

- [manager.py](rustsite/manager.py) — 构建配置检查 / builder configuration checks
- [cargo_job.py](rustsite/cargo_job.py) — SSH 任务与状态 / SSH job orchestration
- [remote_cargo.py](rustsite/remote_cargo.py) — 远端工具链、路径与隔离要求 / toolchain, filesystem and isolation requirements. The external codex-artifact, codex-build-budget and cache-env.sh utilities are not bundled.

测试涉及 systemd、Nginx 与安装路径，请仅在隔离测试机运行。Run integration and install tests only on a disposable test host.
