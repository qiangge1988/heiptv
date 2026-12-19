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
WEB_PORT=${WEB_PORT:-2000}
ADMIN_PORT=${ADMIN_PORT:-8091}
RUN_USER=${RUN_USER:-heiptv}
RUN_GROUP=${RUN_GROUP:-$RUN_USER}
VENV_DIR=${VENV_DIR:-$APP_DIR/venv}
PYTHON="$VENV_DIR/bin/python"
ENV_FILE="$APP_DIR/config/.env"

log "HEIPTV 原生部署"
log "源码: $SOURCE_DIR"
log "安装目录: $APP_DIR"
log "Web 端口: $WEB_PORT，管理端口: 127.0.0.1:$ADMIN_PORT"

for file in iptv.py admin.py getlogo.py rtspproxy.py extract_auth.py .env.example; do
  [ -f "$SOURCE_DIR/$file" ] || fail "缺少 $SOURCE_DIR/$file"
done

log "安装系统依赖"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-venv lighttpd curl tzdata util-linux iproute2 ca-certificates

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
  "$APP_DIR/output/lighttpd" \
  "$APP_DIR/output/lighttpd/root" \
  "$APP_DIR/logs" \
  "$APP_DIR/deploy" \
  "$APP_DIR/deploy/native"
# install -d 对已存在目录不一定改权限，显式修正，保证 heiptv 用户可穿过目录。
chmod 0755 "$APP_DIR" "$APP_DIR/deploy" "$APP_DIR/deploy/native" "$APP_DIR/logs"
chmod 0755 "$APP_DIR/config" "$APP_DIR/output" "$APP_DIR/output/lighttpd" "$APP_DIR/output/lighttpd/root"
install -d -m 0755 /var/cache/lighttpd/uploads
chown www-data:www-data /var/cache/lighttpd/uploads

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
# venv 是 root 创建的，确保服务用户至少能读/执行。
chmod -R a+rX "$VENV_DIR"
# a+rX 不会给本来就无执行位的普通文件补 x，显式修 bin 下的可执行文件。
find "$VENV_DIR/bin" -maxdepth 1 -type f -exec chmod 0755 {} +
if ! runuser -u "$RUN_USER" -- "$PYTHON" -V >/dev/null 2>&1; then
  fail "venv Python 对 $RUN_USER 不可执行: $PYTHON（检查解释器是否位于 /root 或 noexec 挂载）"
fi

log "复制脚本"
for file in iptv.py admin.py getlogo.py rtspproxy.py extract_auth.py; do
  install -m 0755 "$SOURCE_DIR/$file" "$APP_DIR/config/$file"
done

log "准备 .env"
if [ -f "$ENV_FILE" ]; then
  cp -a "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d%H%M%S)"
  log "已备份原 .env"
else
  cp "$SOURCE_DIR/.env.example" "$ENV_FILE"
  log "已从 .env.example 创建 .env，请填写 IPTV 鉴权参数"
fi
sed -i \
  -e "s#/app/output/lighttpd/root#${APP_DIR}/output/lighttpd/root#g" \
  -e "s#/app/output/lighttps/root#${APP_DIR}/output/lighttpd/root#g" \
  "$ENV_FILE"
grep -q '^WEB_PATH=' "$ENV_FILE" || echo "WEB_PATH=${APP_DIR}/output/lighttpd/root/" >> "$ENV_FILE"
grep -q '^LOGO_PATH=' "$ENV_FILE" || echo "LOGO_PATH=${APP_DIR}/output/lighttpd/root/logo/" >> "$ENV_FILE"
chown "$RUN_USER:$RUN_GROUP" "$ENV_FILE"
chmod 600 "$ENV_FILE"

