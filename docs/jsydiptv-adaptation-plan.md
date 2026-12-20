# 参考 jsydiptv 的 HEIPTV 改造方案

- 状态：**阶段 1–5 已实施**（分支 `heiptv-fn`），待 fnOS 真机验收
- 日期：2026-12-20
- 实施落地：`grouping.py`（分组/layout）、`subscriptions.py`（统一订阅/校验发布/备份）、`server.py`（单一 HTTP 服务 + API + 调度，默认端口 18123）、`heiptv_env.py`（Docker/systemd/fnOS 路径）、`web/`（新前端）、`fpk/` + `tools/build_fpk.sh`（飞牛 FPK）；`admin.py`、`starttask.py`、`lighttpd.conf`、`supervisord.conf` 与旧 systemd timer 已移除；`tests/` 24 项通过；Kodi 清单仍为阶段 2b（待实机验证回看兼容）
- 后续变更（已实施）：设置页支持「参数设置」直接修改 `.env` 可编辑项（`POST /api/config`，写入 `.env` 并热生效，敏感项不回显、留空保持原值；首次无 `ADMIN_TOKEN` 时可在页面同时设置令牌）。此前方案中“`.env` 保持只读、仅 `layout.json` 可写”的约定作废；`WEB_PORT`、`WEB_PATH`、`LOGO_PATH`、`HEIPTV_*` 等系统项仍需改 `.env` 后重启。另：输出 / Web 根目录精简为直接 `output/`（不再有 `output/lighttpd/root`，`.cache/.staging/.backup` 改为 `output/` 下的隐藏子目录）；设置页新增 `UPDATE_TIMES` 自动更新时间（默认 `01:00,13:00`，Logo 延后 1 分钟），保存后立即生效。
- 分支：`heiptv-fn`（原 `feat/jsydiptv-adapt`，评审后改名）；`main` 保持不动，改造全部在本分支完成
- 参考项目：[justinguo7777/jsydiptv](https://github.com/justinguo7777/jsydiptv) v1.7.4（MIT License）
- 评审记录：2026-12-20 第一轮已确认命名、新增产物范围、编辑器范围、旧页面保留；第二轮确认 **Web 架构选方案 B（单一 Python 服务）**、**纳入飞牛 fnOS FPK 应用（阶段 5）**、**默认服务端口 18123（参考 jsydiptv）**

## 1. 背景与目标

heiptv 目前已经稳定运行「河北联通抓取 → rtp2httpd 组播/回看 → FCC 快速换台 → 静态 Web 页面」这一套链路。参考项目 jsydiptv 面向江苏移动和飞牛 fnOS，它把同一类问题做得更产品化：三套频道分组并存（智能 / 原版 / 自定义）、按播放器分发的多格式订阅、动态 JSON API + 独立前端页面、自定义分组编辑器、生成校验与回滚。

本方案的目标是**借鉴 jsydiptv 的产品与工程做法，改造 heiptv 的“频道组织 → 订阅产物 → Web 呈现”这一层**，同时保持三条底线不动：

1. 数据抓取仍是河北联通 EPG JSP 鉴权流程（`USER_ID`、`AUTHENTICATOR`、STB 参数等）；
2. 播放传输仍由 rtp2httpd 负责（IGMP 组播转单播、RTSP 回看、FCC），FCC 参数逻辑不变；
3. 现有订阅地址、旧文件名、Docker / 原生两套部署方式保持兼容，升级后旧客户不停播。

改造后希望达到的效果：

- 三套分组方案并存：**默认**（现有规则，旧文件不变）、**智能**（按内容重新分类）、**自定义**（用户自己决定分组、顺序、隐藏）；
- 订阅产物按「分组方案 × 播放器」统一生成，新增 FongMi 配置、TVBox 配置、Kodi 占位符清单、按天 EPG JSON；
- Web 界面从“iptv.py 里拼静态 HTML 模板”改为“静态前端 + JSON API”，提供观看、订阅、自定义分组三个页面；
- 保存自定义分组后可以离线快速重渲染订阅，不必重新抓取上游；
- 每次生成先校验再替换，失败时保留上一版有效文件。

## 2. 两个项目对比

| 维度 | heiptv 现状 | jsydiptv 做法 | 本方案 |
|------|-------------|---------------|--------|
| 上游 | 河北联通 EPG JSP，需鉴权 | 江苏移动 OTT 接口，免鉴权 | 保持不动 |
| 播放传输 | rtp2httpd（IGMP / RTSP / FCC） | 内置 `/stream` 代理 + hls.js | 保持不动，不引入代理和 hls.js |
| 分组 | `get_group_title()` 按台号区间 + 名称写死一套 | 智能 / 上游原版 / 自定义三套 | 默认 / 智能 / 自定义三套 |
| 自定义分组 | 无 | `layout.json`，规则 + 显式归组 + 隐藏 + 排序，带校验 | 借鉴并适配规则类型 |
| 订阅产物 | 7 个 M3U（各一个 `generate_*` 函数）+ `PL.xml(.gz)` | 按方案 × 占位符语法批量产出，含 FongMi / TVBox / Kodi / 按天 EPG | 统一为“方案 × 配置”生成器 |
| Web 形态 | `iptv.py` 里 `string.Template` 拼静态页 + lighttpd + `admin.py` 少量接口 | 单个 Python 服务：静态前端 + JSON API + 调度 + 代理 | 静态前端 + `admin.py` 扩展 API，lighttpd 继续做静态服务 |
| 播放器页面 | iframe 内嵌 rtp2httpd `/player` | 页面内 hls.js 播放、可切画质 | 继续用 rtp2httpd 播放器；新增节目单/收藏/最近/筛选 |
| 节目单 | `PL.xml(.gz)` 6 天 | XMLTV + FongMi 按天 JSON + 节目查询 API | XMLTV 不变，新增按天 JSON 与 `programs.json` |
| 生成可靠性 | 单文件原子写，无校验与回滚 | 暂存 → 校验 → 发布 → 保留旧代 | 暂存 → 校验 → 备份 → 原子替换 |
| 配置 | `.env`，页面只读 | `config.json` 页面可改 | `.env` 保持只读；仅 `layout.json` 可写 |
| 部署 | Docker Compose / systemd 原生 | 飞牛 FPK 应用包 | 不引入 FPK 打包 |

## 3. 明确不引入的部分

- **江苏移动抓取代码**：`HOSTS`、`ABILITY_BASE`、`EPG_BASE`、`assort`、`SCAN_RANGE` 自动发现、SA 鉴权等全部不适用，不移植。
- **`/stream` 媒体代理与 hls.js 网页播放**：该代理只适用于 HTTP/HLS 上游（江苏移动 CDN），heiptv 的直播源是 `rtp://` 组播（经 rtp2httpd 转 HTTP）和 `rtsp://` 回看，无法走 HLS 代理；且开放代理有安全风险。浏览器播放继续用 rtp2httpd 的 `/player`。
- **`media_probe.py` 媒体探测**：组播/RTSP 源探测成本高且依赖 rtp2httpd，4K 标记先用频道名/台号规则，不做实测分辨率探测。
- **fnOS FPK 打包、桌面图标、安装向导**。
- **可写的系统配置 UI**：`.env` 包含鉴权参数，继续只读；只开放 `layout.json` 的编辑。

## 4. 目标架构

```text
                     ┌───────────────────────── iptv.py（定时 / 手动任务）─────────────────────────┐
 河北联通 EPG ──鉴权──► 抓取频道 + 6 天节目单 ──► 标准化快照（频道 / 节目 / 时间戳）
                                                             │
                                                             ├──► 分组引擎 grouping.py
                                                             │      ├─ default：现有 get_group_title 规则
                                                             │      ├─ smart：智能内容分类
                                                             │      └─ mine：config/layout.json
                                                             │
                                                             ▼
                                                  订阅生成器（方案 × 播放器配置）
                                                             │
                                                             ▼
                      output/lighttpd/root/  ◄── 校验 → 备份 → 原子替换
                      ├─ 旧文件：LanLive / LanReplay / Replay / NetLive / NetReplay / Ku9 / iptv
                      ├─ 新文件：Smart*.m3u / Mine*.m3u / Kodi.m3u
                      ├─ fongmi.json / tvbox.json / epg/{id}/{date}.json
                      └─ channels.json / programs.json（供 API，不含鉴权参数）
                                                             ▲
  浏览器 ──► lighttpd ──静态──► web 前端（观看 / 订阅 / 设置）
                      └─/api/──► admin.py（状态、频道/节目查询、分组预览与保存、立即刷新、日志）
                                                             │
  播放器 ──► rtp2httpd（不变）──► IGMP 组播 / RTSP 回看 / FCC
```

## 5. 详细设计

### 5.1 分组方案

三套方案用统一标识：`default`、`smart`、`mine`。

**default（默认）**：完全沿用现有 `get_group_title()`（台号区间 + 名称修正），现有 7 个 M3U 文件继续使用这套分组，输出内容保持不变。这是“向后兼容基线”。

**smart（智能）**：参考 jsydiptv `GROUP_ORDER` 的内容分类，口径改为河北联通。每个频道只归入一个组，顺序固定，4K 置顶：

| 顺序 | 分组 | 判定依据（初稿，阶段 1 按真实频道清单校准） |
|------|------|----------------------------------------------|
| 1 | 超高清4K | 名称含 `4K` / `超高清` / `UHD`，或默认分组 = `超高清4K` |
| 2 | 央视 | 名称匹配 `CCTV` / `央视` / `中央`，或默认分组 = `央视台` |
| 3 | 卫视 | 默认分组 = `全国卫视`，或名称以 `卫视` 结尾 |
| 4 | 河北 | 默认分组 = `河北省台` |
| 5 | 地方 | 默认分组 = `河北市级台` / `县级台` |
| 6 | 影视 | 名称含 影视 / 剧场 / 电影 / 电视剧 等 |
| 7 | 少儿 | 名称含 少儿 / 卡通 / 动画 / 优漫 / 卡酷 等 |
| 8 | 体育 | 名称含 体育 / 足球 / 篮球 / 竞技 等 |
| 9 | 生活纪录 | 名称含 纪实 / 纪录 / 生活 / 健康 / 科教 / 农业 等 |
| 10 | 音乐戏曲 | 名称含 音乐 / 戏曲 / 梨园 / 广播 等 |
| 11 | 购物 | 默认分组 = `购物台`，或名称含 购物 / 优购物 / 家有 等 |
| 12 | 其他 | 以上都未命中（含慢直播、香港台、数字节目等，后续可按需从“其他”拆出） |

实现方式：分类规则集中在 `grouping.py` 的常量表里（名称正则 → 分组、默认分组 → 分组），便于对照真实频道表调整；不写死在模板或生成函数中。

**mine（自定义）**：配置目录新增 `layout.json`（与 `.env` 同级，不对外可访问）。Schema 借鉴 jsydiptv 并适配 heiptv：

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
      "order": []
    },
    {
      "id": "g2",
      "title": "我的收藏台",
      "rules": [{ "type": "match", "field": "name", "op": "contains", "value": "CCTV-5" }]
    }
  ],
  "placements": { "5": ["g2"] },
  "hide": [],
  "order": [],
  "renumber": false
}
```

规则类型（相对 jsydiptv 的调整）：

| type | 字段 | 说明 |
|------|------|------|
| `channel` | `id`（`UserChannelID`） | 指定某个频道 |
| `default_group` | `value`（现有默认分组名） | 替代 jsydiptv 的 `orig_group`：属于当前默认分组 X 的频道。运营商调整台号导致默认分组变化时，规则自动跟随 |
| `match` | `field`: `name` / `num`；`op`: `contains` / `equals` / `regex`；`value` | 按频道名或台号匹配 |
| `flag` | `flag`: `has_catchup` / `has_fcc` / `name_4k` | 按能力或名称标记匹配 |

语义与优先级：

1. `groups[].rules` 自动归组；`placements[频道号] = [组 id, ...]` 显式覆盖自动归组，允许一个频道进入多个组；
2. `hide` 中的规则命中的频道不输出；
3. 组内 `order` 数组用于手动排序（置顶的频道在前，其余按台号）；组顺序即 `groups` 数组顺序；
4. 未命中任何规则的频道归入末尾只读分组 `其他`（id `:other`），不可编辑、不可隐藏整组；
5. `renumber=false` 时 `tvg-id` / `tvg-chno` 继续用 `UserChannelID`；设为 `true` 时按输出顺序重排 `tvg-chno`（`tvg-id` 不变）；
6. 校验与上限参照 jsydiptv：最多 50 个组、标题 ≤ 24 字、规则 ≤ 500 条、频道引用 ≤ 4096 项、`layout.json` ≤ 256 KB；`id` 仅字母数字下划线短横线；正则必须可编译；`placements` 只能引用已存在组或 `:other`；
7. 首次运行（没有 `layout.json`）时自动用默认分组生成种子文件，之后永不覆盖；编辑器提供“恢复默认种子”。

### 5.2 订阅产物设计

两个维度：**分组方案**（default / smart / mine）× **播放器配置**（占位符语法、主地址类型）。回看占位符沿用已验证的两种写法：

- AP 通用（酷9 / FongMi / APTV / DIYP / TVBox）：`${(b)yyyyMMddHHmmss}` 与 `${(e)yyyyMMddHHmmss}`（现有 `Ku9.m3u`、`LanReplay.m3u` 已是这种）；
- Kodi（pvr.iptvsimple）：`${start:YmdHMS}` 与 `${end:YmdHMS}`。

文件矩阵：

| 用途 | 默认 default（旧文件不变） | 智能 smart | 自定义 mine | 说明 |
|------|---------------------------|-----------|-------------|------|
| 通用直播+回看（AP/酷9/FongMi/DIYP） | `Ku9.m3u` | `Smart.m3u` | `Mine.m3u` | HTTP 直播（rtp2httpd `/udp/` + FCC）+ RTSP `catchup-source` |
| Kodi 专用 | `Kodi.m3u`（阶段 2b） | `Smart_kodi.m3u` | `Mine_kodi.m3u` | 与上一行相同，占位符换成 Kodi 语法；**已确认第一版先不做**，实机验证回看兼容后再补 |
| rtp2httpd 回看清单 | `LanReplay.m3u` | `SmartReplay.m3u` | `MineReplay.m3u` | RTSP 主地址 + `catchup-source`，供 rtp2httpd `external-m3u` 节目单回看 |
| rtp2httpd 纯直播清单 | `LanLive.m3u` | `SmartLive.m3u` | `MineLive.m3u` | HTTP `/udp/` + FCC，无回看 |
| 组播源 | `iptv.m3u` | — | — | 仅默认方案需要 |
| 普通 append 回看 / 外网版本 | `Replay.m3u` / `NetLive.m3u` / `NetReplay.m3u` | 暂不新增 | 暂不新增 | 需要时再用同一生成器加配置项扩展 |

说明：

- 新文件统一放 Web 根目录扁平命名（与现有习惯一致，便于手输地址）；加 `Smart` / `Mine` 前缀区分方案。
- 回看 URL 中 `playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}` 仍通过 rtp2httpd 的 `/rtsp/...` 或播放器直接处理 RTSP `catchup-source`，与现有 `Ku9.m3u` 规则完全一致。
- 频道台号顺序：`group-title` 按方案分组；组内顺序按分组规则或 `layout.order`；酷9 不认 `tvg-chno`、按 M3U 顺序排台，因此自定义排序直接体现为文件内顺序。
- 新文件地址的主机名沿用 `LAN_SERVER` / `WEB_PORT`；外网版本属于后续扩展。

**聚合配置与节目单（新增）**：

| 文件 | 内容 |
|------|------|
| `fongmi.json` | FongMi 配置：`lives` 同时列出「智能分组」`Smart.m3u`、「自定义分组」`Mine.m3u`、「默认分组」`Ku9.m3u`，`epg` 指向按天 JSON `http://LAN_SERVER:WEB_PORT/epg/{id}/{date}.json` |
| `tvbox.json` | TVBox 配置：`lives` 指向三个方案的主清单，`epg` / `epg_url` 指向 `http://LAN_SERVER:WEB_PORT/PL.xml.gz` |
| `epg/{UserChannelID}/{YYYY-MM-DD}.json` | FongMi 按天节目单：`{"date":"YYYY-MM-DD","epg_data":[{"start":"HH:MM","end":"HH:MM","title":"..."}]}`，时间按 Asia/Shanghai；查不到返回空数组而不是 404 |
| `PL.xml` / `PL.xml.gz` | 继续作为 XMLTV 主产物 |
| `channels.json` | 供前端 API：每个频道的 id、名称、台号、默认分组、logo、直播/回看可用性、FCC、是否 4K 标记（不含任何鉴权参数） |
| `programs.json` | 供前端 API 与按天 JSON 生成：按频道 id 索引的节目列表（时间戳统一用 epoch 秒，展示时转 Asia/Shanghai） |

