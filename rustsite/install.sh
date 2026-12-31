#!/bin/bash
set -eu
plugin=/www/server/panel/plugin/rustsite
case "${1:-}" in
  install)
    cd "$plugin"
    test -s rustsite_main.py && test -s manager.py && test -s welcome && test -s quick.py && test -s catalog.json
    chmod 700 "$plugin"
    chmod 600 market.py info.json index.html rustsite_main.py manager.py cargo_job.py remote_cargo.py welcome quick.py catalog.json icon.svg icon.png
    chmod 700 install.sh
    if [ -d /etc/cron.d ]; then
      tmp=$(mktemp /etc/cron.d/.rustsite-market.XXXXXX)
      echo '17 */6 * * * root cd /www/server/panel/plugin/rustsite && /www/server/panel/pyenv/bin/python -B -E -s market.py >/dev/null 2>&1' > "$tmp"
      chmod 644 "$tmp"
      mv -f "$tmp" /etc/cron.d/rustsite-market
    fi
    echo "Rust 站点管理已安装。打开设置即可添加网站。"
    ;;
  uninstall)
    rm -f /etc/cron.d/rustsite-market
    # 运行中的服务和回滚文件独立存放。卸载界面不停止用户站点。
    if [ -f "$plugin/rustsite_main.py" ] && [ ! -L "$plugin" ]; then
      rm -rf -- "$plugin"
    fi
    echo "已卸载管理界面，网站、程序版本和数据均保留。重新导入插件可继续管理。"
    ;;
  *) exit 2 ;;
esac
