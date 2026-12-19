# HEIPTV 原生部署（不使用 Docker）

这套方案用 **Python venv + lighttpd + systemd** 运行 HEIPTV，不再依赖 Docker、docker-compose 和 supervisord。Docker 文件仍保留，方便回滚或临时并行验证。

## 适用环境

- Debian 11/12 或 Ubuntu 22.04/24.04
- root/sudo 权限
- systemd
- 局域网内可访问 `BOFANG_SERVER` 的 rtp2httpd

## 目录

默认安装到 `/opt/heiptv`：

```text
/opt/heiptv/
├── venv/                 # requests / python-dotenv
├── config/               # 脚本和 .env
├── output/lighttpd/root/ # Web 根目录
├── logs/
└── deploy/native/
    ├── install.sh
    ├── lighttpd.conf
    └── *.service / *.timer
```

## 全新安装

```bash
cd /opt/heiptv
sudo bash deploy/native/install.sh
```

安装后编辑配置：

```bash
sudoedit /opt/heiptv/config/.env
```

至少确认：

```env
WEB_PATH=/opt/heiptv/output/lighttpd/root/
LOGO_PATH=/opt/heiptv/output/lighttpd/root/logo/
ADMIN_TOKEN=换成你的管理令牌
```

首次抓取：

```bash
sudo systemctl start heiptv-iptv.service
sudo systemctl start heiptv-logo.service
```

也可以让安装脚本执行第一次抓取：

```bash
sudo RUN_FIRST=1 bash deploy/native/install.sh
```

访问：

```text
http://服务器IP:2000/
```

## 从当前 Docker 迁移

迁移会在同一个项目目录 `/opt/heiptv` 上操作，先停 Docker，避免端口和输出目录冲突。

### 1. 备份

```bash
cd /opt/heiptv
tar czf /root/heiptv-backup-$(date +%Y%m%d%H%M%S).tar.gz config output
```

`config/.env` 也包含在备份里。

### 2. 停止 Docker

```bash
cd /opt/heiptv
docker compose down
```

确认 2000/554 端口已经释放：

```bash
ss -ltnp | grep -E ':(2000|554)\b' || true
```

### 3. 安装原生服务

```bash
cd /opt/heiptv
sudo bash deploy/native/install.sh
```

安装脚本会：

- 安装 `python3-venv`、`lighttpd`、`curl` 等依赖
- 创建 `heiptv` 系统用户
- 创建 venv 并安装 `requests`、`python-dotenv`
- 把脚本复制到 `/opt/heiptv/config/`
- 备份现有 `.env`，并把 `/app/output/...` 路径改成 `/opt/heiptv/output/...`
- 生成 `deploy/native/lighttpd.conf`
- 安装并启用 `heiptv-admin`、`heiptv-lighttpd` 和两个定时器

安装完成后检查：

```bash
systemctl status heiptv-admin heiptv-lighttpd --no-pager
systemctl list-timers 'heiptv-*' --no-pager
curl -s http://127.0.0.1:2000/api/status | head
```

### 4. 手动跑一次任务

```bash
sudo systemctl start heiptv-iptv.service
sudo systemctl start heiptv-logo.service
```

看日志：

```bash
journalctl -u heiptv-iptv.service -n 100 --no-pager
ls -la /opt/heiptv/output/lighttpd/root
```

### 5. 验证

- 打开 `http://服务器IP:2000/`
- 检查首页、频道列表、播放列表、Logo、M3U 预览
- 检查管理设置里的“立即刷新”和日志
- 检查 Ku9/rtp2httpd 使用的 M3U

迁移后 Docker 容器保持停止即可。确认稳定后再决定是否删除 Docker 文件。

## 两种部署方式的关系

项目同时保留 Docker 和原生两套部署文件，**任选其一运行即可**：

- Docker 方式：`docker compose up -d`
- 原生方式：`sudo bash deploy/native/install.sh`

同一时间只运行一种方式，不需要同时监听两套端口，也不需要复制两份目录：

- 切换到原生前：先 `docker compose down`
- 切换回 Docker 前：先停掉原生服务
  ```bash
  sudo systemctl disable --now heiptv-admin heiptv-lighttpd heiptv-iptv.timer heiptv-logo.timer
  ```
- rtp2httpd 的 `external-m3u` 继续指向当前运行方式生成的 Web 地址

两种方式共享同一份 `config/` 和 `output/` 作为迁移基础，但不要同时启动，否则会重复抓频道/EPG 并争用端口。

## 回滚到 Docker

原生安装会备份 `.env`：

```bash
ls -l /opt/heiptv/config/.env.bak.*
sudo systemctl disable --now heiptv-admin heiptv-lighttpd heiptv-iptv.timer heiptv-logo.timer
# 把备份的 .env 恢复成 Docker 使用的 /app/output 路径
sudo cp /opt/heiptv/config/.env.bak.时间戳 /opt/heiptv/config/.env

cd /opt/heiptv
docker compose up -d
```

Docker 容器启动后会继续使用 `config/` 和 `output/` 挂载目录。

## 服务管理