> 关于 Kodi：评审已确认第一版只做 FongMi、TVBox 与通用 AP 清单（`Smart.m3u` / `Mine.m3u` 及上述 rtp2httpd 清单）。Kodi 的回看占位符语法与 AP 不同是确定的，但经 rtp2httpd/RTSP 做回看能否正常播放需实机验证；验证通过后再补 `Kodi*.m3u`（阶段 2b），不通则只提供直播版或放弃。

### 5.3 生成流水线与可靠性

借鉴 jsydiptv 的 `validate_generation`、原子发布、EPG 覆盖保护和旧版本保留，落地为：

1. **采集与渲染分离**：`iptv.py` 每次运行分为两步：
   - 抓取：鉴权、拉频道列表、拉节目单、补 logo（现有 `getlogo.py` 不变）；
   - 渲染：把标准化后的频道与节目写成快照 `output/.cache/snapshot.json`（位于 Web 根目录之外），再由生成器从快照生成所有方案的文件。
2. **离线重渲染**：`admin.py` 保存 `layout.json` 后只需调用渲染步骤（不访问上游），几秒内更新 `Mine*.m3u`、`fongmi.json`、`tvbox.json` 和 `channels.json`；抓取失败时也能用旧快照重新渲染。
3. **暂存与校验**：新文件先写入 `output/.staging/<时间戳>/`（与目标同盘），校验通过后再发布：
   - 核心文件存在且非空；
   - M3U 以 `#EXTM3U` 开头、`#EXTINF` 与地址行成对、频道数 > 0，且与 `channels.json` 数量一致；
   - XMLTV 与 `programs.json` 可解析，频道集合覆盖频道清单；
   - 节目条数不少于上一版的 50%（防上游偶发空数据把节目单清空）；
   - JSON 文件均可解析。
