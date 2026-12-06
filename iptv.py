import re
import time
import datetime
import requests
import gzip
import os
import shutil
import logging
import html
import string
import tempfile
from collections import Counter
from contextlib import contextmanager
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback
from dotenv import load_dotenv

# 加载 .env 文件
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

# 配置日志
def setup_logging():
    """配置日志系统"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler('iptv.log', encoding='utf-8'),
            logging.StreamHandler()
        ]
    )

# 配置参数类
class Config:
    """应用配置参数类"""
    # 服务器配置
    IPTVServer = os.getenv('IPTV_SERVER', '')
    RTSPServerIP = os.getenv('RTSP_SERVER_IP', '')
    LivePort = os.getenv('LIVE_PORT', '5140')
    ReplayPort = os.getenv('REPLAY_PORT', '554')
    WebPort = os.getenv('WEB_PORT', '2000')
    LanServer = os.getenv('LAN_SERVER', '')
    BofangServer = os.getenv('BOFANG_SERVER', '')
    NetServer = os.getenv('NET_SERVER', '')

    # 文件路径配置
    # 兼容旧配置里 lighttps 的拼写错误
    web_path = os.getenv('WEB_PATH', r'/app/output/lighttpd/root/').replace('/lighttps/', '/lighttpd/')
    playlist = 'PL.xml'
    playlistgz = 'PL.xml.gz'

    # 输出文件配置
    LanReplay_name = 'LanReplay.m3u'
    LanLive_name = 'LanLive.m3u'
    iptv_name = 'iptv.m3u'
    NetLive_name = 'NetLive.m3u'
    NetReplay_name = 'NetReplay.m3u'
    Rtp2httpdReplay_name = 'Rtp2httpdReplay.m3u'

    # 鉴权参数
    USER_ID = os.getenv('USER_ID', '')
    AUTHENTICATOR = os.getenv('AUTHENTICATOR', '')
    USER_TOKEN = os.getenv('USER_TOKEN', '')
    STB_ID = os.getenv('STB_ID', '')
    MAC = os.getenv('MAC', '')
    STB_VERSION = os.getenv('STB_VERSION', '')
    AREA_ID = os.getenv('AREA_ID', '')

    # 服务入口参数
    USER_TOKEN_SERVICE = os.getenv('USER_TOKEN_SERVICE', '')
    TEMP_KEY = os.getenv('TEMP_KEY', '')
    STB_ID_SHORT = os.getenv('STB_ID_SHORT', '')

# Web 首页模板。页面在每次更新任务完成后重建，所有资源内联，不依赖外网。
INDEX_TEMPLATE = string.Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>河北联通 IPTV · 播放列表</title>
<style>
:root {
  --paper: #f2f4f5;
  --surface: #ffffff;
  --ink: #17232d;
  --muted: #5b6b77;
  --line: #dbe2e6;
  --signal: #d9482f;
  --teal: #2f8f6b;
  --blue: #2f6f9f;
  --amber: #b7791f;
  --violet: #7b5aa6;
  --mono: "SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.7;
}
a { color: inherit; }
button, a { -webkit-tap-highlight-color: transparent; }
button { font: inherit; }

.signal { display: grid; grid-template-columns: repeat(7, 1fr); height: 6px; }
.signal span:nth-child(1) { background: #c9c9c9; }
.signal span:nth-child(2) { background: #d6c04a; }
.signal span:nth-child(3) { background: #4f9d9a; }
.signal span:nth-child(4) { background: #4f9d69; }
.signal span:nth-child(5) { background: #7b5aa6; }
.signal span:nth-child(6) { background: #c65a4b; }
.signal span:nth-child(7) { background: #2f6f9f; }

.wrap { width: min(1080px, calc(100% - 40px)); margin: 0 auto; }
.top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; padding: 22px 0 0; }
.brand { display: flex; align-items: baseline; gap: 10px; font-weight: 700; letter-spacing: .04em; }
.brand .word { font-size: 15px; }
.brand .cn { font-size: 12px; font-weight: 500; color: var(--muted); letter-spacing: .08em; }
.status { display: inline-flex; align-items: center; gap: 7px; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.status i { width: 7px; height: 7px; border-radius: 50%; background: var(--teal); box-shadow: 0 0 0 3px rgba(47, 143, 107, .14); }

.hero { padding: 54px 0 36px; border-bottom: 1px solid var(--line); }
h1 { margin: 0; font-size: clamp(28px, 5vw, 50px); line-height: 1.18; letter-spacing: -.035em; font-weight: 700; max-width: 17em; }
.mobile-only { display: none; }
.lede { margin: 16px 0 0; max-width: 46em; color: var(--muted); }
.figures { display: flex; flex-wrap: wrap; gap: 8px 26px; margin: 28px 0 0; padding: 0; list-style: none; }
.figures li { display: flex; align-items: baseline; gap: 7px; font-size: 13px; color: var(--muted); }
.figures b { color: var(--ink); font-family: var(--mono); font-size: 18px; font-weight: 600; font-variant-numeric: tabular-nums; }

section { padding: 38px 0 0; }
.section-head { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
h2 { margin: 0; font-size: 16px; font-weight: 700; letter-spacing: .02em; }
.section-note { color: var(--muted); font-size: 12px; }

.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }
.card {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 220px;
  padding: 20px 20px 18px 22px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 3px;
}
.card::before { content: ""; position: absolute; inset: 0 auto 0 0; width: 4px; background: var(--tone, var(--teal)); }
.tone-teal { --tone: var(--teal); }
.tone-blue { --tone: var(--blue); }
.tone-amber { --tone: var(--amber); }
.tone-red { --tone: var(--signal); }
.tone-violet { --tone: var(--violet); }
.tone-slate { --tone: #5b6b77; }
.card-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.badge { font-size: 11px; font-weight: 600; letter-spacing: .08em; color: var(--tone); border: 1px solid currentColor; border-radius: 2px; padding: 1px 6px; }
.size { color: var(--muted); font-size: 12px; font-family: var(--mono); font-variant-numeric: tabular-nums; }
.card h3 { margin: 18px 0 4px; font-size: 21px; line-height: 1.3; letter-spacing: -.01em; }
.card p { margin: 0; color: var(--muted); font-size: 13px; }
.filename { display: inline-block; margin: 14px 0 2px; color: var(--ink); font-family: var(--mono); font-size: 12px; }
.stamp { margin: 0; color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: auto; padding-top: 18px; }
.btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 34px; padding: 0 13px;
  border: 1px solid var(--line); border-radius: 2px;
  background: transparent; color: var(--ink);
  font-size: 12px; font-weight: 600; text-decoration: none;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, color .15s ease;
}
.btn:hover { border-color: var(--ink); }
.btn:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.btn.primary { background: var(--ink); border-color: var(--ink); color: #fff; }
.btn.primary:hover { background: #2b3b48; border-color: #2b3b48; }
.btn.primary.copied { background: var(--teal); border-color: var(--teal); }
.epg {
  display: grid; grid-template-columns: 1fr auto auto; align-items: center; gap: 18px;
  padding: 22px; background: var(--surface); border: 1px solid var(--line); border-radius: 3px;
  border-left: 4px solid var(--signal);
}
.epg h3 { margin: 0; font-size: 18px; }
.epg p { margin: 2px 0 0; color: var(--muted); font-size: 12px; }
.epg .file-meta { font-family: var(--mono); font-size: 12px; color: var(--muted); text-align: right; font-variant-numeric: tabular-nums; }
.epg .actions { margin: 0; padding: 0; }
.groups { display: flex; flex-wrap: wrap; gap: 8px; }
.chip {
  display: inline-flex; align-items: baseline; gap: 8px;
  padding: 5px 10px; background: var(--surface); border: 1px solid var(--line); border-radius: 2px;
  font-size: 12px; color: var(--muted);
}
.chip b { color: var(--ink); font-family: var(--mono); font-size: 13px; font-weight: 600; }
.chip.empty { color: var(--muted); }
.more { margin: 14px 0 0; font-size: 12px; }
.more a { color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); padding-bottom: 1px; }
.more a:hover { color: var(--ink); border-color: var(--ink); }
footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 20px; margin-top: 44px; padding: 20px 0 34px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
footer a { text-decoration-color: var(--line); text-underline-offset: 3px; }
.vh { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }

@media (max-width: 720px) {
  .wrap { width: min(100% - 28px, 560px); }
  .top { padding-top: 16px; }
  .hero { padding: 38px 0 28px; }
  .grid { grid-template-columns: 1fr; }
  .card { min-height: 0; }
  .epg { grid-template-columns: 1fr; gap: 12px; }
  .epg .file-meta { text-align: left; }
  .section-head { align-items: flex-start; flex-direction: column; gap: 4px; }
  .mobile-only { display: inline; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
</style>
</head>
<body>
<div class="signal" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="word">HEIPTV</span><span class="cn">河北联通 IPTV</span></div>
    <div class="status"><i aria-hidden="true"></i>更新于 $updated</div>
  </header>

  <section class="hero">
    <h1>直播、回看和节目单，<br class="mobile-only">从这里取。</h1>
    <p class="lede">页面在每次更新任务完成后自动重建，下面的链接始终指向最新生成的文件。把 M3U 地址添加到播放器即可使用。</p>
    <ul class="figures">
      <li><b>$channel_count</b> 个频道</li>
      <li><b>$program_count</b> 条节目</li>
      <li><b>$group_count</b> 个分组</li>
    </ul>
  </section>

  <section>
    <div class="section-head"><h2>播放列表</h2><span class="section-note">按使用场景选择</span></div>
    <div class="grid">
      $playlist_cards
    </div>
    $rtp2httpd_replay_link
  </section>

  <section>
    <div class="section-head"><h2>节目单</h2></div>
    $epg_card
  </section>

  <section>
    <div class="section-head"><h2>频道分布</h2><span class="section-note">共 $channel_count 个频道</span></div>
    <div class="groups">$group_chips</div>
    <p class="more"><a href="channels/">查看完整频道列表</a>$player_link</p>
  </section>

  <footer>
    <span>定时任务自动更新（默认 01:00 / 13:00），页面生成于 $updated</span>
    <span><a href="logo/">频道 Logo 预览</a></span>
  </footer>
</div>
<p class="vh" id="copy-status" aria-live="polite"></p>
<script>
(function () {
  var status = document.getElementById('copy-status');
  function fallbackCopy(value) {
    var area = document.createElement('textarea');
    area.value = value;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    try { document.execCommand('copy'); } finally { area.remove(); }
  }
  function copyText(value, button) {
    var absolute = new URL(value, window.location.href).href;
    var done = function () {
      var original = button.textContent;
      button.textContent = '已复制';
      button.classList.add('copied');
      if (status) { status.textContent = '链接已复制：' + absolute; }
      window.setTimeout(function () {
        button.textContent = original;
        button.classList.remove('copied');
      }, 1600);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(absolute).then(done, function () { fallbackCopy(absolute); done(); });
    } else {
      fallbackCopy(absolute);
      done();
    }
  }
  document.querySelectorAll('[data-copy]').forEach(function (button) {
    button.addEventListener('click', function () {
      copyText(button.getAttribute('data-copy'), button);
    });
  });
})();
</script>
</body>
</html>
""")

