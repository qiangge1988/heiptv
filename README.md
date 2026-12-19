# HEIPTV - 河北联通 IPTV 工具

将 IPTV 频道列表、节目单、Logo 和播放列表转换为局域网可用的 Web 服务，支持组播转单播、回看、FCC 快速换台、酷9 播放器和浏览器播放。

> 本项目基于恩山论坛帖子 [不要浪费家里免费的IPTV线路，回看真的很简单](https://www.right.com.cn/forum/thread-8438394-1-1.html) 中的 IPTV 获取器项目修改而来，原项目 Docker 镜像：`xinjiawei1/heiptv:4.1.38`。
>
> 适合已经将 IPTV 融合到内网的网络环境，融合方法参考：[河北联通，使用爱快路由器，将 IPTV 融入内网，实现回看](https://www.right.com.cn/forum/thread-8454754-1-1.html)。

> 目前仅在河北联通 IPTV 环境下测试通过，其他地区请自行验证。

## 功能特性

- **频道与节目单**：从 IPTV 服务器获取频道列表和 8 天 EPG，生成 `PL.xml` / `PL.xml.gz`
- **多种播放列表**：生成内网/外网直播、回看、组播源和酷9直播+回看 M3U
- **FCC 快速换台**：直播和组播地址自动附加 FCC 参数，支持华为/电信 FCC 协议
- **Web 管理台**：我的频道首页、播放列表管理、M3U 预览、频道列表、Logo 预览和管理弹窗
- **浏览器播放**：弹窗内嵌 rtp2httpd 播放器，支持 `#频道名` 直达
- **管理接口**：状态、立即刷新、日志和只读配置（需要 `ADMIN_TOKEN`）
- **定时任务**：每天 01:00 / 13:00 自动更新频道和 Logo
- **两种部署方式**：Docker Compose 或 systemd + venv + lighttpd

## 快速开始

### 1. 克隆项目

```bash
git clone https://github.com/qiangge1988/heiptv.git
cd heiptv
```

### 2. 获取鉴权参数

使用 Wireshark 对 IPTV 机顶盒抓包，提取鉴权参数（详见 [抓包方法](#抓包方法)）：

```bash
python3 extract_auth.py capture.txt
```

### 3. 配置环境变量

```bash
mkdir -p config output
cp capture.env config/.env
vim config/.env
```

至少修改以下配置：

```env
LAN_SERVER=部署本项目的服务器IP
BOFANG_SERVER=组播转单播服务器IP（rtp2httpd）
NET_SERVER=你的外网域名
ADMIN_TOKEN=设置一个管理令牌
```

- `LAN_SERVER`：部署本项目的服务器 IP，用于页面和 M3U
- `BOFANG_SERVER`：组播转单播服务器 IP，使用 [rtp2httpd](https://github.com/stackia/rtp2httpd) 实现组播转单播，同时用于浏览器播放器
- `NET_SERVER`：外网访问域名，没有外网需求可不改
- `ADMIN_TOKEN`：管理接口令牌，用于“立即刷新”和查看日志；留空则禁用写操作和日志

> `WEB_PATH` 和 `LOGO_PATH` 必须与 `lighttpd.conf` 的 `server.document-root` 一致，默认均为 `/app/output/lighttpd/root/`。如果旧配置写的是 `lighttps`，请改为 `lighttpd`；旧目录中的文件不会被 Web 服务读取，重新运行一次任务即可生成到新目录。

### 4. 复制脚本到配置目录

```bash
cp iptv.py admin.py getlogo.py rtspproxy.py starttask.py extract_auth.py config/
```

### 5. 启动服务

```bash
docker compose up -d
```

> 构建镜像默认使用阿里云 apt/pip 镜像；海外网络可在 `Dockerfile` 顶部修改 `APT_MIRROR` 和 `PIP_INDEX_URL`。
>
> 只更新 `iptv.py`、`admin.py`、`getlogo.py` 时，复制到 `config/` 后执行 `docker compose restart` 即可；修改 `lighttpd.conf`、`supervisord.conf` 或 `Dockerfile` 后需要执行 `docker compose build && docker compose up -d`。

### 6. 访问服务

| 服务 | 地址 | 说明 |
|------|------|------|
| 我的频道 | `http://your-ip:2000/` | 首页：分组侧栏、频道卡片、订阅地址和播放 |
| 播放列表管理 | `http://your-ip:2000/sources.html` | M3U 文件卡片、预览和下载 |
| M3U 预览 | `http://your-ip:2000/playlists.html` | 查看 M3U 文本并下载原文件 |
| 频道列表（兼容页） | `http://your-ip:2000/channels/` | 按分组展示频道，支持搜索和筛选 |
| Logo 预览 | `http://your-ip:2000/logo/` | Logo 缩略图网格、搜索和分组筛选 |
| 浏览器播放器 | `http://BOFANG_SERVER:5140/player` | rtp2httpd 内置播放器（需配置 M3U） |

> Web 页面由 `iptv.py` 生成：容器启动时立即执行一次，之后每天 01:00 / 13:00 更新。打开首页点击频道“播放”即可测试 rtp2httpd 浏览器播放。

## 播放列表与 FCC

### 生成的播放列表

| 文件 | 用途 | 说明 |
|------|------|------|
| `LanLive.m3u` | 内网直播 | 通过 rtp2httpd 组播转单播 |
| `iptv.m3u` | 组播源 | `rtp://` IGMP 组播地址，供 rtp2httpd 的 `external-m3u` 使用 |
| `NetLive.m3u` | 外网直播 | 通过 `NET_SERVER` 访问 |
| `LanReplay.m3u` | 内网回看 | 完整 `catchup-source`，兼容 rtp2httpd 回看，推荐优先使用 |
| `Replay.m3u` | 普通回看 | `catchup="append"` 写法，不兼容 rtp2httpd 回看 |
| `NetReplay.m3u` | 外网回看 | append 写法 |
| `Ku9.m3u` | 酷9 直播+回看 | HTTP 直播主地址 + 完整 RTSP `catchup-source` |
| `PL.xml.gz` | EPG 节目单 | 同时生成 `PL.xml` |

播放列表地址示例：

```text
http://your-ip:2000/LanLive.m3u
http://your-ip:2000/LanReplay.m3u
http://your-ip:2000/Ku9.m3u
http://your-ip:2000/PL.xml.gz
```

### FCC 快速换台

`iptv.m3u`、`LanLive.m3u`、`NetLive.m3u` 和 `Ku9.m3u` 的直播地址会自动附带 FCC 参数：

- FCC 服务器从频道配置的 `ChannelFCCIP` / `ChannelFCCPort` 提取
- 端口为 `8027` 时自动附加 `fcc-type=huawei`，其余端口按默认电信协议处理
- 设置 `FCC_ENABLED=0` 可关闭 FCC 参数；FCC 不可用时 rtp2httpd 会自动回退到组播

生成结果示例：

```text
http://BOFANG_SERVER:5140/udp/239.253.92.83:8012?fcc=10.7.10.172:8027&fcc-type=huawei
rtp://239.253.92.83:8012/?fcc=10.7.10.172:8027&fcc-type=huawei
```

rtp2httpd 需要能访问 FCC 服务器（多网卡时通常需指定 `upstream-interface-fcc` 或 `upstream-interface`）；如果 rtp2httpd 在 NAT 后且使用电信协议，还需配置 `fcc-listen-port-range` 和端口转发。

验证 FCC 是否生效，拉取几秒流查看响应头：

```bash
curl -s -D - -o /dev/null --max-time 3 \
  "http://BOFANG_SERVER:5140/udp/239.253.92.83:8012?fcc=10.7.10.172:8027&fcc-type=huawei"
```

- `R2H-FCC-Type: huawei`：参数已被 rtp2httpd 识别
- `R2H-FCC-Status: active`：已通过 FCC 单播快速起播
- `R2H-FCC-Status: fallback`：已回退组播，检查 rtp2httpd 到 FCC 服务器的网络和上游接口配置

### 回看说明

`LanReplay.m3u` 的主地址是 RTSP 回看源，rtp2httpd 会将其转换为 `/rtsp/...` 的 HTTP 流；`catchup-source` 是在同一地址后追加：

```text
playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}
```

原地址已有查询参数时使用 `&`，否则使用 `?`。把 rtp2httpd 的 `external-m3u` 指向 `LanReplay.m3u`，即可在播放器节目单里回看：

```ini
[global]
external-m3u = http://服务器IP:2000/LanReplay.m3u
external-m3u-update-interval = 3600
```

注意：

- rtp2httpd 的回看入口在播放器的**节目单**里，不是直接点频道播放按钮；只有在节目单里选择已播出的节目时，才会使用 `catchup-source` 发起回看请求
- 如果运营商使用的回看参数不是 `playseek`，需要相应修改 `iptv.py` 的生成逻辑
- 旧版本生成的 `RtpReplay.m3u` 和 `Rtp2httpdReplay.m3u` 已不再生成；升级后请把 `external-m3u` 改为 `LanReplay.m3u`，旧文件可手动删除
- 需要在浏览器或 VLC 中直接验证单条回看流时，可使用 rtp2httpd 的 `/rtsp/` 形式：

```text
http://BOFANG_SERVER:5140/rtsp/10.7.10.219:554/PLTV/.../723222.smil?原查询参数&playseek=YYYYMMDDHHMMSS-YYYYMMDDHHMMSS
```

### 酷9 播放列表

`Ku9.m3u` 是给局域网酷9播放器准备的“直播 + 回看”列表：

- 直播主地址：`http://BOFANG_SERVER:LIVE_PORT/udp/{IGMP}`（自动附带 FCC 参数）
- 回看：每个频道带 `catchup="default"` 和完整 RTSP `catchup-source`
- 时间参数：`playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}`
- EPG：`PL.xml.gz`，在酷9的节目单设置里选择 **XML 解析**
- 频道顺序按 M3U 顺序，酷9 不支持 `tvg-chno` 固定台号
- 当前只生成局域网版本，外网版后续再单独做

如果酷9直播打不开，先检查 `BOFANG_SERVER` 和 `LIVE_PORT` 是否可达；如果回看打不开，先确认 EPG 已加载并选择了已播出节目。

### 自定义 M3U

把自定义 `.m3u` / `.m3u8` 文件放到宿主机的 `output/lighttpd/root/` 目录；点击首页“立即刷新”或等待下一次定时任务后，它们会自动出现在播放列表卡片和 `playlists.html` 文本预览中，同样支持复制链接、预览和下载。

## Web 页面

所有页面由 `iptv.py` 在每次更新后生成，样式和脚本全部内联，不依赖外网资源，桌面和手机都可以直接打开。

### 我的频道（首页）

参考现代频道管理台布局，包含顶部导航（我的频道、播放列表、频道 Logo、设置、关于）、左侧分组栏（搜索、分组数量、快速筛选）、主区域的订阅地址切换/复制与频道卡片；支持浅色/深色主题和手机布局；顶部“立即刷新”和“状态 / 设置”调用管理接口。首页右上角的“状态 / 设置”弹窗显示任务状态、最近生成时间和刷新状态，提供“立即刷新”（顺序执行 `iptv.py` 和 `getlogo.py`）、管理令牌输入（只保存在当前浏览器会话）、只读配置（鉴权参数只显示“已设置”）和最近日志（需要管理令牌）。

![我的频道首页](docs/web-home.png)

### 播放列表管理

`sources.html` 是播放列表文件卡片页，支持预览文本、下载原文件和复制地址。点击“预览”打开 `playlists.html`，用标签页查看 M3U 文本内容，显示文件大小和行数，并可下载原文件。

![播放列表管理](docs/web-sources.png)

### 频道 Logo 与频道列表

`/logo/` 以网格展示频道图标，支持搜索和分组筛选，缺失图标显示占位。`/channels/` 按分组展示台号、频道名称和 Logo，支持按名称、台号搜索和按分组筛选。

![频道 Logo](docs/web-logo.png)

### 浏览器播放

频道列表每行的“播放”按钮会打开弹窗，内嵌 rtp2httpd 的 `/player`，并带上 `#频道名` 直达对应频道；弹窗右上角提供“新窗口打开”，用于 iframe 被拦截时兜底。播放器自带频道侧栏，可切换频道、查看节目单和回看。

![浏览器播放](docs/web-player.png)

![播放器频道侧栏](docs/web-player-channels.png)

播放器地址由 `BOFANG_SERVER` 和 `LIVE_PORT` 生成，例如：

```text
http://192.168.1.101:5140/player
```

rtp2httpd 需要先配置频道来源，例如把外部 M3U 指向本站：

```ini
[global]
external-m3u = http://服务器IP:2000/iptv.m3u
external-m3u-update-interval = 3600
```

> rtp2httpd 所在设备需要安装 `curl`、`uclient-fetch` 或 `wget` 之一，并能访问本项目的 M3U 地址。

注意事项：

- iframe 被 rtp2httpd 的 `X-Frame-Options` 或浏览器策略拦截时，使用弹窗右上角“新窗口打开”
- 播放器依赖浏览器原生解码，E-AC3、HEVC 等编码可能无音频或黑屏；要全兼容需要转码
- 外网 HTTPS 页面不能内嵌 HTTP 播放器，需要给 rtp2httpd 配置 HTTPS 反向代理；外网访问时 `BOFANG_SERVER` 也必须可达
- 如果 rtp2httpd 启用了 `r2h-token`，需要自行把 token 加到播放器地址上

> 页面文案和样式可在 `iptv.py` 的 `DASHBOARD_TEMPLATE`、`INDEX_TEMPLATE`（播放列表管理页）、`PLAYLISTS_TEMPLATE`、`CHANNELS_TEMPLATE`、`LOGO_TEMPLATE` 中调整；修改后重新运行一次任务即可生效。

## 管理接口

`admin.py` 是容器内的轻量管理服务，只监听 `127.0.0.1:8091`，由 lighttpd 通过 `/api/` 反向代理，不额外暴露端口。

| 接口 | 说明 |
|------|------|
| `GET /api/status` | 任务状态、最近更新时间、文件列表、磁盘空间 |
| `GET /api/config` | 只读配置，敏感字段打码 |
| `GET /api/logs?lines=200` | 最近日志（需要 `ADMIN_TOKEN`） |
| `POST /api/refresh` | 立即执行一次频道和 Logo 更新（需要 `ADMIN_TOKEN`） |

`ADMIN_TOKEN` 在 `.env` 中设置；留空时刷新和日志接口会拒绝请求。手动刷新和 `starttask.py` 使用同一组 `/tmp/heiptv-*.lock` 文件锁，避免定时任务和手动刷新同时运行。

## 抓包方法

### 步骤

1. **安装 Wireshark**：从 [官网](https://www.wireshark.org/) 下载安装，具体使用方法请自行搜索学习
2. **开始抓包**：打开 Wireshark，选择正确的网卡开始捕获
3. **过滤 HTTP 流**：在显示过滤器中输入 `http`
4. **定位鉴权数据**：在分组详情中搜索 `igmp`，找到包含 IGMP 关键字的 HTTP 记录，右键选择 **追踪 HTTP 流**
5. **导出数据**：将追踪到的 HTTP 流另存为 `.txt` 文件（如 `capture.txt`）
6. **提取参数**：运行 `python3 extract_auth.py capture.txt` 自动生成 `.env` 文件
7. **修改配置**：编辑生成的 `.env` 文件，将内网/外网服务器地址改为你的实际地址

### 抓包截图示例

> 截图仅供参考，请以实际抓包环境为准。

**过滤 HTTP 流：**

![Wireshark 过滤 HTTP](docs/wireshark-filter.png)

**追踪 HTTP 流：**

![追踪 HTTP 流](docs/wireshark-follow.png)

## 定时任务

- `iptv.py`：每天 01:00、13:00 执行
- `getlogo.py`：每天 01:01、13:01 执行

## 常用命令

```bash
# 查看日志
docker compose logs -f

# 重启服务
docker compose restart

# 重新构建
docker compose build && docker compose up -d

# 手动重新生成页面和播放列表
docker compose exec heiptv python3 /app/config/iptv.py

# 停止服务
docker compose down
```

## 原生部署（无 Docker）

项目也支持不使用 Docker，直接用 **systemd + Python venv + lighttpd** 运行。完整说明、迁移和回滚步骤见 [deploy/native/README.md](deploy/native/README.md)。

```bash
cd /opt/heiptv
sudo bash deploy/native/install.sh
```

安装后编辑 `/opt/heiptv/config/.env`，确认 `WEB_PATH`、`LOGO_PATH` 和 `ADMIN_TOKEN`，再执行首次抓取：

```bash
sudo systemctl start heiptv-iptv.service
sudo systemctl start heiptv-logo.service
```

Docker 和原生是两套可选的部署方式，**任选其一运行**即可，不需要同时运行。切换时先停掉当前方式；Docker 文件会保留，方便回滚。

## 目录结构

```text
heiptv/
├── Dockerfile           # Docker 镜像定义
├── docker-compose.yml   # 容器编排配置
├── supervisord.conf     # 进程管理配置
├── lighttpd.conf        # Web 服务器配置
├── .env.example         # 环境变量模板
├── .gitignore           # Git 忽略规则
├── extract_auth.py      # 抓包参数提取脚本
├── iptv.py              # IPTV 频道和节目单获取
├── admin.py             # 轻量管理接口（状态/刷新/日志/配置）
├── getlogo.py           # 频道 Logo 下载
├── rtspproxy.py         # RTSP 代理服务器
├── starttask.py         # 定时任务调度器（Docker 方式）
├── deploy/native/       # 原生部署：systemd/lighttpd/安装脚本
├── config/              # 配置目录（挂载到容器 /app/config）
│   ├── .env             # 环境变量配置（需手动创建）
│   └── *.py             # 脚本副本
├── output/              # 输出目录（挂载到容器 /app/output）
│   └── lighttpd/root/
│       ├── index.html   # 我的频道首页
│       ├── sources.html # 播放列表管理页
│       ├── playlists.html # M3U 文本预览页
│       ├── status.json  # 管理状态快照
│       ├── channels/    # 频道列表页（兼容页）
│       ├── logo/        # Logo 预览页和图标
│       ├── LanLive.m3u  # 内网直播（组播转单播）
│       ├── iptv.m3u     # 组播源
│       ├── NetLive.m3u  # 外网直播
│       ├── LanReplay.m3u # 内网回看（完整 catchup，兼容 rtp2httpd）
│       ├── Replay.m3u   # 普通回看（append，不兼容 rtp2httpd）
│       ├── NetReplay.m3u # 外网回看
│       ├── Ku9.m3u      # 酷9 直播+回看
│       └── PL.xml.gz    # EPG 节目单（同时生成 PL.xml）
└── docs/                # 文档截图
```

## 环境变量说明

| 变量 | 说明 |
|------|------|
| `IPTV_SERVER` | IPTV 服务器地址（自动提取） |
| `RTSP_SERVER_IP` | RTSP 服务器 IP |
| `USER_ID` | 用户 ID（自动提取） |
| `AUTHENTICATOR` | 鉴权令牌（自动提取） |
| `USER_TOKEN` | 用户 Token（自动提取） |
| `STB_ID` | 机顶盒 ID（自动提取） |
| `MAC` | 机顶盒 MAC 地址（自动提取） |
| `STB_VERSION` | 机顶盒版本（自动提取） |
| `AREA_ID` | 区域 ID（自动提取） |
| `USER_TOKEN_SERVICE` | 服务入口 Token（自动提取） |
| `TEMP_KEY` | 临时密钥（自动提取） |
| `LAN_SERVER` | 内网服务器地址（需手动修改，页面和 M3U 使用） |
| `BOFANG_SERVER` | 组播转单播服务器 IP（需手动修改，同时用于浏览器播放器） |
| `NET_SERVER` | 外网服务器域名（需手动修改） |
| `ADMIN_TOKEN` | 管理接口令牌，刷新和日志需要；留空则禁用 |
| `WEB_PORT` | Web 服务端口，默认 2000 |
| `LIVE_PORT` | 直播端口，默认 5140（rtp2httpd 播放器同端口） |
| `FCC_ENABLED` | 为直播地址附加 FCC 快速换台参数，默认 `1` 启用 |
| `REPLAY_PORT` | 回看端口，默认 554 |

## 改进说明

本项目在原版基础上进行了以下改进：

**架构与部署**

- 配置管理：硬编码参数改为 `.env` 文件管理，便于维护
- 代码结构：使用面向对象重构，提高可维护性
- 容器化与进程管理：使用 Dockerfile + docker-compose 简化部署，supervisord 替代 shell 脚本管理进程
- 原生部署：新增 systemd + venv + lighttpd 部署方案
- 镜像优化：使用 Ubuntu 22.04 基础镜像，脚本通过 volume 挂载便于更新
- 参数提取：新增抓包参数自动提取脚本
- 错误修复：修复 IP 替换、RTSP 代理等多项 Bug，修正 `lighttps` 拼写错误为 `lighttpd`

**Web 界面**

- 我的频道首页：参考现代管理台布局，增加分组侧栏、频道卡片、订阅地址和主题切换
- 播放列表管理：M3U 文件卡片、文本预览和下载原文件
- 频道列表与 Logo 预览：支持搜索、分组筛选和缺图占位
- 浏览器播放：频道列表可直接弹窗播放 rtp2httpd 流，支持 `#频道名` 直达
- 管理接口：新增状态、立即刷新、日志和只读配置接口，使用 `ADMIN_TOKEN` 保护写操作

**播放列表与协议**

- 回看列表：`LanReplay.m3u` 内网回看（完整 catchup-source，兼容 rtp2httpd）；`Replay.m3u` 普通回看（append，不兼容 rtp2httpd）
- 酷9 播放列表：新增 `Ku9.m3u`，HTTP 直播 + 完整 RTSP catchup-source，适配局域网酷9
- FCC 快速换台：内网直播、外网直播、组播源和酷9直播地址自动附带 FCC 参数，支持华为/电信 FCC 协议
- 自定义 M3U：放在 Web 根目录的 m3u/m3u8 文件会自动进入播放列表卡片和文本预览

**稳定性**

- 并发下载：Logo 下载改为多线程并发，提升效率
- 输出稳定性：M3U、EPG 和 Web 页面改为临时文件写入后原子替换，更新期间不会读到半截文件
- 缓存优化：播放列表和节目单使用 no-cache，Logo 图片允许缓存一天
- 任务锁：手动刷新和定时任务共用文件锁，避免同时抓取频道和下载 Logo

## 免责声明

> 由于本人没有 RTSP 代理的需求，关于 `rtspproxy.py` 的部分仅供参考，需自行研究适配。

## 参考与致谢

- 原始项目来自恩山论坛：[不要浪费家里免费的IPTV线路，回看真的很简单](https://www.right.com.cn/forum/thread-8438394-1-1.html)
- 原 Docker 镜像：`xinjiawei1/heiptv:4.1.38`
- 组播转单播方案：[rtp2httpd](https://github.com/stackia/rtp2httpd)
- 感谢原作者的辛勤开发和无私分享

## License

MIT