4. **备份与替换**：校验通过后，先把当前正式文件复制到 `output/.backup/<上一时间戳>/`（只保留最近 2~3 份），再逐文件 `os.replace` 原子替换；任何一步校验失败则**不动正式文件**，`status.json` 记录失败原因。
5. 继续使用现有 `/tmp/heiptv-*.lock` 文件锁，保证定时任务、手动刷新、分组保存三者串行。

### 5.4 API 设计（扩展 `admin.py`）

`admin.py` 继续只监听 `127.0.0.1:8091`，由 lighttpd 将 `/api/` 反向代理过来；同源访问，不需要放宽 CORS。写操作沿用现有 `ADMIN_TOKEN` 校验。（若第 5.7 节选方案 B，则这些路由并入单一 Python 服务，不再单独监听 8091，接口语义不变。）

| 方法 | 路径 | 鉴权 | 说明 |
|------|------|------|------|
| GET | `/api/status` | 无 | 现有接口；增加各方案文件列表、最近一次生成校验结果 |
| GET | `/api/config` | 无 | 现有只读配置，敏感字段继续打码 |
| GET | `/api/logs` | 需要 | 现有接口 |
| POST | `/api/refresh` | 需要 | 现有接口：顺序执行 `iptv.py`、`getlogo.py` |
| GET | `/api/channels?scheme=default\|smart\|mine` | 无 | 频道列表：id、名称、台号、分组、logo、回看/FCC 可用、`now`/`next` 节目、4K 标记；`mine` 返回当前 layout 计算出的结果 |
| GET | `/api/programs?id={UserChannelID}&date=YYYY-MM-DD` | 无 | 某频道某日节目单（读取 `programs.json` 并按 mtime 缓存） |
| GET | `/api/layout` | 无 | 返回 `layout.json` + 按当前频道数据计算的预览（该功能只读，与 jsydiptv 的 `/api/layout` 一致） |
| POST | `/api/layout` | 需要 | 校验并保存 `layout.json`；`?preview=1` 时只返回校验与预览结果、不落盘。保存成功后调用离线渲染更新 `Mine*` 产物 |
| GET | `/api/subscriptions` | 无 | 订阅产物清单：按分组方案、按播放器两种视角的地址、文件名、大小、更新时间 |