# 频道 Logo 预览页模板，输出到 logo/index.html，替代默认目录列表。
LOGO_TEMPLATE = string.Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>频道 Logo · 河北联通 IPTV</title>
<style>
:root {
  --paper: #f2f4f5;
  --surface: #ffffff;
  --ink: #17232d;
  --muted: #5b6b77;
  --line: #dbe2e6;
  --blue: #2f6f9f;
  --mono: "SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.7;
}
a { color: inherit; }
button, input { font: inherit; }
button { -webkit-tap-highlight-color: transparent; }

.signal { display: grid; grid-template-columns: repeat(7, 1fr); height: 6px; }
.signal span:nth-child(1) { background: #c9c9c9; }
.signal span:nth-child(2) { background: #d6c04a; }
.signal span:nth-child(3) { background: #4f9d9a; }
.signal span:nth-child(4) { background: #4f9d69; }
.signal span:nth-child(5) { background: #7b5aa6; }
.signal span:nth-child(6) { background: #c65a4b; }
.signal span:nth-child(7) { background: #2f6f9f; }

.wrap { width: min(1080px, calc(100% - 40px)); margin: 0 auto; }
.top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; padding: 22px 0 0; }
.brand { display: flex; align-items: baseline; gap: 10px; font-weight: 700; letter-spacing: .04em; }
.brand .word { font-size: 15px; }
.brand .cn { font-size: 12px; font-weight: 500; color: var(--muted); letter-spacing: .08em; }
.back { font-size: 12px; color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); padding-bottom: 1px; }
.back:hover { color: var(--ink); border-color: var(--ink); }
.nav { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }

.head { padding: 42px 0 24px; border-bottom: 1px solid var(--line); }
h1 { margin: 0; font-size: clamp(30px, 4vw, 42px); line-height: 1.2; letter-spacing: -.03em; }
.lede { margin: 10px 0 0; color: var(--muted); font-size: 14px; }

.toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px; padding: 24px 0 14px; }
.search { position: relative; flex: 1 1 260px; max-width: 360px; }
.search svg { position: absolute; left: 12px; top: 50%; width: 16px; height: 16px; transform: translateY(-50%); fill: none; stroke: var(--muted); stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.search input { width: 100%; height: 38px; padding: 0 12px 0 36px; border: 1px solid var(--line); border-radius: 2px; background: var(--surface); color: var(--ink); outline: none; }
.search input:focus { border-color: var(--blue); box-shadow: 0 0 0 2px rgba(47, 111, 159, .15); }
.search input::placeholder { color: #8a97a0; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { display: inline-flex; align-items: baseline; gap: 6px; padding: 5px 9px; border: 1px solid var(--line); border-radius: 2px; background: var(--surface); color: var(--muted); font-size: 12px; cursor: pointer; }
.chip b { color: var(--ink); font-family: var(--mono); font-size: 11px; font-weight: 600; }
.chip:hover { border-color: var(--ink); }
.chip:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.chip.active { background: var(--ink); border-color: var(--ink); color: #fff; }
.chip.active b { color: #fff; }

.count { padding: 0 0 14px; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(132px, 1fr)); gap: 10px; }
.logo-card {
  display: flex; flex-direction: column; min-width: 0; padding: 8px;
  background: var(--surface); border: 1px solid var(--line); border-radius: 2px;
  color: var(--ink); text-decoration: none;
}
.logo-card[hidden] { display: none; }
.logo-card:hover { border-color: var(--ink); }
.logo-card:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.logo-card.missing { cursor: default; }
.logo-box { display: flex; align-items: center; justify-content: center; aspect-ratio: 4 / 3; min-height: 88px; padding: 8px; overflow: hidden; background: #fff; border: 1px solid #eef2f4; border-radius: 1px; }
.logo-img { width: auto; height: auto; max-width: 100%; max-height: 100%; object-fit: contain; }
.logo-placeholder { display: none; width: 100%; height: 100%; align-items: center; justify-content: center; color: #8a97a0; font-size: 11px; line-height: 1.4; text-align: center; }
.logo-card.missing .logo-img { display: none; }
.logo-card.missing .logo-placeholder { display: flex; }
.logo-name { display: -webkit-box; min-height: 2.8em; margin-top: 8px; overflow: hidden; font-size: 12px; font-weight: 600; line-height: 1.4; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.logo-meta { margin-top: 2px; overflow: hidden; color: var(--muted); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.empty { margin: 30px 0; padding: 30px; border: 1px dashed var(--line); color: var(--muted); font-size: 13px; text-align: center; }
.empty[hidden] { display: none; }
footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 20px; margin-top: 38px; padding: 20px 0 34px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }

@media (max-width: 720px) {
  .wrap { width: min(100% - 28px, 560px); }
  .top { padding-top: 16px; }
  .head { padding: 32px 0 20px; }
  .toolbar { align-items: stretch; }
  .search { max-width: none; }
  .grid { grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 8px; }
  .logo-box { min-height: 78px; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
</style>
</head>
<body>
<div class="signal" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="word">HEIPTV</span><span class="cn">河北联通 IPTV</span></div>
    <a class="back" href="../">返回首页</a>
  </header>

  <section class="head">
    <h1>频道 Logo</h1>
    <p class="lede">共 $channel_count 个频道图标。按名称或分组查找，点击图标查看原图。</p>
  </section>

  <section class="toolbar" aria-label="筛选频道">
    <label class="search">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg>
      <input id="search" type="search" placeholder="搜索频道名称或台号" autocomplete="off" aria-label="搜索频道">
    </label>
    <div class="chips" role="group" aria-label="按分组筛选">
      $group_chips
    </div>
  </section>

  <div class="count" id="count" aria-live="polite">显示 $channel_count / $channel_count 个频道</div>
  <div class="grid" id="logo-grid">
    $logo_cards
  </div>
  <p class="empty" id="empty" hidden>没有匹配的频道。</p>

  <footer>
    <span>Logo 由定时任务自动下载，缺失的图标显示为占位。</span>
    <span>页面生成于 $updated</span>
  </footer>
</div>
<script>
(function () {
  var cards = Array.prototype.slice.call(document.querySelectorAll('.logo-card'));
  var chips = Array.prototype.slice.call(document.querySelectorAll('.chip[data-group]'));
  var search = document.getElementById('search');
  var count = document.getElementById('count');
  var empty = document.getElementById('empty');
  var activeGroup = '';

  function apply() {
    var q = (search.value || '').trim().toLowerCase();
    var shown = 0;
    cards.forEach(function (card) {
      var matchQuery = !q || (card.getAttribute('data-search') || '').indexOf(q) !== -1;
      var matchGroup = !activeGroup || card.getAttribute('data-group') === activeGroup;
      var visible = matchQuery && matchGroup;
      card.hidden = !visible;
      if (visible) { shown += 1; }
    });
    count.textContent = '显示 ' + shown + ' / ' + cards.length + ' 个频道';
    empty.hidden = shown !== 0;
  }

  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      activeGroup = chip.getAttribute('data-group') || '';
      chips.forEach(function (item) {
        var active = item === chip;
        item.classList.toggle('active', active);
        item.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      apply();
    });
  });

  search.addEventListener('input', apply);
  apply();
})();
</script>
</body>
</html>
""")

# 频道列表预览页模板，输出到 channels/index.html。
CHANNELS_TEMPLATE = string.Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>频道列表 · 河北联通 IPTV</title>
<style>
:root {
  --paper: #f2f4f5;
  --surface: #ffffff;
  --ink: #17232d;
  --muted: #5b6b77;
  --line: #dbe2e6;
  --blue: #2f6f9f;
  --mono: "SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.7;
}
a { color: inherit; }
button, input { font: inherit; }
button { -webkit-tap-highlight-color: transparent; }

.signal { display: grid; grid-template-columns: repeat(7, 1fr); height: 6px; }
.signal span:nth-child(1) { background: #c9c9c9; }
.signal span:nth-child(2) { background: #d6c04a; }
.signal span:nth-child(3) { background: #4f9d9a; }
.signal span:nth-child(4) { background: #4f9d69; }
.signal span:nth-child(5) { background: #7b5aa6; }
.signal span:nth-child(6) { background: #c65a4b; }
.signal span:nth-child(7) { background: #2f6f9f; }

.wrap { width: min(1080px, calc(100% - 40px)); margin: 0 auto; }
.top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; padding: 22px 0 0; }
.brand { display: flex; align-items: baseline; gap: 10px; font-weight: 700; letter-spacing: .04em; }
.brand .word { font-size: 15px; }
.brand .cn { font-size: 12px; font-weight: 500; color: var(--muted); letter-spacing: .08em; }
.back { font-size: 12px; color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); padding-bottom: 1px; }
.back:hover { color: var(--ink); border-color: var(--ink); }
.nav { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }

.head { padding: 42px 0 24px; border-bottom: 1px solid var(--line); }
h1 { margin: 0; font-size: clamp(30px, 4vw, 42px); line-height: 1.2; letter-spacing: -.03em; }
.lede { margin: 10px 0 0; color: var(--muted); font-size: 14px; }

.toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px; padding: 24px 0 14px; }
.search { position: relative; flex: 1 1 260px; max-width: 360px; }
.search svg { position: absolute; left: 12px; top: 50%; width: 16px; height: 16px; transform: translateY(-50%); fill: none; stroke: var(--muted); stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.search input { width: 100%; height: 38px; padding: 0 12px 0 36px; border: 1px solid var(--line); border-radius: 2px; background: var(--surface); color: var(--ink); outline: none; }
.search input:focus { border-color: var(--blue); box-shadow: 0 0 0 2px rgba(47, 111, 159, .15); }
.search input::placeholder { color: #8a97a0; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { display: inline-flex; align-items: baseline; gap: 6px; padding: 5px 9px; border: 1px solid var(--line); border-radius: 2px; background: var(--surface); color: var(--muted); font-size: 12px; cursor: pointer; }
.chip b { color: var(--ink); font-family: var(--mono); font-size: 11px; font-weight: 600; }
.chip:hover { border-color: var(--ink); }
.chip:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.chip.active { background: var(--ink); border-color: var(--ink); color: #fff; }
.chip.active b { color: #fff; }

.count { padding: 0 0 10px; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.group { margin-top: 24px; }
.group[hidden] { display: none; }
.group-head {
  position: sticky; top: 0; z-index: 1;
  display: flex; align-items: baseline; justify-content: space-between; gap: 10px;
  margin: 0; padding: 8px 0;
  background: var(--paper); border-bottom: 1px solid var(--line);
  font-size: 14px; font-weight: 700; letter-spacing: .02em;
}
.group-head b { color: var(--muted); font-family: var(--mono); font-size: 11px; font-weight: 500; }
.rows { margin-top: 10px; overflow: hidden; background: var(--surface); border: 1px solid var(--line); border-radius: 2px; }
.channel {
  display: grid; grid-template-columns: 52px 54px minmax(0, 1fr) auto; align-items: center; gap: 12px;
  padding: 7px 12px; border-top: 1px solid #eef2f4;
}
.channel.no-player { grid-template-columns: 52px 54px minmax(0, 1fr); }
.channel:first-child { border-top: 0; }
.channel[hidden] { display: none; }
.num { color: var(--muted); font-family: var(--mono); font-size: 12px; font-variant-numeric: tabular-nums; }
.thumb { display: flex; align-items: center; justify-content: center; width: 54px; height: 36px; padding: 3px; overflow: hidden; background: #fff; border: 1px solid #eef2f4; border-radius: 1px; }
.thumb img { width: auto; height: auto; max-width: 100%; max-height: 100%; object-fit: contain; }
.thumb-placeholder { display: none; color: #8a97a0; font-size: 10px; }
.channel.missing .thumb img { display: none; }
.channel.missing .thumb-placeholder { display: block; }
.name { overflow: hidden; font-size: 14px; line-height: 1.45; text-overflow: ellipsis; white-space: nowrap; }
.play { padding: 4px 9px; border: 1px solid var(--line); border-radius: 2px; background: transparent; color: var(--ink); font-size: 11px; font-weight: 600; cursor: pointer; }
.play:hover { border-color: var(--ink); }
.play:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }

.player-modal { position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center; padding: 16px; }
.player-modal[hidden] { display: none; }
.player-backdrop { position: absolute; inset: 0; background: rgba(8, 15, 20, .78); }
.player-dialog { position: relative; display: flex; flex-direction: column; width: min(1100px, 100%); height: min(720px, 100%); overflow: hidden; background: #0b1218; border: 1px solid #3b4b56; border-radius: 3px; }
.player-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 12px; color: #e8eef2; font-size: 12px; }
.player-actions { display: flex; align-items: center; gap: 12px; }
.player-external { color: #aab8c2; text-decoration: none; border-bottom: 1px solid #3b4b56; }
.player-external:hover { color: #fff; border-color: #fff; }
.player-close { padding: 0 2px; border: 0; background: transparent; color: #e8eef2; font-size: 24px; line-height: 1; cursor: pointer; }
.player-close:hover { color: #fff; }
#player-frame { flex: 1; width: 100%; border: 0; background: #000; }

.empty { margin: 30px 0; padding: 30px; border: 1px dashed var(--line); color: var(--muted); font-size: 13px; text-align: center; }
.empty[hidden] { display: none; }
footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 20px; margin-top: 38px; padding: 20px 0 34px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }

@media (max-width: 720px) {
  .wrap { width: min(100% - 28px, 560px); }
  .top { padding-top: 16px; }
  .head { padding: 32px 0 20px; }
  .toolbar { align-items: stretch; }
  .search { max-width: none; }
  .group { margin-top: 20px; }
  .group-head { padding: 7px 0; font-size: 13px; }
  .channel { grid-template-columns: 40px 46px minmax(0, 1fr) auto; gap: 9px; padding: 7px 10px; }
  .channel.no-player { grid-template-columns: 40px 46px minmax(0, 1fr); }
  .thumb { width: 46px; height: 32px; }
  .name { font-size: 13px; }
  .play { padding: 4px 7px; }
  .player-modal { padding: 0; }
  .player-dialog { width: 100%; height: 100%; border: 0; border-radius: 0; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
</style>
</head>
<body data-player-base="$player_url">
<div class="signal" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="word">HEIPTV</span><span class="cn">河北联通 IPTV</span></div>
    <div class="nav">
      $player_header_link
      <a class="back" href="../">返回首页</a>
    </div>
  </header>

  <section class="head">
    <h1>频道列表</h1>
    <p class="lede">共 $channel_count 个频道，按分组整理。可以搜索频道名称或台号，也可以只看某一组。点击“播放”会在弹窗中打开 rtp2httpd 播放器；回看请在播放器节目单里选择已播出的节目。</p>
  </section>

  <section class="toolbar" aria-label="筛选频道">
    <label class="search">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg>
      <input id="search" type="search" placeholder="搜索频道名称或台号" autocomplete="off" aria-label="搜索频道">
    </label>
    <div class="chips" role="group" aria-label="按分组筛选">
      $group_chips
    </div>
  </section>

  <div class="count" id="count" aria-live="polite">显示 $channel_count / $channel_count 个频道</div>
  <div id="groups">
    $group_sections
  </div>
  <p class="empty" id="empty" hidden>没有匹配的频道。</p>

  <footer>
    <span>频道数据来自 IPTV 服务器，每次更新任务后重建。</span>
    <span>页面生成于 $updated</span>
  </footer>
</div>

<div class="player-modal" id="player-modal" hidden>
  <div class="player-backdrop" data-close-player></div>
  <div class="player-dialog" role="dialog" aria-modal="true" aria-labelledby="player-title">
    <div class="player-bar">
      <span id="player-title">浏览器播放</span>
      <div class="player-actions">
        <a class="player-external" id="player-external" href="#" target="_blank" rel="noopener">新窗口打开</a>
        <button type="button" class="player-close" data-close-player aria-label="关闭播放器">×</button>
      </div>
    </div>
    <iframe id="player-frame" title="频道播放器" allow="autoplay; fullscreen; picture-in-picture" allowfullscreen></iframe>
  </div>
</div>
<script>
(function () {
  var sections = Array.prototype.slice.call(document.querySelectorAll('.group'));
  var chips = Array.prototype.slice.call(document.querySelectorAll('.chip[data-group]'));
  var search = document.getElementById('search');
  var count = document.getElementById('count');
  var empty = document.getElementById('empty');
  var total = document.querySelectorAll('.channel').length;
  var activeGroup = '';

  function apply() {
    var q = (search.value || '').trim().toLowerCase();
    var shown = 0;
    sections.forEach(function (section) {
      var groupMatch = !activeGroup || section.getAttribute('data-group') === activeGroup;
      var visible = 0;
      section.querySelectorAll('.channel').forEach(function (row) {
        var matchQuery = !q || (row.getAttribute('data-search') || '').indexOf(q) !== -1;
        var show = groupMatch && matchQuery;
        row.hidden = !show;
        if (show) { visible += 1; }
      });
      section.hidden = visible === 0;
      shown += visible;
    });
    count.textContent = '显示 ' + shown + ' / ' + total + ' 个频道';
    empty.hidden = shown !== 0;
  }

  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      activeGroup = chip.getAttribute('data-group') || '';
      chips.forEach(function (item) {
        var active = item === chip;
        item.classList.toggle('active', active);
        item.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      apply();
    });
  });

  search.addEventListener('input', apply);
  apply();

  var playerBase = document.body.getAttribute('data-player-base') || '';
  var playerModal = document.getElementById('player-modal');
  var playerFrame = document.getElementById('player-frame');
  var playerTitle = document.getElementById('player-title');
  var playerExternal = document.getElementById('player-external');
  var lastPlayButton = null;

  function closePlayer() {
    if (!playerModal || playerModal.hidden) { return; }
    playerModal.hidden = true;
    playerFrame.src = 'about:blank';
    document.body.style.overflow = '';
    if (lastPlayButton) { lastPlayButton.focus(); }
  }

  function openPlayer(channel, button) {
    if (!playerBase) {
      window.alert('未配置 BOFANG_SERVER，无法打开播放器。');
      return;
    }
    var url = playerBase + '#' + encodeURIComponent(channel);
    lastPlayButton = button || null;
    playerTitle.textContent = channel || '浏览器播放';
    playerExternal.href = url;
    playerFrame.src = url;
    playerModal.hidden = false;
    document.body.style.overflow = 'hidden';
    var closeButton = playerModal.querySelector('.player-close');
    if (closeButton) { closeButton.focus(); }
  }

  document.querySelectorAll('[data-play-channel]').forEach(function (button) {
    button.addEventListener('click', function () {
      openPlayer(button.getAttribute('data-play-channel'), button);
    });
  });
  document.querySelectorAll('[data-close-player]').forEach(function (item) {
    item.addEventListener('click', closePlayer);
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closePlayer(); }
  });
})();
</script>
</body>
</html>
""")

# M3U 文本预览页模板，输出到 playlists.html。
PLAYLISTS_TEMPLATE = string.Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>播放列表预览 · 河北联通 IPTV</title>
<style>
:root {
  --paper: #f2f4f5;
  --surface: #ffffff;
  --ink: #17232d;
  --muted: #5b6b77;
  --line: #dbe2e6;
  --blue: #2f6f9f;
  --mono: "SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.7;
}
a { color: inherit; }
button { font: inherit; -webkit-tap-highlight-color: transparent; }

.signal { display: grid; grid-template-columns: repeat(7, 1fr); height: 6px; }
.signal span:nth-child(1) { background: #c9c9c9; }
.signal span:nth-child(2) { background: #d6c04a; }
.signal span:nth-child(3) { background: #4f9d9a; }
.signal span:nth-child(4) { background: #4f9d69; }
.signal span:nth-child(5) { background: #7b5aa6; }
.signal span:nth-child(6) { background: #c65a4b; }
.signal span:nth-child(7) { background: #2f6f9f; }

.wrap { width: min(1080px, calc(100% - 40px)); margin: 0 auto; }
.top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; padding: 22px 0 0; }
.brand { display: flex; align-items: baseline; gap: 10px; font-weight: 700; letter-spacing: .04em; }
.brand .word { font-size: 15px; }
.brand .cn { font-size: 12px; font-weight: 500; color: var(--muted); letter-spacing: .08em; }
.back { font-size: 12px; color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); padding-bottom: 1px; }
.back:hover { color: var(--ink); border-color: var(--ink); }

.head { padding: 42px 0 24px; border-bottom: 1px solid var(--line); }
h1 { margin: 0; font-size: clamp(30px, 4vw, 42px); line-height: 1.2; letter-spacing: -.03em; }
.lede { margin: 10px 0 0; color: var(--muted); font-size: 14px; }

.tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 24px; }
.tab { padding: 6px 11px; border: 1px solid var(--line); border-radius: 2px; background: var(--surface); color: var(--muted); font-size: 12px; cursor: pointer; }
.tab:hover { border-color: var(--ink); }
.tab:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.tab.active { background: var(--ink); border-color: var(--ink); color: #fff; }

.viewer { margin-top: 12px; overflow: hidden; background: #0b1218; border: 1px solid #2a3a45; border-radius: 3px; }
.viewer-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; padding: 10px 14px; background: #14212a; color: #dbe7ee; font-size: 12px; }
.viewer-file { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.viewer-file code { color: #fff; font-family: var(--mono); font-size: 12px; }
.viewer-meta { color: #93a6b2; font-family: var(--mono); font-size: 11px; }
.viewer-download { color: #aab8c2; text-decoration: none; border-bottom: 1px solid #3b4b56; white-space: nowrap; }
.viewer-download:hover { color: #fff; border-color: #fff; }
.code { margin: 0; padding: 16px 18px; max-height: 68vh; overflow: auto; background: #0b1218; color: #dbe7ee; font-family: var(--mono); font-size: 12px; line-height: 1.7; white-space: pre; tab-size: 4; }
.code[hidden] { display: none; }

footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 20px; margin-top: 38px; padding: 20px 0 34px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
footer a { text-decoration-color: var(--line); text-underline-offset: 3px; }

@media (max-width: 720px) {
  .wrap { width: min(100% - 28px, 560px); }
  .top { padding-top: 16px; }
  .head { padding: 32px 0 20px; }
  .viewer-bar { align-items: flex-start; }
  .viewer-file { flex-wrap: wrap; gap: 4px 10px; }
  .code { max-height: 60vh; padding: 12px; font-size: 11px; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
</style>
</head>
<body>
<div class="signal" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="word">HEIPTV</span><span class="cn">河北联通 IPTV</span></div>
    <a class="back" href="./">返回首页</a>
  </header>

  <section class="head">
    <h1>播放列表预览</h1>
    <p class="lede">直接查看生成的 M3U 文本。播放器使用的仍然是原始文件地址。</p>
  </section>

  <div class="tabs" role="tablist" aria-label="播放列表文件">
    $tabs
  </div>

  <div class="viewer">
    <div class="viewer-bar">
      <div class="viewer-file">
        <code id="file-name">$first_name</code>
        <span class="viewer-meta" id="file-meta">$first_meta</span>
      </div>
      <a class="viewer-download" id="file-download" href="$first_file" download>下载原文件</a>
    </div>
    $code_blocks
  </div>

  <footer>
    <span>共 $file_count 个播放列表，页面生成于 $updated</span>
    <span><a href="channels/">频道列表</a></span>
  </footer>
</div>
<script>
(function () {
  var tabs = Array.prototype.slice.call(document.querySelectorAll('.tab'));
  var blocks = Array.prototype.slice.call(document.querySelectorAll('.code'));
  var nameEl = document.getElementById('file-name');
  var metaEl = document.getElementById('file-meta');
  var downloadEl = document.getElementById('file-download');
  if (!tabs.length) { return; }

  function select(file, updateUrl) {
    var tab = tabs.filter(function (item) {
      return item.getAttribute('data-file') === file;
    })[0] || tabs[0];
    file = tab.getAttribute('data-file');

    tabs.forEach(function (item) {
      var active = item === tab;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    var block = null;
    blocks.forEach(function (item) {
      var show = item.getAttribute('data-file') === file;
      item.hidden = !show;
      if (show) { block = item; }
    });

    nameEl.textContent = file;
    metaEl.textContent = block ? (block.getAttribute('data-meta') || '') : '';
    downloadEl.href = file;
    downloadEl.setAttribute('download', file);

    if (updateUrl) {
      try {
        history.replaceState(null, '', '?file=' + encodeURIComponent(file));
      } catch (e) {}
    }
  }

  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      select(tab.getAttribute('data-file'), true);
    });
  });

  var initial = '';
  try {
    initial = new URLSearchParams(window.location.search).get('file') || '';
  } catch (e) {}
  select(initial, false);
})();
</script>
</body>
</html>
""")

class IPTVService:
    """IPTV服务类，封装核心业务逻辑"""

    def __init__(self, config):
        self.config = config
        self.session = None

    def create_session_with_retry(self, retries=3, backoff_factor=0.3):
        """创建带重试机制的session"""
        session = requests.Session()
        retry_strategy = Retry(
            total=retries,
            backoff_factor=backoff_factor,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def check_disk_space(self, min_space_gb=0.1):
        """检查磁盘空间是否充足"""
        try:
            stat = shutil.disk_usage(self.config.web_path)
            free_space_gb = stat.free / (1024**3)
            logging.info(f"磁盘剩余空间: {free_space_gb:.2f} GB")
            return free_space_gb > min_space_gb
        except Exception as e:
            logging.error(f"检查磁盘空间失败: {e}")
            return True  # 检查失败时继续执行

    def cleanup_temp_files(self):
        """清理上次异常退出留下的临时文件，不影响正在使用的旧文件。"""
        try:
            if not os.path.isdir(self.config.web_path):
                return

            for name in os.listdir(self.config.web_path):
                if name.startswith('.') and name.endswith('.tmp'):
                    file_path = os.path.join(self.config.web_path, name)
                    if os.path.isfile(file_path):
                        os.remove(file_path)
                        logging.info(f"已清理临时文件: {file_path}")

        except Exception as e:
            logging.error(f"清理临时文件失败: {e}")

    @contextmanager
    def _atomic_open(self, filepath, mode='w', encoding='utf-8'):
        """在目标目录写临时文件，成功后原子替换，避免客户端读到半截文件。"""
        directory = os.path.dirname(filepath) or '.'
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=f".{os.path.basename(filepath)}.",
            suffix=".tmp",
            dir=directory,
        )

        try:
            if 'b' in mode:
                file_obj = os.fdopen(fd, mode)
            else:
                file_obj = os.fdopen(fd, mode, encoding=encoding)
            with file_obj:
                yield file_obj
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, filepath)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def authenticate(self):
        """进行鉴权并返回有效的会话"""
        try:
            session = self.create_session_with_retry()

            # 第一步：GET请求获取初始页面
            get_url = f'{self.config.IPTVServer}/EPG/jsp/AuthenticationURL?UserID={self.config.USER_ID}&Action=Login'
            session.get(get_url, timeout=10)

            # 第二步：POST请求进行基础认证
            auth_data = {
                'UserID': self.config.USER_ID,
                'VIP': ''
            }
            session.post(f'{self.config.IPTVServer}/EPG/jsp/authLoginHWCU.jsp', data=auth_data, timeout=10)

            # 第三步：POST请求进行详细鉴权验证
            form_data = {
                'UserID': self.config.USER_ID,
                'Lang': '',
                'SupportHD': '1',
                'NetUserID': f'{self.config.USER_ID}@iptv',
                'Authenticator': self.config.AUTHENTICATOR,
                'STBType': 'HG680-L',
                'STBVersion': self.config.STB_VERSION,
                'conntype': 'dhcp',
                'STBID': self.config.STB_ID,
                'templateName': 'defaultnew1_v6',
                'areaId': self.config.AREA_ID,
                'userToken': self.config.USER_TOKEN,
                'userGroupId': '',
                'productPackageId': '',
                'mac': self.config.MAC,
                'SoftwareVersion': self.config.STB_VERSION,
                'VIP': ''
            }
            session.post(f'{self.config.IPTVServer}/EPG/jsp/ValidAuthenticationHWCU.jsp', data=form_data, timeout=10)
            logging.info("鉴权验证成功")

            self.session = session
            return session

        except requests.exceptions.Timeout:
            logging.error("鉴权请求超时")
            raise
        except requests.exceptions.RequestException as e:
            logging.error(f"鉴权请求失败: {e}")
            raise

    def get_channel_list(self):
        """获取并解析频道列表"""
        try:
            if not self.session:
                self.authenticate()

            # 获取频道列表
            channel_form_data = {
                'conntype': 'dhcp',
                'UserToken': self.config.USER_TOKEN_SERVICE,
                'tempKey': self.config.TEMP_KEY,
                'stbid': self.config.STB_ID_SHORT,
                'SupportHD': '1',
                'UserID': self.config.USER_ID,
                'Lang': '1'
            }

            response = self.session.post(
                f'{self.config.IPTVServer}/EPG/jsp/getchannellistHWCU.jsp',
                data=channel_form_data,
                timeout=15
            )
            logging.info(f"频道列表响应状态: {response.status_code}")

            return self.parse_channel_data(response.text)

        except Exception as e:
            logging.error(f"获取频道列表失败: {e}")
            return []

    def parse_channel_data(self, html_content):
        """解析频道数据"""
        channeldata = []
        channel_pattern = r"Authentication\.CUSetConfig\('Channel','(.*?)'\)"
        channel_matches = re.findall(channel_pattern, html_content)

        logging.info(f"找到频道配置语句数量: {len(channel_matches)}")

        index = 1
        for channel_config in channel_matches:
            try:
                # 解析频道配置字段
                channel_id = re.search(r'ChannelID="(.*?)"', channel_config)
                channel_name = re.search(r'ChannelName="(.*?)"', channel_config)
                user_channel_id = re.search(r'UserChannelID="(.*?)"', channel_config)
                channel_url = re.search(r'ChannelURL="(.*?)"', channel_config)
                timeshift_url = re.search(r'TimeShiftURL="(.*?)"', channel_config)

                if not all([channel_id, channel_name, user_channel_id, channel_url, timeshift_url]):
                    logging.debug(f"频道配置不完整: {channel_config[:100]}...")
                    continue

                # 提取IGMP地址
                igmp_match = re.search(r'igmp://([^\s"]+)', channel_url.group(1))
                igmp_url = igmp_match.group(1) if igmp_match else ""

                # 提取RTSP地址
                rtsp_match = re.search(r'(rtsp://[^\s"]+\.smil\?[^\s"]+)', timeshift_url.group(1))
                if not rtsp_match:
                    rtsp_match = re.search(r'(rtsp://[^\s"]+\.smil)', timeshift_url.group(1))

                rtsp_url = rtsp_match.group(1) if rtsp_match else ""

                if igmp_url and rtsp_url:
                    # 替换RTSP地址中的IP
                    rtsp_url_replaced = self.replace_rtsp_ip(rtsp_url)

                    # 确保RTSP地址格式正确
                    if not rtsp_url_replaced.startswith('rtsp://'):
                        rtsp_url_replaced = f'rtsp://{rtsp_url_replaced}'

                    group_title = self.get_group_title(
                        user_channel_id.group(1),
                        channel_name.group(1)
                    )

                    channeldata.append((
                        index,
                        channel_id.group(1),
                        channel_name.group(1),
                        user_channel_id.group(1),
                        group_title,
                        rtsp_url_replaced,
                        igmp_url
                    ))
                    index += 1
                    logging.debug(f"成功解析频道: {channel_name.group(1)}")
                else:
                    logging.debug(f"跳过频道 {channel_name.group(1)}: 未找到有效的播放地址")

            except Exception as e:
                logging.error(f"解析频道配置时出错: {e}")
                continue

        return channeldata

    def replace_rtsp_ip(self, rtsp_url):
        """替换RTSP地址中的IP"""
        if not rtsp_url:
            return rtsp_url

        try:
            if rtsp_url.startswith('rtsp://'):
                parts = rtsp_url.split('://', 1)
                protocol = parts[0]
                rest = parts[1]

                # 查找IP地址结束位置
                ip_end = rest.find('/')
                if ip_end == -1:
                    ip_end = rest.find('?')
                if ip_end == -1:
                    ip_end = len(rest)

                # 替换为新的IP
                return f"{protocol}://{self.config.RTSPServerIP}{rest[ip_end:]}"
            else:
                # 非标准格式处理
                ip_pattern = r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}'
                match = re.search(ip_pattern, rtsp_url)
                if match:
                    return rtsp_url.replace(match.group(), self.config.RTSPServerIP)

            return rtsp_url

        except Exception as e:
            logging.error(f"替换RTSP IP地址失败: {e}, URL: {rtsp_url[:100]}...")
            return rtsp_url

    def get_group_title(self, userchannelID, channelname):
        """根据台号和名称确定频道分组"""
        try:
            channel_no = int(userchannelID)

            # 基础分组规则
            if channel_no < 20:
                group_title = '央视台'
            elif channel_no < 30:
                group_title = '河北省台'
            elif channel_no < 62:
                group_title = '全国卫视'
            elif channel_no < 112:
                group_title = '购物台'
            elif channel_no < 113:
                group_title = '数字节目'
            elif channel_no < 119:
                group_title = '购物台'
            elif channel_no < 121:
                group_title = '其他'
            elif channel_no < 183:
                group_title = '河北市级台'
            elif channel_no < 245:
                group_title = '全国卫视'
            elif channel_no < 265:
                group_title = '超高清4K'
            elif channel_no < 520:
                group_title = '数字节目'
            elif channel_no < 558:
                group_title = '央视台'
            elif channel_no < 628:
                group_title = '慢直播'
            elif channel_no < 685:
                group_title = '香港台'
            elif channel_no < 900:
                group_title = '县级台'
            else:
                group_title = '其他'

            # 根据频道名称调整分组
            if ('4K' in channelname or '超高清' in channelname) and channel_no < 800:
                group_title = '超高清4K'

            return group_title
        except ValueError:
            return '其他'

    def get_playlist_data(self, channeldata):
        """获取所有频道的节目单数据"""
        if not channeldata:
            logging.error("频道数据为空，无法获取节目单")
            return []

        # 使用已有的会话，如果没有则重新鉴权
        if not self.session:
            session = self.authenticate()
        else:
            session = self.session

        # 计算起始时间（六天前的凌晨）
        limittime = int(round(time.mktime(
            datetime.date.today().timetuple()) * 1000)) - 518400000

        logging.info(f"开始获取所有{len(channeldata)}个频道的节目单")

        # 使用线程池处理
        max_workers = min(5, len(channeldata))
        playlistdata = []

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_channel = {
                executor.submit(
                    self.get_single_channel_playlist,
                    session, channelID, channelname, limittime
                ): (index, channelID, channelname, userchannelID)
                for index, (_, channelID, channelname, userchannelID, _, _, _)
                in enumerate(channeldata, 1)
            }

            for future in as_completed(future_to_channel):
                index, channelID, channelname, userchannelID = future_to_channel[future]
                try:
                    result = future.result()
                    playlistdata.append((result[0], userchannelID, result[1], result[2]))

                    if index % 10 == 0:
                        logging.info(f"已处理 {index}/{len(channeldata)} 个频道的节目单")
                except Exception as e:
                    logging.error(f"获取频道 {channelname} 节目单失败: {e}")

        return playlistdata

    def get_single_channel_playlist(self, session, channelID, channelname, limittime):
        """获取单个频道的节目单数据"""
        Tendaysdata = []
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
        }
        starttime = limittime

        # 获取8天的节目单
        for _ in range(8):
            data = {
                "queryChannel": {"channelIDs": [channelID]},
                "queryPlaybill": {
                    "type": "0",
                    "startTime": starttime,
                    "endTime": starttime + 86400000,
                    "count": "100",
                    "offset": "0",
                    "isFillProgram": "0",
                    "mustIncluded": "0"
                },
                "needChannel": "0"
            }

            try:
                response = session.post(
                    f'{self.config.IPTVServer}/VSP/V3/QueryPlaybillList',
                    headers=headers,
                    json=data,
                    timeout=15
                )
                starttime += 86400000
                dayplaydata = self.format_day_play_data(response.text)
                Tendaysdata.append(dayplaydata)
            except Exception as e:
                logging.error(f"获取频道 {channelname} 节目单失败: {e}")
                Tendaysdata.append([])

        return (channelID, channelname, Tendaysdata)

    def format_day_play_data(self, playlisttext):
        """格式化单日节目单数据"""
        dayplaydata = []
        clean_text = re.findall(r'(startTime":".*?endTime":".*?)"', playlisttext)
        trantab = str.maketrans({'<': '《', '>': '》'})  # 替换特殊符号

        for playlist_text in clean_text:
            try:
                channelID = re.search(r'channelID":"(.*?)"', playlist_text)
                starttime_str = re.search(r'startTime":"(.*?)"', playlist_text)
                name_str = re.search(r'name":"(.*?)"', playlist_text)
                endtime_str = re.search(r'endTime":"(.*)', playlist_text)

                if not all([channelID, starttime_str, name_str, endtime_str]):
                    continue

                # 处理节目名称
                playname = name_str.group(1).translate(trantab)

                # 转换时间格式
                startTime = time.strftime(
                    "%Y%m%d%H%M%S +0800",
                    time.localtime(int(starttime_str.group(1))/1000)
                )
                endTime = time.strftime(
                    "%Y%m%d%H%M%S +0800",
                    time.localtime(int(endtime_str.group(1))/1000)
                )

                dayplaydata.append((channelID.group(1), startTime, playname, endTime))
            except Exception as e:
                logging.error(f"格式化节目单数据出错: {e}")
                continue

        return dayplaydata

    def generate_all_files(self, channeldata, playlistdata):
        """生成所有输出文件"""
        # 生成M3U文件
        self.generate_LanReplaym3u(channeldata)
        self.generate_LanLivem3u(channeldata)
        self.generate_iptvm3u(channeldata)
        self.generate_NetLivem3u(channeldata)
        self.generate_NetReplaym3u(channeldata)
        self.generate_Rtp2httpdReplaym3u(channeldata)

        # 生成节目单文件
        self.generate_playlist(playlistdata)
        self.generate_playlistgz()

        # 生成 Web 首页、Logo 预览页、频道列表和 M3U 预览
        self.generate_index(channeldata, playlistdata)
        self.generate_logo_index(channeldata)
        self.generate_channel_index(channeldata)
        self.generate_playlist_preview()

    # M3U文件生成方法
    def generate_LanLivem3u(self, channeldata):
        """生成内网直播M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.LanLive_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'
        self._write_m3u_file(
            file_path,
            self._generate_m3u_content(channeldata, epg_url, is_replay=False),
            "内网直播"
        )

    def generate_LanReplaym3u(self, channeldata):
        """生成内网回看M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.LanReplay_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'
        self._write_m3u_file(
            file_path,
            self._generate_m3u_content(channeldata, epg_url, is_replay=True),
            "内网回看"
        )

    def generate_iptvm3u(self, channeldata):
        """生成IPTV M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.iptv_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, _, igmpurl in channeldata:
                    if igmpurl:
                        lanliveurl = f"rtp://{igmpurl}"
                        channellogo = f"http://{self.config.LanServer}:{self.config.WebPort}/logo/{userchannelID}.png"
                        f.write(f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" tvg-logo="{channellogo}" group-title="{group_title}", {channelname}\n')
                        f.write(f'{lanliveurl}\n')
            logging.info(f'M3U文件已生成：{file_path}')
        except Exception as e:
            logging.error(f"生成IPTV M3U文件失败: {e}")

    def generate_NetLivem3u(self, channeldata):
        """生成外网直播M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.NetLive_name)
        epg_url = f'http://{self.config.NetServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, _, igmpurl in channeldata:
                    if igmpurl:
                        netliveurl = f"http://{self.config.NetServer}:{self.config.LivePort}/udp/{igmpurl}"
                        channellogo = f"http://{self.config.NetServer}:{self.config.WebPort}/logo/{userchannelID}.png"
                        f.write(f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" tvg-logo="{channellogo}" group-title="{group_title}", {channelname}\n')
                        f.write(f'{netliveurl}\n')
            logging.info(f'M3U文件已生成：{file_path}')
        except Exception as e:
            logging.error(f"生成外网直播M3U文件失败: {e}")

    def generate_NetReplaym3u(self, channeldata):
        """生成外网回看M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.NetReplay_name)
        epg_url = f'http://{self.config.NetServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}" catchup="append" catchup-source="?playseek=${{(b)yyyyMMddHHmmss}}-${{(e)yyyyMMddHHmmss}}"\n')
                for _, _, channelname, userchannelID, group_title, rtspurl, _ in channeldata:
                    channellogo = f"http://{self.config.NetServer}:{self.config.WebPort}/logo/{userchannelID}.png"

                    # 确保RTSP地址格式正确
                    if not rtspurl.startswith('rtsp://'):
                        rtspurl = 'rtsp://' + rtspurl
                    if 'REDACTED_RTSP_SERVER' in rtspurl:
                        rtspurl = rtspurl.replace('REDACTED_RTSP_SERVER', self.config.RTSPServerIP)

                    f.write(f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" tvg-logo="{channellogo}" group-title="{group_title}", {channelname}\n')
                    f.write(f'{rtspurl}\n')
            logging.info(f'M3U文件已生成：{file_path}')
        except Exception as e:
            logging.error(f"生成外网回看M3U文件失败: {e}")

    def generate_Rtp2httpdReplaym3u(self, channeldata):
        """生成 rtp2httpd 专用回看 M3U：主地址为 RTSP 回看源，catchup-source 提供时间参数。"""
        file_path = os.path.join(self.config.web_path, self.config.Rtp2httpdReplay_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, rtspurl, _ in channeldata:
                    if not rtspurl:
                        continue

                    if not rtspurl.startswith('rtsp://'):
                        rtspurl = 'rtsp://' + rtspurl
                    if 'REDACTED_RTSP_SERVER' in rtspurl:
                        rtspurl = rtspurl.replace('REDACTED_RTSP_SERVER', self.config.RTSPServerIP)

                    separator = '&' if '?' in rtspurl else '?'
                    catchup_source = (
                        f'{rtspurl}{separator}'
                        'playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}'
                    )
                    channellogo = f"http://{self.config.LanServer}:{self.config.WebPort}/logo/{userchannelID}.png"

                    f.write(
                        f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" '
                        f'tvg-logo="{channellogo}" group-title="{group_title}" '
                        f'catchup="default" catchup-source="{catchup_source}",{channelname}\n'
                    )
                    # rtp2httpd 会把这条 RTSP 主地址转换成 /rtsp/... 的 HTTP 流
                    f.write(f'{rtspurl}\n')
            logging.info(f'rtp2httpd 回看 M3U 已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成 rtp2httpd 回看 M3U 失败: {e}')

    def generate_playlist(self, playlistdata):
        """生成EPG节目单XML文件"""
        if not self.check_disk_space():
            logging.error("错误：磁盘空间不足，跳过生成节目单")
            return

        file_path = os.path.join(self.config.web_path, self.config.playlist)

        try:
            with self._atomic_open(file_path) as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                f.write('<tv info-name="河北联通" info-url="">\n')

                # 写入频道信息
                channels_written = set()
                for _, userchannelID, channelname, _ in playlistdata:
                    if userchannelID not in channels_written:
                        f.write(f'<channel id="{userchannelID}">\n<display-name lang="zh">{channelname}</display-name>\n</channel>\n')
                        channels_written.add(userchannelID)

                # 写入节目单信息
                program_count = 0
                for _, userchannelID, _, Tendaysdata in playlistdata:
                    for dayplaydata in Tendaysdata:
                        for _, startTime, playname, endTime in dayplaydata:
                            f.write(f'<programme channel="{userchannelID}" start="{startTime}" stop="{endTime}">\n<title lang="zh">{playname}</title>\n</programme>\n')
                            program_count += 1

                            if program_count % 1000 == 0:
                                f.flush()
                                logging.info(f"已写入 {program_count} 个节目信息")

                f.write('</tv>')
            logging.info(f'节目单XML文件已生成：{file_path}，共 {program_count} 个节目')

        except OSError as e:
            if "No space left on device" in str(e):
                logging.error("错误：磁盘空间不足，无法生成节目单文件")
                self.cleanup_temp_files()
            else:
                raise e

    def generate_playlistgz(self):
        """生成压缩的节目单文件"""
        src_path = os.path.join(self.config.web_path, self.config.playlist)
        dest_path = os.path.join(self.config.web_path, self.config.playlistgz)

        if not os.path.exists(src_path):
            logging.error("节目单文件不存在，跳过压缩")
            return

        try:
            with open(src_path, 'r', encoding='utf-8') as f_in:
                data = f_in.read()

            with self._atomic_open(dest_path, mode='wb') as f_out:
                with gzip.GzipFile(fileobj=f_out, mode='wb') as f_gz:
                    f_gz.write(data.encode('utf-8'))

            logging.info(f'压缩节目单文件已生成：{dest_path}')

        except Exception as e:
            logging.error(f"压缩文件失败: {e}")

    def _player_url(self):
        """返回 rtp2httpd 内置播放器地址。"""
        host = (self.config.BofangServer or '').strip()
        if not host:
            return ''
        if '://' in host:
            host = host.split('://', 1)[1]
        return f'http://{host.rstrip("/")}:{self.config.LivePort}/player'

    def generate_index(self, channeldata, playlistdata):
        """生成 Web 首页，汇总播放列表、节目单和频道统计。"""
        file_path = os.path.join(self.config.web_path, 'index.html')
        groups = Counter(channel[4] for channel in channeldata if len(channel) > 4)

        program_count = 0
        for item in playlistdata:
            if len(item) < 4:
                continue
            for day in item[3] or []:
                program_count += len(day)

        cards = [
            self._render_playlist_card(
                '内网直播', '组播转单播，适合家里局域网播放。',
                self.config.LanLive_name, '内网', 'teal'
            ),
            self._render_playlist_card(
                '内网回看', '支持回看过去几天的节目。',
                self.config.LanReplay_name, '内网', 'blue'
            ),
            self._render_playlist_card(
                '外网直播', '通过公网域名访问，需要端口映射。',
                self.config.NetLive_name, '外网', 'amber'
            ),
            self._render_playlist_card(
                '外网回看', '公网环境下的回看地址。',
                self.config.NetReplay_name, '外网', 'red'
            ),
            self._render_playlist_card(
                '组播源', '原始 IGMP 地址，路由器需支持组播。',
                self.config.iptv_name, '原始源', 'violet'
            ),
            self._render_resource_card(
                '频道 Logo', '频道图标目录，支持预览、搜索和分组筛选。',
                'logo/', '资源', 'slate', '浏览 Logo'
            ),
        ]

        group_chips = ''.join(
            f'<span class="chip">{html.escape(name)}<b>{count}</b></span>'
            for name, count in groups.most_common()
        ) or '<span class="chip empty">暂无频道数据</span>'

        epg_meta = self._file_meta(self.config.playlistgz)
        epg_card = (
            '<div class="epg">'
            '<div><h3>XMLTV 节目单</h3>'
            '<p>把下面的地址填到播放器的 EPG 设置里，节目单会自动解压。</p></div>'
            f'<div class="file-meta">PL.xml.gz<br>{epg_meta["size"]} · {epg_meta["stamp"]}</div>'
            '<div class="actions">'
            '<button type="button" class="btn primary" data-copy="PL.xml.gz">复制链接</button>'
            '<a class="btn" href="PL.xml.gz">下载</a>'
            '</div></div>'
        )

        player_url = self._player_url()
        player_link = (
            f' · <a href="{html.escape(player_url)}" target="_blank" rel="noopener">打开浏览器播放器</a>'
            if player_url else ''
        )
        replay_name = html.escape(self.config.Rtp2httpdReplay_name)
        rtp2httpd_replay_link = (
            f'<p class="more"><a href="{replay_name}" download>下载 rtp2httpd 回看 M3U</a> · '
            f'<a href="playlists.html?file={replay_name}">预览</a></p>'
        )

        page = INDEX_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            channel_count=len(channeldata),
            program_count=program_count,
            group_count=len(groups),
            playlist_cards='\n'.join(cards),
            epg_card=epg_card,
            group_chips=group_chips,
            player_link=player_link,
            rtp2httpd_replay_link=rtp2httpd_replay_link,
        )

        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'Web 首页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成 Web 首页失败: {e}')

    def generate_logo_index(self, channeldata):
        """生成频道 Logo 预览页，替代默认目录列表。"""
        logo_dir = os.path.join(self.config.web_path, 'logo')
        os.makedirs(logo_dir, exist_ok=True)

        groups = Counter(channel[4] for channel in channeldata if len(channel) > 4)
        chips = [
            f'<button type="button" class="chip active" data-group="" aria-pressed="true">'
            f'全部<b>{len(channeldata)}</b></button>'
        ]
        for name, count in groups.most_common():
            escaped = html.escape(name)
            chips.append(
                f'<button type="button" class="chip" data-group="{escaped}" aria-pressed="false">'
                f'{escaped}<b>{count}</b></button>'
            )

        cards = [
            self._render_logo_card(channel)
            for channel in channeldata
            if len(channel) >= 7
        ]
        page = LOGO_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            channel_count=len(channeldata),
            group_chips=''.join(chips),
            logo_cards='\n'.join(cards),
        )

        file_path = os.path.join(logo_dir, 'index.html')
        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'频道 Logo 预览页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成频道 Logo 预览页失败: {e}')

    def generate_channel_index(self, channeldata):
        """生成频道列表预览页，按分组展示全部频道。"""
        channels_dir = os.path.join(self.config.web_path, 'channels')
        os.makedirs(channels_dir, exist_ok=True)

        groups = {}
        for channel in channeldata:
            if len(channel) >= 7:
                groups.setdefault(channel[4], []).append(channel)

        total = sum(len(items) for items in groups.values())
        player_url = self._player_url()
        player_header_link = (
            f'<a class="back" href="{html.escape(player_url)}" target="_blank" rel="noopener">打开播放器</a>'
            if player_url else ''
        )
        chips = [
            f'<button type="button" class="chip active" data-group="" aria-pressed="true">'
            f'全部<b>{total}</b></button>'
        ]
        sections = []
        for group_name, channels in groups.items():
            escaped = html.escape(group_name)
            chips.append(
                f'<button type="button" class="chip" data-group="{escaped}" aria-pressed="false">'
                f'{escaped}<b>{len(channels)}</b></button>'
            )
            rows = '\n'.join(
                self._render_channel_row(channel, player_url)
                for channel in channels
            )
            sections.append(
                f'<section class="group" data-group="{escaped}">'
                f'<h2 class="group-head"><span>{escaped}</span><b>{len(channels)} 个频道</b></h2>'
                f'<div class="rows">{rows}</div>'
                '</section>'
            )

        page = CHANNELS_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            channel_count=total,
            group_chips=''.join(chips),
            group_sections='\n'.join(sections),
            player_url=html.escape(player_url),
            player_header_link=player_header_link,
        )

        file_path = os.path.join(channels_dir, 'index.html')
        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'频道列表预览页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成频道列表预览页失败: {e}')

    def generate_playlist_preview(self):
        """生成 M3U 文本预览页，方便在浏览器里直接查看播放列表。"""
        playlists = [
            (self.config.LanLive_name, '内网直播'),
            (self.config.LanReplay_name, '内网回看'),
            (self.config.NetLive_name, '外网直播'),
            (self.config.NetReplay_name, '外网回看'),
            (self.config.Rtp2httpdReplay_name, 'rtp2httpd 回看'),
            (self.config.iptv_name, '组播源'),
        ]
        tabs = []
        blocks = []
        first_name = html.escape(playlists[0][0])
        first_meta = '待生成'

        for index, (filename, label) in enumerate(playlists):
            file_path = os.path.join(self.config.web_path, filename)
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                meta = self._file_meta(filename)
                meta_text = f'{meta["size"]} · {len(content.splitlines())} 行'
            except OSError:
                content = '文件尚未生成。'
                meta_text = '待生成'

            filename_html = html.escape(filename)
            label_html = html.escape(label)
            meta_html = html.escape(meta_text)
            active = ' active' if index == 0 else ''
            selected = 'true' if index == 0 else 'false'
            hidden = '' if index == 0 else ' hidden'

            tabs.append(
                f'<button type="button" class="tab{active}" data-file="{filename_html}" '
                f'role="tab" aria-selected="{selected}">{label_html}</button>'
            )
            blocks.append(
                f'<pre class="code" data-file="{filename_html}" data-meta="{meta_html}"{hidden}>'
                f'{html.escape(content)}</pre>'
            )
            if index == 0:
                first_name = filename_html
                first_meta = meta_html

        page = PLAYLISTS_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            file_count=len(playlists),
            tabs=''.join(tabs),
            code_blocks=''.join(blocks),
            first_name=first_name,
            first_meta=first_meta,
            first_file=first_name,
        )

        file_path = os.path.join(self.config.web_path, 'playlists.html')
        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'M3U 文本预览页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成 M3U 文本预览页失败: {e}')

    @staticmethod
    def _format_size(size):
        """把字节数格式化为易读大小。"""
        if size < 1024:
            return f'{size} B'
        for unit in ('KB', 'MB', 'GB'):
            size /= 1024
            if size < 1024 or unit == 'GB':
                return f'{size:.1f} {unit}'
        return f'{size:.1f} GB'

    def _file_meta(self, filename):
        """读取输出文件的大小和更新时间。"""
        file_path = os.path.join(self.config.web_path, filename)
        try:
            stat = os.stat(file_path)
        except OSError:
            return {'size': '待生成', 'stamp': '尚未生成'}

        return {
            'size': self._format_size(stat.st_size),
            'stamp': '更新于 ' + datetime.datetime.fromtimestamp(stat.st_mtime).strftime('%m-%d %H:%M'),
        }

    def _dir_meta(self, dirname, suffix='.png'):
        """统计资源目录中的文件数量和最近更新时间。"""
        dir_path = os.path.join(self.config.web_path, dirname)
        try:
            entries = [
                entry for entry in os.scandir(dir_path)
                if entry.is_file() and entry.name.lower().endswith(suffix)
            ]
        except OSError:
            return {'size': '待生成', 'stamp': '尚未生成'}

        if not entries:
            return {'size': '空目录', 'stamp': '尚无文件'}

        try:
            latest = max(entry.stat().st_mtime for entry in entries)
            stamp = '更新于 ' + datetime.datetime.fromtimestamp(latest).strftime('%m-%d %H:%M')
        except OSError:
            stamp = ''

        return {'size': f'{len(entries)} 个文件', 'stamp': stamp}

    def _render_playlist_card(self, title, description, filename, badge, tone):
        """生成单个播放列表卡片。"""
        meta = self._file_meta(filename)
        filename_html = html.escape(filename)
        return (
            f'<article class="card tone-{tone}">'
            f'<div class="card-top"><span class="badge">{html.escape(badge)}</span>'
            f'<span class="size">{meta["size"]}</span></div>'
            f'<h3>{html.escape(title)}</h3>'
            f'<p>{html.escape(description)}</p>'
            f'<code class="filename">{filename_html}</code>'
            f'<p class="stamp">{meta["stamp"]}</p>'
            '<div class="actions">'
            f'<button type="button" class="btn primary" data-copy="{filename_html}">复制链接</button>'
            f'<a class="btn" href="playlists.html?file={filename_html}">预览</a>'
            f'<a class="btn" href="{filename_html}" download>下载</a>'
            '</div></article>'
        )

    def _render_resource_card(self, title, description, href, badge, tone, action_label='打开目录'):
        """生成资源目录卡片。"""
        meta = self._dir_meta(href.rstrip('/'))
        href_html = html.escape(href)
        stamp = f'<p class="stamp">{meta["stamp"]}</p>' if meta['stamp'] else ''
        return (
            f'<article class="card tone-{tone}">'
            f'<div class="card-top"><span class="badge">{html.escape(badge)}</span>'
            f'<span class="size">{meta["size"]}</span></div>'
            f'<h3>{html.escape(title)}</h3>'
            f'<p>{html.escape(description)}</p>'
            f'<code class="filename">{href_html}</code>'
            f'{stamp}'
            '<div class="actions">'
            f'<a class="btn primary" href="{href_html}">{html.escape(action_label)}</a>'
            '</div></article>'
        )

    def _render_logo_card(self, channel):
        """生成单个 Logo 缩略图卡片。"""
        _, _, channelname, user_channel_id, group_title, _, _ = channel
        filename = f'{user_channel_id}.png'
        name_html = html.escape(channelname)
        search_html = html.escape(f'{channelname} {user_channel_id} {group_title}'.lower())
        group_html = html.escape(group_title)
        meta_html = html.escape(f'{group_title} · {user_channel_id}')
        return (
            f'<a class="logo-card" href="{html.escape(filename)}" target="_blank" rel="noopener" '
            f'data-search="{search_html}" data-group="{group_html}">'
            '<span class="logo-box">'
            f'<img class="logo-img" src="{html.escape(filename)}" alt="{name_html}" loading="lazy" decoding="async" '
            'onerror="var c=this.closest(\'.logo-card\'); c.classList.add(\'missing\'); c.removeAttribute(\'href\');">'
            '<span class="logo-placeholder">暂无 Logo</span>'
            '</span>'
            f'<span class="logo-name">{name_html}</span>'
            f'<span class="logo-meta">{meta_html}</span>'
            '</a>'
        )

    def _render_channel_row(self, channel, player_url=''):
        """生成频道列表中的一行。"""
        _, _, channelname, user_channel_id, group_title, _, _ = channel
        user_channel_id = str(user_channel_id)
        number = f'{int(user_channel_id):03d}' if user_channel_id.isdigit() else user_channel_id
        filename = f'{user_channel_id}.png'
        name_html = html.escape(channelname)
        search_html = html.escape(
            f'{channelname} {user_channel_id} {number} {group_title}'.lower()
        )
        group_html = html.escape(group_title)
        if player_url:
            row_class = 'channel'
            play_button = (
                f'<button type="button" class="play" data-play-channel="{name_html}" '
                f'aria-label="播放 {name_html}">播放</button>'
            )
        else:
            row_class = 'channel no-player'
            play_button = ''
        return (
            f'<div class="{row_class}" data-search="{search_html}" data-group="{group_html}">'
            f'<span class="num">{html.escape(number)}</span>'
            '<span class="thumb">'
            f'<img src="../logo/{html.escape(filename)}" alt="{name_html}" loading="lazy" decoding="async" '
            'onerror="this.closest(\'.channel\').classList.add(\'missing\')">'
            '<span class="thumb-placeholder">无</span>'
            '</span>'
            f'<span class="name" title="{name_html}">{name_html}</span>'
            f'{play_button}'
            '</div>'
        )

    # 内部辅助方法
    def _write_m3u_file(self, filepath, content_generator, description):
        """写入M3U文件的通用方法"""
        try:
            with self._atomic_open(filepath) as f:
                for line in content_generator:
                    f.write(line)
            logging.info(f'{description} M3U文件已生成：{filepath}')
        except Exception as e:
            logging.error(f"生成{description} M3U文件失败: {e}")

    def _generate_m3u_content(self, channeldata, epg_url, is_replay=False):
        """生成M3U文件内容的生成器"""
        if is_replay:
            yield f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}" catchup="append" catchup-source="?playseek=${{(b)yyyyMMddHHmmss}}-${{(e)yyyyMMddHHmmss}}"\n'
        else:
            yield f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n'

        for _, _, channelname, userchannelID, group_title, rtspurl, igmpurl in channeldata:
            channellogo = f"http://{self.config.LanServer}:{self.config.WebPort}/logo/{userchannelID}.png"
            if igmpurl:
                if is_replay:
                    # 处理回看地址
                    if 'REDACTED_RTSP_SERVER' in rtspurl:
                        rtspurl = rtspurl.replace('REDACTED_RTSP_SERVER', self.config.RTSPServerIP)
                    yield f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" tvg-logo="{channellogo}" group-title="{group_title}", {channelname}\n'
                    yield f'{rtspurl}\n'
                else:
                    # 处理直播地址
                    lanliveurl = f"http://{self.config.BofangServer}:{self.config.LivePort}/udp/{igmpurl}"
                    yield f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" tvg-logo="{channellogo}" group-title="{group_title}", {channelname}\n'
                    yield f'{lanliveurl}\n'

def main():
    """程序主入口"""
    try:
        setup_logging()
        logging.info("开始执行IPTV数据获取程序")

        config = Config()
        iptv_service = IPTVService(config)

        # 确保输出目录存在
        os.makedirs(config.web_path, exist_ok=True)

        # 清理上次异常退出留下的临时文件
        iptv_service.cleanup_temp_files()

        # 检查磁盘空间
        if not iptv_service.check_disk_space():
            logging.error("警告：磁盘空间不足，程序可能无法完成")

        # 获取频道数据
        channeldata = iptv_service.get_channel_list()
        if not channeldata:
            logging.error("错误：未获取到任何频道数据")
            return

        # 显示部分频道信息
        logging.info("前3个频道信息示例:")
        for i in range(min(3, len(channeldata))):
            _, _, channelname, _, _, rtspurl, _ = channeldata[i]
            logging.info(f"频道{i+1}: {channelname}")
            logging.info(f"  RTSP地址: {rtspurl[:200]}")

        # 获取节目单数据
        playlistdata = iptv_service.get_playlist_data(channeldata)

        # 生成所有文件
        iptv_service.generate_all_files(channeldata, playlistdata)

        # 输出结果信息
        logging.info("所有文件生成完成！")
        logging.info(f"生成的节目单文件:")
        logging.info(f"  - 原始XML文件: {os.path.join(config.web_path, config.playlist)}")
        logging.info(f"  - 压缩文件: {os.path.join(config.web_path, config.playlistgz)}")
        logging.info(f"生成的M3U文件:")
        logging.info(f"  - 内网回看: {os.path.join(config.web_path, config.LanReplay_name)}")
        logging.info(f"  - 内网直播: {os.path.join(config.web_path, config.LanLive_name)}")
        logging.info(f"  - 外网直播: {os.path.join(config.web_path, config.NetLive_name)}")
        logging.info(f"  - 外网回看: {os.path.join(config.web_path, config.NetReplay_name)}")
        logging.info(f"  - rtp2httpd 回看: {os.path.join(config.web_path, config.Rtp2httpdReplay_name)}")
        logging.info(f"  - Web 首页: {os.path.join(config.web_path, 'index.html')}")
        logging.info(f"  - Logo 预览页: {os.path.join(config.web_path, 'logo', 'index.html')}")
        logging.info(f"  - 频道列表: {os.path.join(config.web_path, 'channels', 'index.html')}")
        logging.info(f"  - M3U 预览页: {os.path.join(config.web_path, 'playlists.html')}")

    except Exception as e:
        logging.error(f"程序执行出错: {e}")
        traceback.print_exc()

if __name__ == '__main__':
    main()
