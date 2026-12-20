# HEIPTV 原生部署（systemd，不使用 Docker）

使用 **Python venv + systemd 单一服务** 运行 HEIPTV：`server.py` 一个进程同时提供 Web 页面、JSON API 与进程内定时任务（默认每天 01:00 / 13:00 抓取频道与节目单，01:01 / 13:01 下载 Logo；时间可在网页「设置 → 参数设置 → UPDATE_TIMES」修改）。不再需要 lighttpd、supervisord、`admin.py`、`starttask.py` 和 systemd timer。

## 适用环境

- Debian 11/12 或 Ubuntu 22.04/24.04
- root / sudo 权限
- systemd
- 能访问河北联通 IPTV EPG 服务器，局域网内可访问 `BOFANG_SERVER`（rtp2httpd）

## 目录

默认安装到 `/opt/heiptv`：

```text
/opt/heiptv/
├── venv/                    # requests / python-dotenv
├── config/                  # 脚本 + .env + layout.json + www/（新前端）
├── output/                  # 输出目录，同时就是 Web 根目录
├── logs/                    # 服务、抓取、手动刷新日志
└── deploy/native/           # install.sh 与 unit 模板
```

## 全新安装

```bash
cd /opt/heiptv
sudo bash deploy/native/install.sh
```

安装脚本会：

1. 安装 `python3 python3-venv python3-pip curl tzdata util-linux iproute2 ca-certificates`；
2. 创建 `heiptv` 服务用户与目录；
3. 创建 venv 并安装 `requests`、`python-dotenv`；
4. 复制核心脚本（`iptv.py`、`getlogo.py`、`server.py`、`grouping.py`、`subscriptions.py`、`heiptv_env.py`、`extract_auth.py`、`rtspproxy.py`）到 `/opt/heiptv/config/`，复制 `web/` 到 `/opt/heiptv/config/www/`；
5. 准备 `/opt/heiptv/config/.env`（已有则先备份；自动把路径改为 `/opt/heiptv/output/` 与 `output/logo/`，并把旧的 `output/lighttpd/root` 产物迁移到 `output/`）；
6. 生成并启用 `heiptv-server.service`（可选 `heiptv-rtspproxy.service`），停用并移除旧的 `heiptv-admin` / `heiptv-lighttpd` / `heiptv-iptv.timer` / `heiptv-logo.timer`。

安装后编辑配置：

```bash
sudoedit /opt/heiptv/config/.env
```

至少确认：

```env
LAN_SERVER=服务器IP
BOFANG_SERVER=rtp2httpd服务器IP
WEB_PORT=18123
ADMIN_TOKEN=换成你的管理令牌
```

以及抓包得到的鉴权参数。修改后重启：

```bash
sudo systemctl restart heiptv-server
```

访问：

```text
http://服务器IP:18123/                     # 新版观看页
http://服务器IP:18123/#subscriptions       # 订阅
http://服务器IP:18123/#settings            # 设置 / 自定义分组
http://服务器IP:18123/sources.html         # 旧页面（保留）
```

首次启动且没有频道快照会自动抓取一次；也可在设置页点“立即刷新”（需填写管理令牌）。

## 从旧版（lighttpd + admin + timers）迁移

直接重新运行安装脚本即可：

```bash
cd /opt/heiptv
git pull
sudo bash deploy/native/install.sh
```

脚本会保留并备份原有 `config/.env`、`config/layout.json` 与 `output/` 产物，把旧单元文件从 `/etc/systemd/system/` 移除，改为单一 `heiptv-server.service`。如果旧 `.env` 的 `WEB_PORT` 仍是 2000，安装脚本会按该端口提供服务，访问地址相应变为 `:2000`；想统一到 18123 可自行修改 `.env` 的 `WEB_PORT=18123` 后重启。

回滚到旧版本：`git checkout` 回旧提交后重新运行旧版安装脚本，并把 `.env.bak.*` 备份恢复（旧版需要 lighttpd / admin / timer）。旧版部署文件仍在 `main` 分支历史中。

## 从 Docker 迁移

两者共用 `config/` 和 `output/` 目录结构，同一时间只运行一种：

```bash
cd /opt/heiptv
docker compose down
sudo bash deploy/native/install.sh
```

切换到原生前备份 `.env` 的路径会被安装脚本自动改写为 `/opt/heiptv/...`；切回 Docker 时从 `.env.bak.*` 恢复（或把路径改回 `/app/output/...`）后 `docker compose up -d`，注意 Docker 端口映射需与 `WEB_PORT` 一致（默认 18123）。

## 服务管理

```bash
sudo systemctl status heiptv-server
sudo systemctl restart heiptv-server
sudo journalctl -u heiptv-server -f
tail -f /opt/heiptv/logs/iptv.log
```

可选 RTSP 代理（监听 554，默认不启用；如你确实需要）：

```bash
sudo systemctl enable --now heiptv-rtspproxy.service
```

## 更新

```bash
cd /opt/heiptv
git pull
sudo bash deploy/native/install.sh
```

安装脚本会保留 `.env` / `layout.json` / 输出目录并重新生成启动单元。

## 常见问题

### `heiptv-server` 启动失败 / 端口被占用

```bash
sudo journalctl -u heiptv-server -n 100 --no-pager
sudo ss -ltnp | grep -E ':18123\b' || true
```

如果 Docker 容器仍占用端口，先 `docker compose down`；也可以修改 `.env` 的 `WEB_PORT` 后重启服务。

### venv Python 无法被 heiptv 用户执行

安装脚本固定用 `/usr/bin/python3`（系统解释器）创建 venv；如 `/opt` 挂载了 `noexec`，把 venv 改放到可执行目录（如 `/usr/local/lib/heiptv-venv`）并同步修改 unit 的 `VENV_DIR`/`ExecStart`。确认可执行：

```bash
runuser -u heiptv -- /opt/heiptv/venv/bin/python -V
```

### 刷新 / 保存分组返回 403

`.env` 里的 `ADMIN_TOKEN` 为空或与页面填写的令牌不一致。设置后重启 `heiptv-server`，在设置页重新填写令牌。

### 页面 `/api/` 请求失败

打开设置页查看任务状态与日志；确认 `/opt/heiptv/logs/server.log` 与 `iptv.log`。原生部署不再有 `heiptv-admin` / `heiptv-lighttpd` 服务。

### 日志文件

- 服务与 HTTP：`/opt/heiptv/logs/server.log`
- 频道/节目单抓取：`/opt/heiptv/logs/iptv.log`
- Logo 下载：`/opt/heiptv/logs/getlogo.log`
- 手动刷新：`/opt/heiptv/logs/refresh.log`

设置页“读取日志”需要填写管理令牌。

### 飞牛 FPK 说明

原生部署与飞牛 FPK 不共用 service；FPK 由 `fpk/cmd/main` 管理，路径使用 fnOS 注入的 `TRIM_PKGETC` / `TRIM_PKGVAR` / `TRIM_APPDEST`，详见仓库 README 与 `fpk/`。
