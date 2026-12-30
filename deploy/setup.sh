#!/usr/bin/env bash
# Запускается на сервере от root, файлы бота уже лежат в /opt/dota-sud
set -euo pipefail
apt-get update -qq
apt-get install -y -qq python3 python3-venv
id dotasud >/dev/null 2>&1 || useradd --system --home /opt/dota-sud --shell /usr/sbin/nologin dotasud
cd /opt/dota-sud
python3 -m venv .venv
.venv/bin/pip -q install -r requirements.txt
chown -R root:dotasud /opt/dota-sud
chmod 640 .env
cp deploy/dota-sud.service /etc/systemd/system/dota-sud.service
systemctl daemon-reload
systemctl enable --now dota-sud
systemctl --no-pager status dota-sud | head -5