实现注意：读取请求体限制大小（≤ 256 KB），非法 JSON / 校验失败返回 4xx 和具体错误字段；不提供编辑 `.env` 的接口。

### 5.5 Web 界面

借鉴 jsydiptv 的信息架构（观看 / 订阅 / 设置 三个顶级页面），前端从 `iptv.py` 的 `string.Template` 中拆出为静态资源（`web/index.html`、`web/app.js`、`web/app.css`，由静态服务直接提供；lighttpd 或单进程服务取决于第 5.7 节的选择），页面数据全部走 `/api/`。

**观看页（新首页）**

- 左侧分组栏（分组数量、快速筛选）或顶部标签，支持三套方案切换（默认 / 智能 / 自定义）；自定义方案直接反映刚保存的布局；
- 频道卡片/行：Logo、台号、名称、当前节目与下一节目（来自 `/api/programs`）、4K/可回看徽标；
- 搜索、筛选（全部 / 收藏 / 最近 / 可回看 / 4K）；收藏与最近记录存浏览器 `localStorage`（同 jsydiptv，不上传服务器）；
- “播放”沿用现有 rtp2httpd `/player#频道名` iframe 弹窗，右上角保留“新窗口打开”兜底；播放页的评估见 5.6。

**订阅页**

- “按播放器”视角：FongMi、TVBox、酷9 / 通用、rtp2httpd，分别给出配置或清单地址与复制按钮（Kodi 第一版不做，见 5.2）；
- “按分组方案”视角：默认 / 智能 / 自定义三列清单卡片；
- 保留现有“预览文本、下载原文件、复制地址”能力，合并 `sources.html` 与 `playlists.html` 的职责。

**设置页**

