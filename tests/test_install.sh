#!/bin/bash
# Keep the real panel and its plugin directory read-only and hidden behind a private bind mount.
set -euo pipefail
probe=$(mktemp -d "$PWD/check.XXXXXXXX")
trap 'rm -rf -- "$probe"' EXIT
unzip -qq output/rustsite.zip -d "$probe"
chmod -R 600 "$probe/rustsite"
bwrap --ro-bind / / --unshare-net --die-with-parent --bind "$probe" /www/server/panel/plugin \
  --chdir /www/server/panel/plugin /bin/bash -ec '
  bash rustsite/install.sh install
  test -x rustsite && test -s rustsite/manager.py && test -s rustsite/welcome
  test "$(stat -c %a rustsite)" = 700
  test -s rustsite/quick.py && test -s rustsite/catalog.json
  test -z "$(find rustsite -name "*.zip" -print -quit)"
  bash rustsite/install.sh uninstall
  test ! -e rustsite
'
echo "PASS installation and uninstall inside the private mount"