log "生成 lighttpd 配置和 systemd unit"
render() {
  local src=$1
  local dest=$2
  sed \
    -e "s#__APP_DIR__#${APP_DIR}#g" \
    -e "s#__WEB_PORT__#${WEB_PORT}#g" \
    -e "s#__ADMIN_PORT__#${ADMIN_PORT}#g" \
    -e "s#__RUN_USER__#${RUN_USER}#g" \
    -e "s#__RUN_GROUP__#${RUN_GROUP}#g" \
    -e "s#__PYTHON__#${PYTHON}#g" \
    "$src" > "$dest"
}

render "$SCRIPT_DIR/lighttpd.conf.in" "$APP_DIR/deploy/native/lighttpd.conf"
for unit in \
  heiptv-admin.service \
  heiptv-lighttpd.service \
  heiptv-iptv.service \
  heiptv-iptv.timer \
  heiptv-logo.service \
  heiptv-logo.timer \
  heiptv-rtspproxy.service; do
  render "$SCRIPT_DIR/$unit.in" "/etc/systemd/system/$unit"
done

chown -R "$RUN_USER:$RUN_GROUP" "$APP_DIR/config" "$APP_DIR/logs" "$APP_DIR/output"
find "$APP_DIR/output" -type d -exec chmod 0755 {} +
find "$APP_DIR/output" -type f -exec chmod 0644 {} +
chmod 0755 "$APP_DIR" "$APP_DIR/config" "$APP_DIR/output"
chmod 0755 "$APP_DIR/config"/*.py
chmod 0644 "$APP_DIR/deploy/native/lighttpd.conf"
chmod 0600 "$ENV_FILE"
# lighttpd 以 www-data 运行，日志目录允许它创建 error log。
chgrp www-data "$APP_DIR/logs"
chmod 0775 "$APP_DIR/logs"
touch "$APP_DIR/logs/lighttpd.error.log"
chown www-data:www-data "$APP_DIR/logs/lighttpd.error.log"
chmod 0640 "$APP_DIR/logs/lighttpd.error.log"

log "检查 lighttpd 配置"
if ! /usr/sbin/lighttpd -tt -f "$APP_DIR/deploy/native/lighttpd.conf"; then
  fail "lighttpd 配置检查失败，请查看上面的错误"
fi

log "检查端口"
if command -v ss >/dev/null 2>&1; then
  # 重新运行安装脚本时，本项目的旧服务可能仍在监听；只有被其他进程占用才报错。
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
  if port_in_use "$WEB_PORT" && ! port_owner_is_unit "$WEB_PORT" heiptv-lighttpd.service; then
    fail "端口 $WEB_PORT 已被占用，请先停止 Docker 或旧 Web 服务"
  fi
  if port_in_use "$ADMIN_PORT" && ! port_owner_is_unit "$ADMIN_PORT" heiptv-admin.service; then
    fail "端口 $ADMIN_PORT 已被占用，请先停止旧的管理服务"
  fi
fi

log "启用服务"
systemctl daemon-reload
systemctl enable heiptv-admin.service heiptv-lighttpd.service
systemctl restart heiptv-admin.service heiptv-lighttpd.service
systemctl enable --now heiptv-iptv.timer heiptv-logo.timer

if ! grep -qE '^ADMIN_TOKEN=.+$' "$ENV_FILE"; then
  log "提示：$ENV_FILE 里的 ADMIN_TOKEN 为空，刷新和日志接口会被拒绝"
fi

if [ "${RUN_FIRST:-0}" = "1" ]; then
  log "执行第一次频道抓取"
  systemctl start heiptv-iptv.service
fi

log "安装完成"
printf 'Web:        http://<服务器IP>:%s/\n' "$WEB_PORT"
printf '管理接口:   http://<服务器IP>:%s/api/status（由 lighttpd 反代）\n' "$WEB_PORT"
printf '配置:       %s\n' "$ENV_FILE"
printf '日志:       %s\n' "$APP_DIR/logs"
printf '定时任务:   systemctl list-timers "heiptv-*"\n'
printf '如需 RTSP 代理: systemctl enable --now heiptv-rtspproxy.service\n'