- 任务状态、最近生成时间、校验结果、“立即刷新”、管理令牌输入（只保存在当前会话）、只读配置、最近日志；
- **自定义分组编辑器**（参考 jsydiptv，范围已确认）：
  - 分组列表：改名、新建、删除、上移/下移；
  - 全部频道列表：搜索，点击频道旁“分组”弹窗勾选一个或多个组（`placements`），支持“恢复自动”、“隐藏”；
  - 具体分组内：上移/下移（电脑端可拖动）调整 `order`；
  - 保存前可“预览”（调用 `POST /api/layout?preview=1`），保存并应用后提示对已订阅播放器手动刷新；
  - “恢复默认种子”；
  - **不做**规则编辑器：`match` / `regex` 等高级规则仍可直接手改 `config/layout.json`（见 5.1）。

**旧页面处理**：评审已确认**先全部保留**（`index.html` 首页之外的 `sources.html`、`playlists.html`、`channels/`、`logo/` 都继续生成、旧地址不跳转），等新观看 / 订阅页运行一段时间、看过实际效果后再决定是否下线或合并。

### 5.6 播放页：jsydiptv 的实现与可用性评估

**jsydiptv 是怎么做的**

- 观看页内直接放原生 `<video>`（不是 iframe），页面由三块组成：播放器卡片、频道列表、节目单 + “其他频道正在播出”。
- 它的直播源本身就是**江苏移动 CDN 的 HTTP HLS**（`.../live1/{code}/{code}/1.m3u8`），历史回看是 `.../lookback/...?...playseek=`，回看地址由 `/api/catchup?uuid=&start=&end=` 现场拼出。
- 浏览器播放两条路径：支持原生 HLS（`video.canPlayType('application/vnd.apple.mpegurl')`，Safari/iOS）时直接 `video.src`；否则动态加载本地托管（非 CDN）的 `hls.min.js`，用 MSE 播放。原生路径出错会自动回退到 hls.js。
- 跨域处理：运营商 CDN 的 m3u8 / ts 不带 `Access-Control-Allow-Origin`，前端不直连，清单和分片统一走本地 `/stream?u=<urlencoded>`：
  - Python 服务端带 `User-Agent: okhttp/3.12.0` 去上游拉流；
  - m3u8 整份读入（上限 1 MB），把子清单、切片和 `#EXT-X-KEY` / `#EXT-X-MAP` 的 `URI="..."` 改写成 `u=<URL 编码后的绝对地址>`，指回 `/stream`；
  - TS 分片按 64 KB 分块**边收边发**，透传 `Range` / `Content-Range` / `Accept-Ranges`，`Content-Type` 原样返回（错误改写会造成只出声不出画）；
  - 白名单：域名解析后的 IP 必须是 223/221/112/120/121 开头或内网段，防止成为开放代理；只接受单段 `bytes=` Range；
  - 规范缓存 30 分钟，避免反复探测。
- 规格探测 `/api/spec?u=`：服务端下载首个分片，用 `media_probe.py` 解析分辨率、视频编码、音频编码、码率；页面“播放规格”栏展示；识别到 H.265/HEVC 时提示浏览器可能播不了，并提供同频道其他清晰度档（`alts`，4K 切 1080P）一键降档。
- 体验细节：15 秒 watchdog 检查 `readyState` / `videoWidth`，超时提示；自动播放被拦时自动静音重试并提示；上一台 / 下一台 / 停止 / 返回直播；节目单按日、可回看项高亮、点击回看；收藏 / 最近 / 搜索 / 筛选 / 分组方案切换；空闲时显示介绍页。

**结论：heiptv 不能直接套用它的播放内核，但可以借鉴播放页交互**

| 部分 | 能否用于 heiptv | 原因 |
|------|----------------|------|
| 页面布局与交互（播放器卡片、上一台 / 下一台 / 停止、节目单、收藏 / 最近、规格栏、空闲页） | 可以借鉴 | 用 iframe 包 rtp2httpd `/player` 或新窗口即可实现外壳，不引入 hls.js |
| `<video>` + hls.js | 不能 | heiptv 直播是 `rtp://` 组播、回看是 `rtsp://`，浏览器既不认组播也不认 RTSP；rtp2httpd 输出的是 HTTP MPEG-TS（`/udp/`、`/rtsp/`），不是 HLS，hls.js 只吃 HLS |
| `/stream` 代理 | 不能直接移植 | Python 服务端只能代取 HTTP(S)，拉不了 IGMP 组播和 RTSP（等于重造 rtp2httpd）；白名单还是按江苏移动 CDN 网段写死的 |
| `/api/spec` + `media_probe.py` | 不适用 | 它靠下载 HLS 首片探测；组播 / RTSP 的规格应由 rtp2httpd 侧处理，4K 仍按名称规则 |
| `/api/catchup` 回看入口 | 需改造并实机验证 | heiptv 回看地址规则是 `{rtsp}?...&playseek=`；在本页点已播节目能否直达 rtp2httpd 播放（`/player` 参数或 `/rtsp/...` 地址）未验证，否则继续引导到 rtp2httpd 播放器自带的节目单回看 |

因此本方案对播放页的处理是：**只借鉴交互，不移植播放内核**。观看页用容器内嵌 rtp2httpd `/player`（与现有弹窗一致），周边补齐频道信息、now/next、我们的节目单、上一台 / 下一台、收藏 / 最近；切换 iframe 频道时重新加载 `player#频道名`，需实机确认 rtp2httpd 对 hash 的处理和 `X-Frame-Options`。头号大屏播放体验仍由 rtp2httpd 自带播放器承担。

可选的远期探索（**不在本次范围**）：页面内嵌 `<video>` + mpegts.js 直接播 rtp2httpd 的 HTTP-TS 流，绕开 iframe。需要解决跨域 CORS（页面在 2000 端口、流在 5140 端口）、H.265 / AC-3 兼容、反向代理，而且与 rtp2httpd 自带播放器功能重叠；不建议第一版做。

### 5.7 Web 服务架构：两种选择（待确认）

