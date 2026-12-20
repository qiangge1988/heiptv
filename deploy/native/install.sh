#!/usr/bin/env bash
set -euo pipefail

log() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

if [ "$(id -u)" -ne 0 ]; then
  fail "请用 root 或 sudo 运行此脚本"
fi

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SOURCE_DIR=${SOURCE_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}
APP_DIR=${APP_DIR:-/opt/heiptv}
RUN_USER=${RUN_USER:-heiptv}
RUN_GROUP=${RUN_GROUP:-$RUN_USER}
VENV_DIR=${VENV_DIR:-$APP_DIR/venv}
PYTHON="$VENV_DIR/bin/python"
ENV_FILE="$APP_DIR/config/.env"

log "HEIPTV 原生部署（单一 Python 服务：Web + API + 定时任务）"
log "源码: $SOURCE_DIR"
log "安装目录: $APP_DIR"

CORE_FILES=(iptv.py getlogo.py server.py grouping.py subscriptions.py heiptv_env.py extract_auth.py rtspproxy.py)
for file in "${CORE_FILES[@]}" .env.example; do
  [ -f "$SOURCE_DIR/$file" ] || fail "缺少 $SOURCE_DIR/$file"
done
[ -f "$SOURCE_DIR/web/index.html" ] || fail "缺少 $SOURCE_DIR/web/index.html"
[ -f "$SCRIPT_DIR/heiptv-server.service.in" ] || fail "缺少 systemd unit 模板"

log "安装系统依赖（不再需要 lighttpd / supervisor）"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip curl tzdata util-linux iproute2 ca-certificates

log "创建服务用户和目录"
if ! getent group "$RUN_GROUP" >/dev/null; then
  groupadd --system "$RUN_GROUP"
fi
if ! id -u "$RUN_USER" >/dev/null 2>&1; then
  useradd --system --gid "$RUN_GROUP" --home-dir "$APP_DIR" \
    --shell /usr/sbin/nologin "$RUN_USER"
fi
install -d -m 0755 \
  "$APP_DIR" \
  "$APP_DIR/config" \
  "$APP_DIR/output" \
  "$APP_DIR/logs" \
  "$APP_DIR/deploy" \
  "$APP_DIR/deploy/native"
chmod 0755 "$APP_DIR" "$APP_DIR/deploy" "$APP_DIR/deploy/native" "$APP_DIR/logs"
chmod 0755 "$APP_DIR/config" "$APP_DIR/output"

log "创建 Python 虚拟环境"
# 必须用系统 Python 创建 venv；root 的 PATH 里若有 pyenv 等解释器，
# venv 会软链到 /root/...，heiptv 服务用户无法穿过 /root 执行。
PYTHON_BIN=/usr/bin/python3
[ -x "$PYTHON_BIN" ] || PYTHON_BIN=$(command -v python3)
if [ ! -x "$PYTHON" ] || ! runuser -u "$RUN_USER" -- "$PYTHON" -V >/dev/null 2>&1; then
  rm -rf "$VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install requests python-dotenv
chmod -R a+rX "$VENV_DIR"
find "$VENV_DIR/bin" -maxdepth 1 -type f -exec chmod 0755 {} +
if ! runuser -u "$RUN_USER" -- "$PYTHON" -V >/dev/null 2>&1; then
  fail "venv Python 对 $RUN_USER 不可执行: $PYTHON（检查解释器是否位于 /root 或 noexec 挂载）"
fi

log "复制脚本与新前端"
for file in "${CORE_FILES[@]}"; do
  install -m 0755 "$SOURCE_DIR/$file" "$APP_DIR/config/$file"
done
rm -rf "$APP_DIR/config/www"
install -d -m 0755 "$APP_DIR/config/www"
cp -a "$SOURCE_DIR/web/." "$APP_DIR/config/www/"

log "准备 .env"
if [ -f "$ENV_FILE" ]; then
  cp -a "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d%H%M%S)"
  log "已备份原 .env"
else
  cp "$SOURCE_DIR/.env.example" "$ENV_FILE"
  log "已从 .env.example 创建 .env，请填写 IPTV 鉴权参数"
fi
# 旧版的 output/lighttpd/root 已精简为直接使用 output/：迁移旧产物并改写 .env 路径
if [ -d "$APP_DIR/output/lighttpd/root" ]; then
  log "迁移旧输出目录 output/lighttpd/root -> output/"
  cp -a "$APP_DIR/output/lighttpd/root/." "$APP_DIR/output/" 2>/dev/null || true
  rm -rf "$APP_DIR/output/lighttpd"
fi
sed -i \
  -e "s#/app/output/lighttpd/root#${APP_DIR}/output#g" \
  -e "s#/app/output/lighttps/root#${APP_DIR}/output#g" \
  -e "s#${APP_DIR}/output/lighttpd/root#${APP_DIR}/output#g" \
  "$ENV_FILE"
