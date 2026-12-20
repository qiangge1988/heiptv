#!/usr/bin/env bash
# 打包 HEIPTV 飞牛 fnOS 应用（.fpk）
#
# 用法：
#   bash tools/build_fpk.sh
#
# 可选环境变量：
#   PIP_INDEX_URL      pip 镜像（默认使用 pip 配置/官方源）
#   FPK_VENDOR_DIR     已有 vendor 目录（离线构建时直接复用，免联网 pip）
#   SOURCE_DATE_EPOCH  固定 tar 时间戳（可重现构建，默认取最近提交时间）
#
# 产物：dist/heiptv-<version>.fpk
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FPK="$ROOT/fpk"
cd "$ROOT"

[ -f "$FPK/manifest" ] || { echo "缺少 fpk/manifest" >&2; exit 1; }
for required in ICON.PNG ICON_256.PNG ui/config config/privilege config/resource \
                wizard/install wizard/config cmd/main cmd/install_init cmd/install_callback \
                cmd/uninstall_init cmd/uninstall_callback cmd/upgrade_init cmd/upgrade_callback \
                cmd/config_init cmd/config_callback; do
  [ -e "$FPK/$required" ] || { echo "缺少 fpk/$required（检查是否被 .gitignore 忽略或未提交）" >&2; exit 1; }
done
VERSION="$(grep -E '^version=' "$FPK/manifest" | head -n1 | cut -d= -f2 | tr -d '[:space:]')"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "manifest 版本不符合 X.Y.Z: $VERSION" >&2; exit 1; }

SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 1700000000)}"
TAR_DET=(--sort=name --mtime="@${SOURCE_DATE_EPOCH}" --owner=0 --group=0 --numeric-owner)
PY="${PYTHON:-python3}"

BUILD="$(mktemp -d "${TMPDIR:-/tmp}/heiptv-fpk.XXXXXX")"
trap 'rm -rf -- "$BUILD"' EXIT
SRC="$BUILD/src"
mkdir -p "$SRC/server" "$SRC/www" "$SRC/ui"

echo "==> 复制服务端代码"
for f in server.py iptv.py getlogo.py grouping.py subscriptions.py heiptv_env.py extract_auth.py rtspproxy.py .env.example; do
  [ -f "$ROOT/$f" ] || { echo "缺少 $ROOT/$f" >&2; exit 1; }
  install -m 0644 "$ROOT/$f" "$SRC/server/$f"
done

echo "==> 复制前端与桌面图标"
cp -a "$ROOT/web/." "$SRC/www/"
printf '%s\n' "$VERSION" > "$SRC/www/VERSION"
cp -a "$FPK/ui/." "$SRC/ui/"

echo "==> 准备 Python 依赖（vendor/）"
VENDOR="$SRC/server/vendor"
mkdir -p "$VENDOR"
if [ -n "${FPK_VENDOR_DIR:-}" ] && [ -d "${FPK_VENDOR_DIR}" ]; then
  cp -a "${FPK_VENDOR_DIR}/." "$VENDOR/"
else
  PIP_ARGS=(--quiet --disable-pip-version-check --target "$VENDOR" --no-compile)
  if [ -n "${PIP_INDEX_URL:-}" ]; then
    PIP_ARGS+=(-i "$PIP_INDEX_URL")
  fi
  "$PY" -m pip install "${PIP_ARGS[@]}" requests python-dotenv
fi
find "$VENDOR" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$VENDOR" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete 2>/dev/null || true
rm -rf "$VENDOR/bin" 2>/dev/null || true

echo "==> 语法与依赖检查"
"$PY" - "$SRC/server" <<'PYEOF'
import sys, py_compile
from pathlib import Path
root = Path(sys.argv[1])
for path in sorted(root.glob('*.py')):
    py_compile.compile(str(path), cfile=str(path) + 'c', doraise=True)
for path in root.glob('*.pyc'):
    path.unlink()
print('Python 语法通过')
PYEOF
PYTHONPATH="$VENDOR" "$PY" -c "import requests, dotenv; print('vendor 依赖可导入: requests', requests.__version__)"
if command -v node >/dev/null 2>&1; then
  node --check "$SRC/www/app.js" && echo "JavaScript 语法通过"
fi

if grep -rnE '/vol[0-9]+|/usr/local/apps' "$FPK" --include='*.sh' --include='main' \
      --include='*_callback' --include='*_init' 2>/dev/null | grep -q .; then
  echo "fpk 脚本中不允许硬编码卷路径" >&2
  exit 1
fi

echo "==> 打包 app.tgz"
tar "${TAR_DET[@]}" -czf "$BUILD/app.tgz" -C "$SRC" server www ui

echo "==> 组装 FPK"
STAGE="$BUILD/root"
mkdir -p "$STAGE"
cp "$FPK/ICON.PNG" "$FPK/ICON_256.PNG" "$FPK/manifest" "$BUILD/app.tgz" "$STAGE/"
cp -a "$FPK/cmd" "$FPK/config" "$FPK/wizard" "$STAGE/"
chmod 0644 "$STAGE/ICON.PNG" "$STAGE/ICON_256.PNG" "$STAGE/manifest" "$STAGE/app.tgz"
chmod 0755 "$STAGE/cmd" "$STAGE/config" "$STAGE/wizard"
chmod 0755 "$STAGE/cmd"/* 2>/dev/null || true
find "$STAGE/config" "$STAGE/wizard" -type f -exec chmod 0755 {} + 2>/dev/null || true

mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/heiptv-$VERSION.fpk"
( cd "$STAGE" && tar "${TAR_DET[@]}" -czf "$OUT" ICON.PNG ICON_256.PNG app.tgz manifest cmd config wizard )

echo "==> 校验包结构"
TOP="$(tar tzf "$OUT" | awk -F/ '{print $1}' | sort -u | tr '\n' ' ')"
EXPECT="ICON.PNG ICON_256.PNG app.tgz cmd config manifest wizard "
[ "$TOP" = "$EXPECT" ] || { echo "FPK 根层结构异常: $TOP" >&2; exit 1; }
APP_TOP="$(tar tzf "$BUILD/app.tgz" | awk -F/ '{print $1}' | sort -u | tr '\n' ' ')"
[ "$APP_TOP" = "server ui www " ] || { echo "app.tgz 顶层结构异常: $APP_TOP" >&2; exit 1; }
APP_LIST="$(tar tzf "$BUILD/app.tgz")"
grep -qx 'server/server.py' <<< "$APP_LIST" || { echo "app.tgz 缺少 server/server.py" >&2; exit 1; }
grep -qx 'www/index.html' <<< "$APP_LIST" || { echo "app.tgz 缺少 www/index.html" >&2; exit 1; }
grep -qx 'ui/config' <<< "$APP_LIST" || { echo "app.tgz 缺少 ui/config" >&2; exit 1; }

echo
echo "出包成功: $OUT"
echo "大小: $(stat -c %s "$OUT" 2>/dev/null || stat -f %z "$OUT") 字节"
echo "SHA256: $(sha256sum "$OUT" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$OUT" | cut -d' ' -f1)"