| 对比 | 方案 A：lighttpd + `admin.py`（现状延续） | 方案 B：单一 Python HTTP 服务（jsydiptv 做法） |
|------|--------------------------------------------|---------------------------------------------|
| 进程 | lighttpd（静态文件 + `/api/` 反代）+ `admin.py`（127.0.0.1:8091）+ `starttask.py` [+ `rtspproxy.py`] | 一个 Python 进程：`ThreadingHTTPServer` 同时提供静态文件、`/api/`、内置调度线程 [+ `rtspproxy.py` 可选] |
| 部署依赖 | Docker / 原生需安装 lighttpd；systemd 多服务；`lighttpd.conf` 与 `deploy/native/lighttpd.conf.in` 两份配置要同步 | 只需要 Python 3；systemd 单服务 / 飞牛 FPK 单进程；不需要 lighttpd |
| 静态文件能力 | 成熟：MIME、缓存头、条件请求、大文件、并发都由 lighttpd 处理 | 需要自己写路由、MIME、缓存头、Range / HEAD、路径安全；但本场景只服务 M3U / JSON / HTML / Logo 等小文件（视频流根本不经过它），局域网几十个客户端，Python 线程足够 |
| 故障隔离 | `admin.py` 重启不影响静态页 | 单进程：Web / API / 调度同生共死，需要统一异常兜底 |
| 现有改动量 | 小：链路不动，阶段 3 只加 API 和页面 | 中：要吸收 `admin.py`、静态服务、调度；`supervisord.conf`、`lighttpd.conf`、systemd unit、`Dockerfile` 都要改或作废 |
| 与 jsydiptv / 飞牛 FPK 一致性 | 不一致，FPK 不友好（飞牛不保证有 lighttpd） | 一致，可直接参照 jsydiptv 的 FPK 单进程模式 |
| 性能 | 更好，但当前用不满 | 足够（流媒体由 rtp2httpd 承担） |

结论（2026-12-20 已确认）：**选方案 B**。单一 Python 服务同时提供静态页面、`/api/` 与进程内调度；Docker、原生部署、飞牛 FPK 都统一用这一个进程。`admin.py`、`starttask.py`、`lighttpd.conf`、`supervisord.conf` 不再使用。默认服务端口改为 **18123**（`WEB_PORT`，沿用现有部署的 `.env` 仍可写 2000）。

### 5.8 飞牛 fnOS 应用（已确认实施，阶段 5）

**结论：可以做成原生 FPK 应用；默认服务端口 18123（参考 jsydiptv），并需要按下面各项适配，最终在 fnOS 真机验证。** jsydiptv 已给出可直接参照的 FPK 结构和构建脚本（MIT，保留许可声明）。

两种形态：

1. **原生 FPK 应用（推荐，与 jsydiptv 相同）**：在 fnOS 应用中心安装，以应用用户运行 Python 进程。关键文件都能从 jsydiptv 的 `fpk/` 找到对应：
   - `manifest`（appname、version、service_port、checkport、ctl_stop 等）；
   - `ICON.PNG` / `ICON_256.PNG`；
   - `cmd/main`（start / stop / status，fnOS 退出码约定 0/1/3）、`cmd/install_*`、`cmd/uninstall_*`、`cmd/upgrade_*`、`cmd/config_*`；
   - `wizard/install`（安装向导，至少填服务端口）、`wizard/config`（应用设置表单）；
   - `config/resource`、`config/privilege`（以应用用户运行）；
   - `app/ui/config`（注册桌面入口 iframe，端口引用 `${wizard_port}`）、`app/ui/images/`；
   - `app/server/`（服务代码）、`app/www/`（前端静态资源）；
   - 打包脚本参照 `tools/build.sh`，产出 `.fpk`（manifest + 图标 + `app.tgz` + cmd/ + config/ + wizard/）。
2. **Docker Compose 应用**：沿用现有 Dockerfile 套 fnOS 应用外壳/入口，只是为了在应用中心出现；对用户价值不如原生。

需要做的适配（按工作量排序）：

1. **路径**：改用 fnOS 注入的环境变量 `TRIM_APPDEST`（应用目录）、`TRIM_PKGETC`（配置目录）、`TRIM_PKGVAR`（数据/日志目录）；`.env`、`layout.json`、输出 Web 根目录不再写死 `/app`、`/opt/heiptv`，由 `WEB_PATH` / `LOGO_PATH` 指到 `TRIM_PKGVAR` 下。
2. **Web 架构**：选 5.7 的方案 B——FPK 内没有 lighttpd / supervisord，由一个 Python 服务进程同时做静态 + API + 调度（`starttask.py` 不再常驻，改为进程内线程；`admin.py` 并入）。这也是建议选 B 的主要原因。
3. **第三方依赖**：当前 `iptv.py` 需要 `requests`、`python-dotenv`，Docker / 原生通过 pip 安装；fnOS 自带 Python 不保证有。两条路：
   - 把纯 Python 依赖（`requests` 及其依赖 `urllib3` / `idna` / `certifi` / `charset_normalizer`、`python-dotenv`；`schedule` 目前 `starttask.py` 没用到，可不带）随 FPK 打入 `app/server/vendor/`，启动时加 `sys.path`——推荐，不改业务代码；
   - 或改成标准库 `urllib`——不推荐，改动大。
