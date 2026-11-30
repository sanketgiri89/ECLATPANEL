#!/usr/bin/env bash
# Eclatrecon Panel - one-line web installer (Ubuntu 22.04/24.04, Debian 11/12)
#   curl -fsSL https://raw.githubusercontent.com/sanketgiri89/ECLATPANEL/main/get.sh | sudo bash
# Options (put before "bash"):  PANEL_PORT=8888  PHP_VERSION=8.3  BRANCH=main
set -euo pipefail
REPO="${REPO:-sanketgiri89/ECLATPANEL}"
BRANCH="${BRANCH:-main}"
SRC=/root/eclat-panel-src

green() { echo -e "\e[32m$*\e[0m"; }
red() { echo -e "\e[31m$*\e[0m"; }

[ "$(id -u)" -eq 0 ] || { red "Run as root:  curl -fsSL https://raw.githubusercontent.com/$REPO/$BRANCH/get.sh | sudo bash"; exit 1; }
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) red "Unsupported OS: $ID - use Ubuntu 22.04/24.04 or Debian 11/12"; exit 1;; esac

green "==> Downloading Eclatrecon Panel ($REPO, $BRANCH)"
command -v curl >/dev/null && command -v tar >/dev/null || { apt-get update -y && apt-get install -y curl tar ca-certificates; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 3 "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH" -o "$TMP/panel.tgz"
tar -xzf "$TMP/panel.tgz" -C "$TMP"
DIR=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)
[ -f "$DIR/install.sh" ] && [ -f "$DIR/panel/app.py" ] || { red "Download looks incomplete"; exit 1; }
rm -rf "$SRC"
mv "$DIR" "$SRC"
cd "$SRC"
exec bash install.sh