```bash
sudo systemctl status heiptv-admin heiptv-lighttpd
sudo systemctl restart heiptv-admin heiptv-lighttpd
sudo systemctl start heiptv-iptv.service
sudo journalctl -u heiptv-admin -f
```

可选 RTSP 代理：

```bash
sudo systemctl enable --now heiptv-rtspproxy.service
```

554 是特权端口，unit 已配置 `CAP_NET_BIND_SERVICE`，不需要用 root 身份运行脚本。

## 更新

```bash
cd /opt/heiptv
git pull
sudo bash deploy/native/install.sh
sudo systemctl restart heiptv-admin heiptv-lighttpd
```

`install.sh` 会保留 `.env` 并重新生成 unit 和 lighttpd 配置。

## 常见问题

### heiptv-admin 报 203/EXEC

```
Failed at step EXEC spawning /opt/heiptv/venv/bin/python: Permission denied
```

常见原因有两个：

1. venv 是用 root PATH 里的 pyenv 等解释器创建的，`venv/bin/python` 软链到 `/root/.pyenv/...`，`heiptv` 用户无法穿过 `/root`。
2. `/opt/heiptv` 或 venv 目录不可穿过/执行，或 `/opt` 挂载了 `noexec`。

如果是原因 1，用系统 Python 重建 venv：

```bash
rm -rf /opt/heiptv/venv
/usr/bin/python3 -m venv /opt/heiptv/venv
/opt/heiptv/venv/bin/pip install requests python-dotenv
chmod -R a+rX /opt/heiptv/venv
runuser -u heiptv -- /opt/heiptv/venv/bin/python -V
systemctl restart heiptv-admin
```

如果是目录权限问题，修复：

```bash
chmod 0755 /opt/heiptv /opt/heiptv/config /opt/heiptv/output
chmod -R a+rX /opt/heiptv/venv
# a+rX 不会给无执行位的普通文件补 x，显式修 venv/bin
find /opt/heiptv/venv/bin -maxdepth 1 -type f -exec chmod 0755 {} +
chgrp www-data /opt/heiptv/logs
chmod 0775 /opt/heiptv/logs
systemctl restart heiptv-admin
journalctl -u heiptv-admin -n 50 --no-pager
```

确认服务用户能执行 Python（不会弹 sudo 就说明系统没装 sudo，直接用 runuser）：

```bash
runuser -u heiptv -- /opt/heiptv/venv/bin/python -V
```

如果还报 Permission denied，检查 `/opt` 是否挂载了 `noexec`：

```bash
findmnt -T /opt/heiptv -o TARGET,SOURCE,FSTYPE,OPTIONS
namei -l /opt/heiptv/venv/bin/python
```

如果是 `noexec`，把 venv 放到可执行目录，例如 `/usr/local/lib/heiptv-venv`，再改 systemd unit 的 `ExecStart` 路径。

### heiptv-lighttpd 报 255

先看两个地方：

```bash
sudo journalctl -u heiptv-lighttpd -n 80 --no-pager
sudo cat /opt/heiptv/logs/lighttpd.error.log
```

同时检查端口和路径权限：

```bash
sudo ss -ltnp | grep -E ':(2000|8091)\b' || true
namei -l /opt/heiptv/output/lighttpd/root
chmod 0755 /opt/heiptv /opt/heiptv/output /opt/heiptv/output/lighttpd /opt/heiptv/output/lighttpd/root
chmod -R a+rX /opt/heiptv/output
chgrp www-data /opt/heiptv/logs
chmod 0775 /opt/heiptv/logs
touch /opt/heiptv/logs/lighttpd.error.log
chown www-data:www-data /opt/heiptv/logs/lighttpd.error.log
chmod 0640 /opt/heiptv/logs/lighttpd.error.log
systemctl restart heiptv-lighttpd
```

如果 2000 还被 Docker 或旧 lighttpd 占用，先停掉占用进程：

```bash
cd /opt/heiptv
docker compose down
```

### 首页 200 但 /api 为空

`admin` 没起来时 `/api/` 会反代失败或返回 502：

```bash
systemctl status heiptv-admin --no-pager
curl -s http://127.0.0.1:8091/api/status | head
```

## 注意

- Debian 12 的 `lighttpd` 单包已包含 `mod_proxy`、`mod_setenv`、`mod_auth`，不需要额外模块包。
- 不要给 `heiptv-admin` 加 `PrivateTmp=true`，否则它和定时任务使用的 `/tmp/heiptv-*.lock` 文件锁会隔离。
- `ADMIN_TOKEN` 为空时，状态和配置接口可读，刷新和日志接口会被拒绝。
- 输出文件由 `heiptv` 用户生成，lighttpd 以 `www-data` 读取；安装脚本会把目录设为 755、文件设为 644。
- 原生环境如果重新运行 `extract_auth.py`，它默认仍会生成 `/app/...` 路径；记得把 `WEB_PATH`、`LOGO_PATH` 改回 `/opt/heiptv/output/lighttpd/root/`，或者直接使用安装脚本改写后的 `.env`。