4. **端口与权限**：服务端口进向导（建议默认 2000 或 18123 之类 >1024 的端口）；`config/privilege` 以应用用户运行。`rtspproxy.py` 默认监听 554（<1024），原生部署靠 systemd `CAP_NET_BIND_SERVICE` 或 root；**FNOS 应用用户无法直接绑 554**，需要确认 rtspproxy 在河北联通环境是否真的被使用：不需要就在 FPK 中去掉，需要则作为可选外部服务单独部署。
5. **配置向导**：`.env` 里是抓包得到的鉴权参数（`USER_ID`、`AUTHENTICATOR`、`STB_ID` 等），不适合放进安装向导表单；FPK 只收集端口（可选更新时间），`.env` 仍由用户通过 SSH 编辑 `TRIM_PKGETC/.env` 或运行 `extract_auth.py` 生成，应用说明里写清步骤。
6. **调度与日志**：进程内定时线程按每天 01:00 / 13:00 触发抓取与 Logo；日志写 `TRIM_PKGVAR/service.log`，供设置页读取。
7. **播放**：仍由局域网内的 rtp2httpd 完成；fnOS 上的应用只做抓取 / 生成 / 页面，不需要特殊网络权限（除非想把 rtp2httpd 也装到 fnOS 上，那属于 rtp2httpd 的部署问题，不在本方案范围）。

验证边界：FPK 安装向导、桌面图标、应用中心端口检查、卸载/升级都必须在 fnOS 真机（jsydiptv 要求 1.1.3100+）实机验证；当前环境没有 fnOS，只能做结构检查和 Python 层面的测试，不能提前保证“装上即用”。

### 5.9 部署与兼容

- 新增共享模块（建议 `grouping.py`，或拆为 `grouping.py` + `subscriptions.py`，只依赖标准库），`iptv.py`、`admin.py` 共同引用。**注意**：README 的复制命令、`deploy/native/install.sh` 中两处文件循环（约第 27、80 行）、Docker 挂载说明都需要把新文件加入；`starttask.py`、`supervisord.conf` 不变。
- `config/layout.json` 与 `.env` 同目录，放在挂载卷内，升级不丢。
- `lighttpd.conf` 与 `deploy/native/lighttpd.conf.in`（方案 A 时）：为 `Smart*.m3u` / `Mine*.m3u` / `Kodi*.m3u` / `fongmi.json` / `tvbox.json` / `epg/` 增加 no-cache 规则；`/api/` 代理已存在无需改动。方案 B 时这些缓存头改在 Python 服务里设置。
- 旧 URL（`/LanLive.m3u`、`/Ku9.m3u` 等）与旧文件名不变，旧播放器订阅无需修改。
- `README.md` 更新：新分组方案、订阅矩阵、API、自定义分组使用说明、升级与回滚说明。
- 代码许可：jsydiptv 为 MIT；本方案以独立实现其思路为主，如直接复用其代码片段，在文件头保留版权与 MIT 许可声明。

## 6. 分阶段实施计划

| 阶段 | 内容 | 主要文件 | 验收标准 | 规模 |
|------|------|----------|----------|------|
| 阶段 1 分组引擎 | 标准化频道/节目数据结构；抽出 `grouping.py`（default 原样、smart 分类、mine layout 加载/校验/种子/应用/预览）；快照文件；单元测试 | `grouping.py`（新）、`iptv.py`、`tests/`（新） | 旧 M3U 输出与改造前一致；布局校验覆盖重复组 id、非法正则、未知组引用、超限；smart 分组在真实频道表上人工评审通过 | 中 |
| 阶段 2 订阅生成与发布 | `subscriptions.py` 统一生成器；生成 `Smart*` / `Mine*`（通用 AP + rtp2httpd 直播/回看）/ `fongmi.json` / `tvbox.json` / `epg/{id}/{date}.json`；暂存→校验→备份→替换流程；`channels.json` / `programs.json`。Kodi 清单列为阶段 2b，实机验证后补 | `subscriptions.py`（新）、`iptv.py`、`admin.py` | 旧文件不变；新清单在酷9、FongMi、TVBox 实机加载正常；故意注入异常数据时旧文件不被覆盖 | 大 |
| 阶段 3 API 与前端 | 扩展 `admin.py` 全部接口（或按 5.7 选 B 合入单进程服务）；拆出静态前端资产；观看页、订阅页、设置页与自定义分组编辑器（只做勾选归组/隐藏/排序/改名）；旧页面继续保留 | `admin.py`、`web/`（新）、`lighttpd.conf`、`deploy/native/lighttpd.conf.in` | 三套方案在观看页切换正确；分组编辑保存后 `Mine*.m3u` 顺序与内容符合预期；无令牌不能保存/刷新；手机宽度可用；旧页面仍可访问 | 大 |
| 阶段 4 收尾 | 部署脚本与文档、迁移/回滚说明、README 截图更新；旧页面去留等新页运行后再定 | `README.md`、`deploy/native/install.sh` 等 | Docker 与原生新装/升级均可运行；旧订阅地址回归通过 | 小 |
| 阶段 5 飞牛 fnOS 应用（可选，待确认） | 参照 jsydiptv 建 `fpk/`（manifest / 图标 / cmd 生命周期 / wizard / config / ui / app）+ FPK 打包脚本；`TRIM_*` 路径适配、纯 Python 依赖 vendor、单进程调度、`.env` 放置与说明；按 5.8 处理 rtspproxy | `fpk/`（新）、`tools/build-fpk.sh`（新）、`web/server.py`（新，若选 B） | fnOS 真机安装 → 桌面入口打开 → 填好 `.env` → 立即更新 → 订阅可用；升级 / 卸载干净 | 中 |

阶段 1、2 在不改变现有页面的前提下即可上线验证（新文件是纯增量）；阶段 3 再切换首页和页面形态。阶段 3 的实现形态取决于第 5.7 节的架构选择：若确定做飞牛应用（阶段 5），直接按方案 B 的单进程服务实现。

阶段 1、2 在不改变现有页面的前提下即可上线验证（新文件是纯增量）；阶段 3 再切换首页和页面形态。

## 7. 风险与应对

