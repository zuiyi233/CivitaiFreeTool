#!/usr/bin/env bash
# 安装 CFT 社区 Gallery 远端采集节点 agent（仅标准库，无 pip 依赖）。
# 用法：sudo bash deploy/gallery-remote/install.sh [--no-start]
set -euo pipefail

PREFIX="/opt/cft-gallery"
DATA_DIR="/var/lib/cft-gallery"
SERVICE_USER="cft"
SERVICE_GROUP="cft"
UNIT_PATH="/etc/systemd/system/cft-gallery.service"
NO_START=0
if [ "${1:-}" = "--no-start" ]; then
  NO_START=1
elif [ -n "${1:-}" ]; then
  echo "用法: $0 [--no-start]" >&2
  exit 2
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 root 运行本脚本" >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3（需要 Python 3.10+）" >&2
  exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 版本过低，需要 3.10+" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MODULES=(
  gallery_agent.py
  gallery_agent_store.py
  gallery_pipeline.py
  gallery_archive.py
  gallery_download.py
  civitai_api.py
  http_retry.py
  image_gallery.py
  comfy_metadata.py
  example_media.py
)
for f in "${MODULES[@]}" cft-gallery-agent; do
  if [ ! -f "$REPO_ROOT/$f" ]; then
    echo "缺少程序文件：$REPO_ROOT/$f" >&2
    exit 1
  fi
done

if ! getent group "$SERVICE_GROUP" >/dev/null 2>&1; then
  groupadd --system "$SERVICE_GROUP"
fi
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --gid "$SERVICE_GROUP" --home-dir "$DATA_DIR" \
    --shell /bin/bash "$SERVICE_USER"
fi

install -d -m 0755 "$PREFIX"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$DATA_DIR"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$DATA_DIR/artifacts"

for f in "${MODULES[@]}"; do
  install -m 0644 -o root -g root "$REPO_ROOT/$f" "$PREFIX/$f"
done
install -m 0755 -o root -g root "$REPO_ROOT/cft-gallery-agent" "$PREFIX/cft-gallery-agent"

if [ ! -f "$PREFIX/config.json" ]; then
  install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_GROUP" \
    "$SCRIPT_DIR/config.example.json" "$PREFIX/config.json"
  echo "已生成 $PREFIX/config.json（权限 600），请先填写 api_key 与 server_id"
else
  chown "$SERVICE_USER:$SERVICE_GROUP" "$PREFIX/config.json"
  chmod 0600 "$PREFIX/config.json"
  echo "保留已有 $PREFIX/config.json，并强制权限为 600"
fi

install -d -m 0755 /usr/local/bin
ln -sfn "$PREFIX/cft-gallery-agent" /usr/local/bin/cft-gallery-agent
ln -sfn "$PREFIX/cft-gallery-agent" /usr/local/bin/cft-gallery
install -m 0644 -o root -g root "$SCRIPT_DIR/cft-gallery.service" "$UNIT_PATH"
systemctl daemon-reload
systemctl enable cft-gallery.service >/dev/null

HAS_KEY="$(python3 - "$PREFIX/config.json" <<'PY'
import json
import sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        data = json.load(fh)
    print("1" if str(data.get("api_key") or "").strip() else "0")
except Exception:
    print("0")
PY
)"
if [ "$NO_START" -eq 0 ] && [ "$HAS_KEY" = "1" ]; then
  systemctl restart cft-gallery.service
  echo "已启动并设置开机自启：cft-gallery.service"
elif [ "$NO_START" -eq 0 ]; then
  echo "config.json 中 api_key 为空：服务已 enable 但未启动；填写后执行 systemctl start cft-gallery"
else
  echo "已完成安装（--no-start）：填写 config.json 后执行 systemctl start cft-gallery"
fi
echo "CLI 已验证安装：/usr/local/bin/cft-gallery（无监听端口，仅 SSH 调用）"
