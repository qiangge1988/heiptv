# HEIPTV - 河北联通 IPTV 工具

将河北联通 IPTV 的频道列表、节目单（EPG）、台标转换为局域网可用的 Web 服务与多种订阅地址，支持组播转单播、回看、FCC 快速换台、FongMi / TVBox / 酷9 / rtp2httpd 播放器，以及 **飞牛 fnOS 应用（FPK）**。

> 本项目基于恩山论坛帖子 [不要浪费家里免费的IPTV线路，回看真的很简单](https://www.right.com.cn/forum/thread-8438394-1-1.html) 中的 IPTV 获取器项目修改而来。
>
> 本分支（`heiptv-fn`）参考 [justinguo7777/jsydiptv](https://github.com/justinguo7777/jsydiptv)（MIT）的思路做了架构改造：单一 Python 服务、三套分组方案（默认 / 智能 / 自定义）、多播放器订阅与新版观看/订阅/设置页面。仅在河北联通 IPTV 环境下验证。

## 架构

整个 Web 层只有一个 Python 进程（`server.py`，默认端口 **18123**，参考 jsydiptv）：

- **静态服务**：`/ui/*` 新前端、旧页面（`sources.html`、`playlists.html`、`channels/`、`logo/`）、M3U / EPG / JSON 文件；
- **JSON API**：`/api/status`、`/api/channels`、`/api/programs`、`/api/layout`、`/api/subscriptions` 等；
- **进程内调度**：按 `UPDATE_TIMES`（默认每天 01:00 / 13:00）执行 `iptv.py`，每次更新后 1 分钟执行 `getlogo.py`；时间可在「设置 → 参数设置」修改；
- **FongMi 按天节目单**：`/epg/<频道ID>/<YYYY-MM-DD>.json`。

不再需要 lighttpd、supervisord、admin.py、starttask.py。播放仍由局域网内的 [rtp2httpd](https://github.com/stackia/rtp2httpd) 承担（组播转单播、RTSP 回看、FCC），本服务只做抓取、生成、页面与管理接口。

## 功能特性

- **频道与 8 天节目单**：鉴权拉取河北联通频道与节目单，生成 `PL.xml` / `PL.xml.gz`
- **三套分组方案并存**
  - 默认：沿用现有 `get_group_title()`（台号 + 名称）规则，旧文件与旧地址不变
  - 智能：按内容分类，4K 置顶；央视 / 卫视 / 河北 / 地方 / 影视 / 少儿 / 体育 / 生活纪录 / 音乐戏曲 / 购物 / 其他
  - 自定义：`config/layout.json`，支持规则、手动归组（可多组）、隐藏、组内/组排序、重新编号
- **统一订阅产物**
  - 智能 / 自定义：`Smart.m3u`、`SmartLive.m3u`、`SmartReplay.m3u`、`Mine.m3u`、`MineLive.m3u`、`MineReplay.m3u`
  - 聚合配置：`fongmi.json`、`tvbox.json`
  - 节目单：`PL.xml.gz`、FongMi 按天 `epg/{频道ID}/{YYYY-MM-DD}.json`、`programs.json`
  - 旧产物全部保留：`Ku9.m3u`、`LanLive.m3u`、`LanReplay.m3u`、`Replay.m3u`、`NetLive.m3u`、`NetReplay.m3u`、`iptv.m3u`
- **新版 Web 界面（`/`）**
  - 观看：三套方案切换、搜索、收藏 / 最近 / 可回看 / 4K 筛选、当前/下一节目、节目单、rtp2httpd 播放器弹窗
  - 订阅：按分组方案 / 按播放器两种视图，复制地址、预览文本、下载
  - 设置：任务状态、管理令牌、日志、**参数设置（页面直接修改 `.env` 并立即生效）**、自定义分组编辑器（改名/新建/删除/上下移、勾选归组、恢复自动、隐藏、组内拖动排序、预览、校验、保存并应用）
- **可靠发布**：快照与渲染分离；暂存 → 校验 → 备份 → 原子替换；节目单条数异常减少时中止生成保留旧文件；已有 `layout.json` 无效时不覆盖
- **部署**：Docker Compose、systemd 原生、飞牛 fnOS FPK 三种方式

## 播放页说明

新版观看页只借鉴 jsydiptv 的**页面交互**（频道卡片、节目单、收藏/最近、上一台/下一台等），播放内核继续使用 rtp2httpd 自带 `/player`（iframe 弹窗，保留“新窗口打开”兜底）：

- 直播源是 `rtp://` 组播、回看是 `rtsp://`，浏览器无法直接播放；rtp2httpd 输出的是 HTTP MPEG-TS，不是 HLS，因此不使用 jsydiptv 的 hls.js + `/stream` 代理方案
- 节目单里已播节目会标记“播放器回看”，实际回看请在 rtp2httpd 播放器内的节目单选择
- iframe 被 `X-Frame-Options` 或外网 HTTPS 页面拦截时，使用弹窗右上角“新窗口打开”

## 快速开始（Docker）

### 1. 克隆项目

```bash
git clone -b heiptv-fn https://github.com/qiangge1988/heiptv.git
cd heiptv
```

### 2. 获取鉴权参数

使用 Wireshark 抓包（参考原项目说明），然后：

```bash
python3 extract_auth.py capture.txt
mkdir -p config output logs
cp capture.env config/.env
```

编辑 `config/.env`，至少确认：

```env
LAN_SERVER=部署本项目的服务器IP
BOFANG_SERVER=rtp2httpd 所在服务器IP（组播转单播 + 浏览器播放器）
NET_SERVER=你的外网域名（可留空）
WEB_PORT=18123
ADMIN_TOKEN=设置一个管理令牌
```

### 3. 复制脚本到 config 目录

```bash
cp iptv.py getlogo.py server.py grouping.py subscriptions.py heiptv_env.py extract_auth.py rtspproxy.py config/
```

> Docker 镜像已把新前端打包在 `/app/www`，无需复制 `web/`。`config/` 挂载到容器 `/app/config`，`output/` 为产物目录。

### 4. 启动

```bash
docker compose up -d
```

`docker-compose.yml` 默认映射 `18123:18123`，必须与 `config/.env` 的 `WEB_PORT` 一致；如修改端口，请同时修改 compose 的 ports 和 `.env`。

### 5. 访问

| 地址 | 说明 |
|------|------|
| `http://服务器IP:18123/` | 新版观看页（`#watch`） |
| `http://服务器IP:18123/#subscriptions` | 订阅中心 |
| `http://服务器IP:18123/#settings` | 设置 / 自定义分组 |
| `http://服务器IP:18123/sources.html` | 旧版播放列表管理页（保留） |
| `http://服务器IP:18123/playlists.html` | 旧版 M3U 文本预览页（保留） |
| `http://服务器IP:18123/channels/` | 旧版频道列表页（保留） |
| `http://服务器IP:18123/logo/` | 旧版 Logo 预览页（保留） |
| `http://BOFANG_SERVER:5140/player` | rtp2httpd 内置播放器 |

首次启动且没有频道快照时会自动抓取一次；之后每天定时更新，也可在设置页点“立即刷新”（需要 `ADMIN_TOKEN`）。

## 飞牛 fnOS 应用（FPK）

`fpk/` 是飞牛 fnOS 原生应用包结构（参照 jsydiptv），`tools/build_fpk.sh` 负责打包：

```bash
bash tools/build_fpk.sh
# 产物：dist/heiptv-<version>.fpk
```

打包说明：

- 运行时只需要系统 `python3`（3.8+）；`requests`、`python-dotenv` 会被 `pip install --target` 打进 `app/server/vendor/`（需要构建机可联网或通过 `FPK_VENDOR_DIR` 复用已有 vendor 目录）
- 在飞牛应用中心选择“手动安装” `.fpk`，安装向导填写服务端口（默认 18123）
- 安装后编辑应用配置目录（fnOS 注入的 `TRIM_PKGETC`）下的 `.env` 填写抓包参数（安装时会自动生成 `.env` 模板）；服务日志在 `TRIM_PKGVAR/logs/`，可在网页设置页查看
- 应用启动时由 `cmd/main` 启动单个 `server.py` 进程（`HEIPTV_CONFIG_DIR=TRIM_PKGETC`、`WEB_PATH=TRIM_PKGVAR/output/` 等由启动脚本注入）；播放仍由局域网内的 rtp2httpd 负责
- 需 fnOS 1.1.3100 或更新版本；FPK 的安装向导、桌面入口、升级/卸载需在真机验证
- 不支持 `rtspproxy.py`（监听 554 需要特权）；如需要请在外部单独部署

### GitHub Actions 自动构建

`.github/workflows/build-fpk.yml` 会在以下时机自动跑单元测试并打包 FPK：

- 推送到 `heiptv-fn` / `main` 分支，或向它们提交 PR，或手动触发 workflow
- 每次运行都会在 Actions 的 Artifacts 里上传 `heiptv-fpk`（含 `.fpk` 与 `SHA256SUMS.txt`）
- 推送 `v*` 标签（例如 `v1.2.3`）时，会自动创建 GitHub Release 并附上 FPK 和校验文件；标签版本必须与 `fpk/manifest` 的 `version=` 一致

发布新版本流程：修改 `fpk/manifest` 的 `version` → 提交并推送 → `git tag vX.Y.Z && git push origin vX.Y.Z`。

## 订阅产物

| 文件 | 说明 |
|------|------|
| `Ku9.m3u` | 默认分组：HTTP 直播（rtp2httpd）+ RTSP `catchup-source`，通用 / 酷9 / FongMi / DIYP |
| `Smart.m3u` | 智能分组：同上 |
| `Mine.m3u` | 自定义分组：同上 |
| `SmartLive.m3u` / `MineLive.m3u` | 纯直播（HTTP `/udp/` + FCC） |
| `SmartReplay.m3u` / `MineReplay.m3u` | rtp2httpd 回看清单（RTSP 主地址 + catchup-source，供 `external-m3u`） |
| `Smart_kodi.m3u` / `Mine_kodi.m3u` | Kodi 占位符（`${start:YmdHMS}`）清单，**阶段 2b，实机验证后补**；当前 `FPK`/服务不生成 |
| `fongmi.json` | FongMi 配置：默认 / 智能 / 自定义三套直播 + 按天 EPG 模板 |
| `tvbox.json` | TVBox / 影视仓配置：三套直播 + `PL.xml.gz` |
| `epg/{频道ID}/{YYYY-MM-DD}.json` | FongMi 按天节目单（无节目时返回空 `epg_data`） |
| `PL.xml` / `PL.xml.gz` | XMLTV 节目单 |
| `channels.json` / `programs.json` | 供前端 API 与外部工具使用的频道清单 / 节目数据 |

**回看占位符**：

- AP 通用：`${(b)yyyyMMddHHmmss}` / `${(e)yyyyMMddHHmmss}`（现有 Ku9 / LanReplay 已验证）
- 回看地址规则：`rtsp://...?...&playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}`（通过 rtp2httpd 或播放器处理）

**FCC**：`iptv.m3u`、`LanLive.m3u`、`NetLive.m3u`、`Ku9.m3u` 以及新增的直播 / 通用清单自动附带 FCC 参数；端口 8027 自动加 `fcc-type=huawei`；`FCC_ENABLED=0` 可关闭。

**外网版本**（`NetLive.m3u` / `NetReplay.m3u`）继续保留默认分组，新方案暂不额外生成外网文件。

## 页面修改参数（设置 → 参数设置）

不需要 SSH 编辑 `.env`，可在网页「设置 → 参数设置」直接修改并保存：

- **可修改项**：`LAN_SERVER`、`BOFANG_SERVER`、`NET_SERVER`、`LIVE_PORT`、`REPLAY_PORT`、`RTSP_SERVER_IP`、`FCC_ENABLED`、`UPDATE_TIMES`（每天自动更新时间，多个用逗号分隔，如 `01:00,13:00`；Logo 自动延后 1 分钟），以及河北联通鉴权参数（`IPTV_SERVER`、`USER_ID`、`AUTHENTICATOR`、`USER_TOKEN`、`STB_ID`、`MAC`、`STB_VERSION`、`AREA_ID`、`USER_TOKEN_SERVICE`、`TEMP_KEY`、`STB_ID_SHORT`）和 `ADMIN_TOKEN`
- **保存位置**：配置目录的 `.env`（Docker：`config/.env`；原生：`/opt/heiptv/config/.env`；FPK：`TRIM_PKGETC/.env`）。保留原有注释与其他键，原子写回
- **立即生效**：保存后更新当前进程环境，抓取子进程、订阅地址、API 与设置在下次请求/刷新时使用新值，无需重启
- **敏感项**：鉴权参数和 `ADMIN_TOKEN` 只显示“已设置 / 未设置”，提交后不回显；留空表示保持原值
- **首次设置令牌**：如果当前还没有 `ADMIN_TOKEN`，可以在页面填写“管理令牌”后直接保存（首次保存以此作为管理令牌）；保存后页面自动把它记为当前会话令牌，之后所有写操作都需要该令牌
- **不支持在页面修改的系统项**：`WEB_PORT`、`WEB_PATH`、`LOGO_PATH`、`HEIPTV_*`、`RTSP_PROXY_*`。`WEB_PORT` 修改需直接编辑 `.env`（Docker 还要同步 `docker-compose.yml` 端口映射）并重启服务
- 校验：端口为 1–65535 整数；`FCC_ENABLED` 归一为 `1` / `0`；值不允许包含空白、引号、反斜杠或 `#`；`LAN_SERVER` 与 `BOFANG_SERVER` 不能为空

## 自定义分组（layout.json）

- 文件位置：配置目录（Docker 为 `config/layout.json`，原生部署为 `/opt/heiptv/config/layout.json`，FPK 为 `TRIM_PKGETC/layout.json`）
- 首次运行自动按“默认分组”生成种子，之后永不覆盖；已有文件无效时不会自动覆盖，渲染会退回种子并提示
- 界面编辑（设置页）只做：分组改名 / 新建 / 删除 / 上下移、频道勾选归组（可多选）/ 恢复自动 / 隐藏、组内排序、预览校验、保存并应用；保存后立即重渲染 `Mine*.m3u`（不重新抓取上游）
- 高级规则可直接编辑 `layout.json`（保存后重新运行/触发更新）：

```json
{
  "version": 1,
  "seeded_from": "default",
  "groups": [
    {
      "id": "g1",
      "title": "央视",
      "multi": false,
      "rules": [{ "type": "default_group", "value": "央视台" }],
      "order": ["1", "5"]
    }
  ],
  "placements": { "30": [], "1": ["g1"] },
  "hide": [],
  "order": [],
  "renumber": false
}
```

规则类型（`groups[].rules`、`hide`、`order`）：

| type | 字段 | 说明 |
|------|------|------|
| `channel` | `id` | 指定频道（`UserChannelID`） |
| `default_group` | `value` | 属于默认分组的频道（如 `央视台`、`全国卫视`） |
| `match` | `field`（`name` / `num`）、`op`（`contains` / `equals` / `regex`）、`value` | 按频道名或台号匹配 |
| `flag` | `flag`（`has_catchup` / `has_fcc` / `name_4k`） | 按能力或名称标记匹配 |

语义：

- 自动规则只把频道放进**第一个命中**的分组；`groups[].multi=true` 的组会额外收录后续命中；
- `placements` 显式指定覆盖自动规则；值为空数组 `[]` 表示隐藏该频道；
- `hide` 规则命中的频道隐藏（显式 `placements` 优先）；
- 未命中任何分组的频道落末尾“其他”（`id: :other`）；
- `groups[].order` 是组内手动顺序；`order` 顶层为按规则置顶排序；`renumber=true` 时 `tvg-chno` 按输出顺序重排（`tvg-id` 不变）；
- 限制：最多 50 组、标题 ≤ 24 字、规则 ≤ 500 条、频道引用 ≤ 4096 项、文件 ≤ 256 KB；分组 id 仅限字母数字下划线短横线；
- 校验失败时拒绝保存并返回具体错误。

对自定义分组的改动如需**批量导入/恢复**，可直接编辑 `config/layout.json` 后在设置页点“校验并查看预览”或再次更新。

## 管理接口（`server.py`，同源 `/api/`）

写操作（POST）需要请求头 `X-Admin-Token: <ADMIN_TOKEN>` 或 `Authorization: Bearer <ADMIN_TOKEN>`；`ADMIN_TOKEN` 为空时写接口、日志接口拒绝请求。

| 方法 | 路径 | 鉴权 | 说明 |
|------|------|------|------|
| GET | `/api/status` | 无 | 任务状态、最近更新时间、快照/文件、渲染校验结果、调度状态 |
| GET | `/api/config` | 无 | 当前配置（敏感项只返回“已设置 / 未设置”）及可编辑字段/非敏感值 |
| POST | `/api/config` | 需要（或首次无令牌时同时提交 `ADMIN_TOKEN`） | 校验并写入 `.env` 可编辑参数，保存后热生效；敏感项留空保持原值 |
| GET | `/api/logs?lines=200` | 需要 | 频道任务、Logo 任务、服务日志、手动刷新日志（已脱敏） |
| POST | `/api/refresh` | 需要 | 立即执行 `iptv.py` + `getlogo.py`（异步，文件锁防并发） |
| GET | `/api/channels?scheme=default\|smart\|mine` | 无 | 频道列表：分组、Logo、当前/下一节目、回看/FCC/4K 标记、直播地址 |
| GET | `/api/programs?id=<频道ID>&date=YYYY-MM-DD` | 无 | 某频道某日节目单 |
| GET | `/api/layout` | 无 | 读取 `layout.json`、默认种子与当前方案预览 |
| POST | `/api/layout` | 需要 | 校验并保存 `layout.json`，随后离线重渲染 `Mine*.m3u`；`?preview=1` 只校验/预览不落盘 |
| GET | `/api/subscriptions` | 无 | 订阅产物清单：按分组方案 / 按播放器两种视图的地址、大小、更新时间 |

节点端（FongMi）：`GET /epg/<频道ID>/<YYYY-MM-DD>.json`，无数据返回 `{"date":"...","epg_data":[]}`，不返回 404。

## 环境变量

| 变量 | 说明 |
|------|------|
| `IPTV_SERVER` | IPTV 服务器地址（抓包提取） |
| `RTSP_SERVER_IP` | RTSP 服务器 IP |
| `USER_ID` / `AUTHENTICATOR` / `USER_TOKEN` / `STB_ID` / `MAC` / `STB_VERSION` / `AREA_ID` | 鉴权参数（抓包提取） |
| `USER_TOKEN_SERVICE` / `TEMP_KEY` / `STB_ID_SHORT` | 服务入口参数（抓包提取） |
| `LAN_SERVER` | 内网服务器地址（页面和 M3U 使用） |
| `BOFANG_SERVER` | rtp2httpd 服务器 IP（组播转单播 + 浏览器播放器） |
| `NET_SERVER` | 外网服务器域名（旧外网清单使用） |
| `WEB_PORT` | 服务监听与公开端口，**默认 18123** |
| `LIVE_PORT` | rtp2httpd 直播端口，默认 5140 |
| `REPLAY_PORT` | 回看端口，默认 554 |
| `FCC_ENABLED` | 是否附加 FCC 快速换台参数，默认 `1` |
| `ADMIN_TOKEN` | 管理令牌，刷新/日志/分组保存需要；留空禁用写操作 |
| `WEB_PATH` | 输出 / Web 根目录（默认 `/app/output/`，直接就是 output 目录） |
| `UPDATE_TIMES` | 每天自动更新时间，`HH:MM` 用英文逗号分隔，默认 `01:00,13:00`；Logo 在每次后 1 分钟执行 |
| `LOGO_PATH` | Logo 目录（默认 `WEB_PATH/logo/`，即 `output/logo/`） |
| `HEIPTV_SCHEDULE_ENABLED` | 是否启用进程内定时任务（默认启用；FPK 由应用配置开关） |
| `HEIPTV_INITIAL_REFRESH` | 启动时刷新策略：`auto`（无快照才抓，默认）/ `always` / `0` |

> 修改 `.env` 后需要重启服务（`docker compose restart` 或 `systemctl restart heiptv-server` / 在应用中心重启），因为 `load_dotenv` 不会覆盖已加载的进程环境。

## 原生部署（systemd，无 Docker）

```bash
cd /opt/heiptv
sudo bash deploy/native/install.sh
```

安装脚本会：创建 venv（`requests`、`python-dotenv`）、复制脚本与 `web/` 到 `config/` 与 `config/www/`、生成并启用单一 `heiptv-server.service`、清理旧版 lighttpd/admin/timer 服务。详细迁移与回滚见 [deploy/native/README.md](deploy/native/README.md)。

## 飞牛应用包（FPK）开发

```bash
# 从仓库根目录打包（需 python3 + pip；可联网或设置 FPK_VENDOR_DIR 复用依赖）
bash tools/build_fpk.sh
```

产物 `dist/heiptv-<version>.fpk`；版本号取自 `fpk/manifest`。`fpk/` 目录包含：

```text
fpk/
├── manifest             # appname=heiptv, service_port=18123
├── ICON.PNG / ICON_256.PNG
├── cmd/                 # main（启停/状态）、install_*/upgrade_*/uninstall_*、config_init/config_callback
├── config/              # privilege（以 heiptv 应用用户运行）、resource
├── wizard/              # install（只填端口）、config（端口 + 调度开关）
└── ui/                  # 桌面入口配置与图标
```

`cmd/main` 从 `$TRIM_PKGETC/config.json` 读取端口与调度开关，启动单个 `server.py`，并把 `HEIPTV_*`、`WEB_PATH`、`PYTHONPATH(=TRIM_APPDEST/server/vendor)` 注入进程；`cmd/config_callback` 写入 `config.json`。FPK 运行期不依赖系统 pip 包，前端在 `$TRIM_APPDEST/www`。

## 目录结构

```text
heiptv/
├── server.py            # 单一 HTTP 服务：静态 + /api + 调度（默认 18123）
├── iptv.py              # 抓取频道/节目单，生成旧产物与新订阅
├── grouping.py          # 分组引擎：default / smart / mine，layout 校验与种子
├── subscriptions.py     # 统一订阅生成、按天 EPG、暂存校验发布与备份
├── heiptv_env.py        # 路径解析（Docker / systemd / fnOS TRIM_*）
├── getlogo.py           # 频道 Logo 下载
├── rtspproxy.py         # 可选 RTSP 代理（默认不启动）
├── extract_auth.py      # 抓包参数提取
├── web/                 # 新前端：index.html / app.css / app.js
├── fpk/                 # 飞牛 fnOS 应用包源文件
├── tools/build_fpk.sh   # FPK 打包脚本
├── tests/               # 分组 / 订阅 / 服务端单元测试
├── deploy/native/       # systemd 原生部署（install.sh、unit 模板）
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── docs/                # 方案文档与旧截图
```

输出目录直接作为 Web 根目录（不再有 `lighttpd/root` 子目录）：Docker 为 `/app/output/`，原生为 `/opt/heiptv/output/`，FPK 为 `TRIM_PKGVAR/output/`。产物目录结构：

```text
output/
├── index.html（旧首页，服务拦截 / 时返回新前端；旧页面仍保留）
├── sources.html / playlists.html / channels/ / logo/
├── LanLive.m3u / LanReplay.m3u / Replay.m3u / Ku9.m3u / NetLive.m3u / NetReplay.m3u / iptv.m3u
├── Smart.m3u / SmartLive.m3u / SmartReplay.m3u
├── Mine.m3u / MineLive.m3u / MineReplay.m3u
├── fongmi.json / tvbox.json / channels.json / programs.json
├── PL.xml / PL.xml.gz
├── epg/{频道ID}/{YYYY-MM-DD}.json
├── status.json
├── .cache/snapshot.json        # 频道/节目快照与渲染状态（隐藏目录，静态路由拒绝访问）
├── .staging/                    # 发布暂存
└── .backup/                     # 最近 3 次备份
```

> 升级旧配置时：把 `.env` 的 `WEB_PATH` 改为 `.../output/`、`LOGO_PATH` 改为 `.../output/logo/`；原生安装脚本会自动把 `output/lighttpd/root` 下的产物迁移到 `output/` 并改写 `.env`。

## 定时任务

- 频道 / 节目单：按 `UPDATE_TIMES` 执行，默认每天 **01:00**、**13:00**
- Logo：在每个更新时间后 **1 分钟**执行（默认 01:01 / 13:01）
- 修改方式：网页「设置 → 参数设置 → 自动更新时间 UPDATE_TIMES」保存后立即生效；或改 `.env` 后重启
- 首次启动且 `snapshot.json` 不存在时自动抓取一次（设置 `HEIPTV_INITIAL_REFRESH=0` 关闭）
- 文件锁：`/tmp/heiptv-iptv.lock`、`/tmp/heiptv-logo.lock`（与手动刷新共用）

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖：智能 / 默认 / 自定义分组与 layout 校验、快照构建、订阅产物与发布备份、校验失败保留旧文件、HTTP API / 静态服务 / 受保护写接口 / 按天 EPG。

## 常见问题

- **端口不对 / 页面打不开**：确认 `.env` 的 `WEB_PORT` 与 `docker-compose.yml` 的 `ports` 一致（默认 18123）；原生部署通过 `install.sh` 读取 `.env` 并启动 `heiptv-server`。
- **`/api/refresh` 403 / 保存分组 403**：先设置 `ADMIN_TOKEN`，在设置页填写管理令牌（只保存在当前浏览器会话）。
- **新订阅或自定义分组未生效**：播放器有订阅缓存，在播放器中手动刷新订阅；rtp2httpd 的 `external-m3u-update-interval` 控制刷新间隔。
- **rtp2httpd 回看**：`external-m3u` 指向 `LanReplay.m3u` / `SmartReplay.m3u` / `MineReplay.m3u`；回看入口在播放器节目单里。
- **FongMi / TVBox 配置地址**：`http://LAN_SERVER:18123/fongmi.json` / `tvbox.json`；FongMi 节目单使用 `/epg/{id}/{date}.json`。
- **旧页面是否还会保留**：`sources.html`、`playlists.html`、`channels/`、`logo/` 仍由 `iptv.py` 生成并可直接访问，后续视效果决定去留。
- **飞牛应用 `.env` 在哪**：应用配置目录（fnOS 的 `TRIM_PKGETC`）下的 `.env`；安装后首次生成模板，用 SSH/文件管理编辑后重启应用。

## 致谢与许可

- 原 IPTV 获取器项目源自恩山论坛，本仓库基于 `qiangge1988/heiptv` 及其上游 `xinjiawei1/heiptv` 改造
- 分组方案、订阅结构、FPK 应用结构参考 [justinguo7777/jsydiptv](https://github.com/justinguo7777/jsydiptv)（MIT License）