| 风险 | 说明 | 应对 |
|------|------|------|
| Kodi 回看兼容性 | Kodi 占位符语法与 AP 不同，且经 rtp2httpd/RTSP 回看未实测 | 阶段 2 先实机验证；不通则 Kodi 清单只保留直播并在文档注明 |
| 播放器缓存 | rtp2httpd `external-m3u`、FongMi/TVBox 均有订阅缓存，更新后不一定立即生效 | 界面提示“在播放器里刷新订阅”；保留 `external-m3u-update-interval` 说明 |
| 播放页 iframe 限制 | rtp2httpd 可能返回 `X-Frame-Options` / 外网 HTTPS 页面不能嵌 HTTP；切换 `#频道名` 的 iframe 是否生效未验证 | 保留“新窗口打开”兜底；阶段 3 实机验证 hash 切台，不行则每次重建 iframe |
| 飞牛 FPK 实机差异 | 没有 fnOS 环境，安装向导、桌面入口、端口检查、应用用户权限只能真机验收；`rtspproxy.py` 554 端口非 root 无法绑定 | 阶段 5 单独真机走安装/升级/卸载；rtspproxy 定位为可选外部服务 |
| fnOS 缺少第三方依赖 | 现有脚本依赖 `requests` / `python-dotenv` | 纯 Python 依赖 vendor 进 FPK；若不可行则仅支持 Docker 部署 |
| 上游频道表变化 | `smart` 映射依赖默认分组和名称；运营商调整台号会影响 `default_group` 规则 | 分类逻辑集中为常量表；编辑器可显式固定（`placements` / `channel` 规则） |
| 节目单体积 | 6 天全量节目写入 `programs.json` 和按天 JSON 后体积增大 | 按天 JSON 按频道+日期分文件；`programs.json` 只在 `/api/programs` 按需读取并缓存 |
| 静态/动态并存期 | 阶段 1~2 旧模板页面仍由 `iptv.py` 生成，数据有两份来源 | 新数据文件为增量，旧模板读取的仍是原数据；阶段 3 统一切换后移除旧模板生成 |
| 部署遗漏新模块 | 部署依赖显式文件复制清单 | 阶段 1 起同步更新 `install.sh`、README；`iptv.py` 内做导入失败提示 |
| 安全 | 新增写接口与 `layout.json` | 仅监听 127.0.0.1；写操作校验 `ADMIN_TOKEN`；请求体限制；不提供 `.env` 写入 |

## 8. 评审结论与待确认事项

### 已确认（2026-12-20 第一轮评审）

1. **方案命名**：现有规则分组叫「默认」（旧文件、旧链接完全不变），新增「智能」和「自定义」三套并存。
2. **新增产物范围**：第一版只做 FongMi（`fongmi.json` + 按天 EPG JSON）、TVBox（`tvbox.json`）和通用 AP 清单（`Smart.m3u` / `Mine.m3u` 及 rtp2httpd 直播 / 回看清单）；Kodi 清单列为阶段 2b，实机验证回看兼容后再补；不新增外网方案清单。
3. **自定义分组编辑器范围**：只做改名 / 新建 / 删组 / 上下移、频道勾选归组（可多组）/ 恢复自动 / 隐藏、组内排序；不做正则规则表单，高级规则仍手改 `layout.json`。
4. **旧静态页面**：全部先保留（`sources.html`、`playlists.html`、`channels/`、`logo/`），等新页面运行一段时间看过效果后再决定去留。
5. **Web 架构**：选方案 B（单一 Python 服务）；不再依赖 lighttpd / supervisord / `admin.py` / `starttask.py`。
6. **飞牛 fnOS 应用**：纳入，作为阶段 5 实施；默认端口 18123（参考 jsydiptv）；`main` 分支保持不动。
7. **首页与端口**：新前端作为 `/` 首页；旧 `sources.html` / `playlists.html` / `channels/` / `logo/` 继续由 `iptv.py` 生成并保留。

### 待校准（不阻塞实施）

- **智能分组口径**：第 5.1 节的分组顺序和关键词先按初稿实现，阶段 1 完成后用真实频道清单逐台校准（尤其“其他”里要拆出哪些二级组）。

## 9. 参考项目对应关系

| jsydiptv 位置/做法 | 本方案对应 |
|--------------------|-----------|
| `server.py` `GROUP_ORDER` / `_classify` / `_classify_by_name` | `grouping.py` 的 smart 分类 |
| `validate_layout` / `load_layout` / `save_layout` / `apply_mine_layout` / `mine_buckets` | `grouping.py` 的 mine 布局（规则类型适配为 `default_group` 等） |
| `write_outputs` / `write_orig_outputs` / `write_mine_outputs` / `write_fongmi_outputs` | `subscriptions.py` 的方案 × 播放器生成器 |
| `validate_generation` / `publish` / `_prune_generations` / `_guard_epg_coverage` | 暂存 → 校验 → 备份 → 替换流程 |
| `_epg_day` + `epg/{uid}/{date}.json` | `/api/programs` + `epg/{id}/{date}.json` |
| `/api/channels`、`/api/layout`、`/api/status` 等 | `admin.py` 扩展接口 |
| `www/index.html`、`workspace.js`、`workspace.css` 三页结构 | `web/` 静态前端三页（观看 / 订阅 / 设置） |
| `layout.json` 编辑器（分组、勾选归组、排序、预览） | 设置页自定义分组编辑器 |
| 观看页交互（播放器卡片、上一台/下一台、节目单、收藏/最近） | 观看页 UI，播放内核仍用 rtp2httpd `/player` iframe |
| `/stream` 代理、`hls.min.js`、`media_probe.py`、`/api/spec` | 不移植（heiptv 源为组播 / RTSP），评估见 5.6 |
| `fpk/` 目录、`cmd/*`、`wizard/*`、`tools/build.sh` | 阶段 5 飞牛 FPK 应用参照（若纳入） |