grep -q '^WEB_PATH=' "$ENV_FILE" || echo "WEB_PATH=${APP_DIR}/output/" >> "$ENV_FILE"
grep -q '^LOGO_PATH=' "$ENV_FILE" || echo "LOGO_PATH=${APP_DIR}/output/logo/" >> "$ENV_FILE"
if ! grep -q '^WEB_PORT=' "$ENV_FILE"; then
  echo "WEB_PORT=18123" >> "$ENV_FILE"
fi

WEB_PORT=$(grep -E '^WEB_PORT=' "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '[:space:]"'"'"'')
WEB_PORT=${WEB_PORT:-18123}
if ! [[ "$WEB_PORT" =~ ^[0-9]+$ ]] || [ "$WEB_PORT" -lt 1 ] || [ "$WEB_PORT" -gt 65535 ]; then
  fail ".env 里的 WEB_PORT 无效：$WEB_PORT"
fi
chown "$RUN_USER:$RUN_GROUP" "$ENV_FILE"
chmod 600 "$ENV_FILE"

log "生成 systemd 配置（单一 heiptv-server 服务）"
render() {
  local src=$1
  local dest=$2
  sed \
    -e "s#__APP_DIR__#${APP_DIR}#g" \
    -e "s#__WEB_PORT__#${WEB_PORT}#g" \
    -e "s#__RUN_USER__#${RUN_USER}#g" \
    -e "s#__RUN_GROUP__#${RUN_GROUP}#g" \
    -e "s#__PYTHON__#${PYTHON}#g" \
    "$src" > "$dest"
}

render "$SCRIPT_DIR/heiptv-server.service.in" "/etc/systemd/system/heiptv-server.service"
render "$SCRIPT_DIR/heiptv-rtspproxy.service.in" "/etc/systemd/system/heiptv-rtspproxy.service"

# 清理旧版（lighttpd + admin + systemd timer）服务，避免重复监听或重复调度
systemctl disable --now heiptv-admin.service heiptv-lighttpd.service \
  heiptv-iptv.timer heiptv-logo.timer >/dev/null 2>&1 || true
for old_unit in heiptv-admin.service heiptv-lighttpd.service heiptv-iptv.service \
  heiptv-iptv.timer heiptv-logo.service heiptv-logo.timer; do
  rm -f "/etc/systemd/system/$old_unit"
done
rm -f "$APP_DIR/deploy/native/lighttpd.conf"

chown -R "$RUN_USER:$RUN_GROUP" "$APP_DIR/config" "$APP_DIR/logs" "$APP_DIR/output"
find "$APP_DIR/output" -type d -exec chmod 0755 {} +
find "$APP_DIR/output" -type f -exec chmod 0644 {} +
chmod 0755 "$APP_DIR" "$APP_DIR/config" "$APP_DIR/output"
chmod 0755 "$APP_DIR/config"/*.py
chmod 0600 "$ENV_FILE"

log "检查端口 $WEB_PORT"
if command -v ss >/dev/null 2>&1; then
  port_in_use() {
    ss -ltn "sport = :$1" 2>/dev/null | tail -n +2 | grep -q .
  }
  port_owner_is_unit() {
    local port=$1 unit=$2
    local owner main
    owner=$(ss -ltnpH "sport = :$port" 2>/dev/null | grep -oE 'pid=[0-9]+' | head -n1 | cut -d= -f2 || true)
    main=$(systemctl show -p MainPID --value "$unit" 2>/dev/null || true)
    [ -n "$owner" ] && [ "$owner" = "$main" ]
  }
  if port_in_use "$WEB_PORT" && ! port_owner_is_unit "$WEB_PORT" heiptv-server.service; then
    fail "端口 $WEB_PORT 已被占用，请先停止 Docker 或占用该端口的服务"
  fi
fi

log "启用并启动服务"
systemctl daemon-reload
systemctl enable heiptv-server.service
systemctl restart heiptv-server.service
sleep 1
systemctl --no-pager --lines=0 status heiptv-server.service || true

if ! grep -qE '^ADMIN_TOKEN=.+$' "$ENV_FILE"; then
  log "提示：$ENV_FILE 里的 ADMIN_TOKEN 为空，刷新、日志和自定义分组保存会被拒绝"
fi

log "安装完成"
printf 'Web:        http://<服务器IP>:%s/\n' "$WEB_PORT"
printf '观看:       http://<服务器IP>:%s/#watch\n' "$WEB_PORT"
printf '订阅:       http://<服务器IP>:%s/#subscriptions\n' "$WEB_PORT"
printf '设置:       http://<服务器IP>:%s/#settings\n' "$WEB_PORT"
printf '配置:       %s\n' "$ENV_FILE"
printf '日志:       %s（systemctl / journalctl -u heiptv-server -f）\n' "$APP_DIR/logs"
printf '定时任务:   已由 heiptv-server 进程内调度（频道 01:00 / 13:00，Logo 01:01 / 13:01）\n'
printf '首次启动如无频道快照会自动抓取一次；也可在设置页点“立即刷新”。\n'
printf '可选 RTSP 代理（554 端口）: systemctl enable --now heiptv-rtspproxy.service\n'
