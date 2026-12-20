import re
import time
import datetime
import requests
import gzip
import os
import shutil
import logging
import html
import json
import string
import tempfile
from collections import Counter
from contextlib import contextmanager
from urllib.parse import quote
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback
from dotenv import load_dotenv

import heiptv_env
import grouping
import subscriptions

# 加载 .env 文件（支持 HEIPTV_ENV_FILE / TRIM_PKGETC / 脚本同目录）
load_dotenv(heiptv_env.env_file())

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
    WebPort = os.getenv('WEB_PORT', '18123')
    LanServer = os.getenv('LAN_SERVER', '')
    BofangServer = os.getenv('BOFANG_SERVER', '')
    NetServer = os.getenv('NET_SERVER', '')
    # 直播地址是否附加 FCC 快速换台参数（从频道配置的 ChannelFCCIP/ChannelFCCPort 提取）
    FccEnabled = os.getenv('FCC_ENABLED', '1').strip().lower() not in ('0', 'false', 'no', 'off')

    # 文件路径配置
    # 兼容旧配置里 lighttps 的拼写错误
    web_path = heiptv_env.default_web_path()
    playlist = 'PL.xml'
    playlistgz = 'PL.xml.gz'
    status_name = 'status.json'

    # 输出文件配置
    LanLive_name = 'LanLive.m3u'
    LanReplay_name = 'LanReplay.m3u'  # 内网回看：完整 catchup-source，兼容 rtp2httpd 回看
    Replay_name = 'Replay.m3u'        # 普通回看：相对 catchup（append）写法
    Ku9_name = 'Ku9.m3u'              # 酷9：HTTP 直播 + 完整 RTSP catchup-source
    iptv_name = 'iptv.m3u'
    NetLive_name = 'NetLive.m3u'
    NetReplay_name = 'NetReplay.m3u'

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
.status a { color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); }
.status a:hover { color: var(--ink); border-color: var(--ink); }
.status i { width: 7px; height: 7px; border-radius: 50%; background: var(--teal); box-shadow: 0 0 0 3px rgba(47, 143, 107, .14); }

.shell-header { position: sticky; top: 0; z-index: 30; background: var(--surface); border-bottom: 1px solid var(--line); }
.shell-inner { max-width: 1680px; margin: 0 auto; min-height: 60px; padding: 0 24px; display: flex; align-items: center; gap: 20px; }
.shell-brand { display: flex; align-items: center; gap: 9px; flex-shrink: 0; color: var(--ink); text-decoration: none; }
.shell-mark { width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; background: var(--ink); color: #fff; font-size: 12px; }
.shell-brand b { display: block; font-size: 14px; letter-spacing: .04em; }
.shell-brand small { display: block; margin-top: 2px; color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.shell-nav { display: flex; align-items: center; gap: 4px; flex: 1; overflow-x: auto; }
.shell-nav a { padding: 7px 13px; border-radius: 999px; color: var(--muted); font-size: 12px; text-decoration: none; white-space: nowrap; }
.shell-nav a:hover { background: var(--paper); color: var(--ink); }
.shell-nav a.active { background: var(--ink); color: #fff; }
.shell-updated { color: var(--muted); font-size: 11px; white-space: nowrap; }
.shell-title { padding: 32px 0 18px; border-bottom: 1px solid var(--line); }
.shell-title h1 { margin: 0; font-size: 28px; line-height: 1.2; letter-spacing: -.02em; }
.shell-title p { margin: 7px 0 0; color: var(--muted); font-size: 12px; }
@media (max-width: 720px) {
  .shell-inner { flex-wrap: wrap; padding: 10px 16px; }
  .shell-nav { order: 3; flex-basis: 100%; }
  .shell-updated { display: none; }
  .shell-title { padding: 24px 0 14px; }
}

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
<header class="shell-header">
  <div class="shell-inner">
    <a class="shell-brand" href="./">
      <span class="shell-mark" aria-hidden="true">▶</span>
      <span><b>HEIPTV</b><small>河北联通 IPTV</small></span>
    </a>
    <nav class="shell-nav" aria-label="主导航">
      <a href="./">我的频道</a>
      <a class="active" href="sources.html">播放列表</a>
      <a href="logo/">频道 Logo</a>
      <a href="./#settings">设置</a>
      <a href="./#about">关于</a>
    </nav>
    <span class="shell-updated">更新于 $updated</span>
  </div>
</header>
<div class="wrap">
  <div class="shell-title">
    <h1>播放列表</h1>
    <p>共 $channel_count 个频道 · $program_count 条节目 · $group_count 个分组。管理直播、回看、组播源和节目单订阅地址。</p>
  </div>

  <section>
    <div class="section-head"><h2>播放列表</h2><span class="section-note">按使用场景选择</span></div>
    <div class="grid">
      $playlist_cards
    </div>
  </section>

  <section>
    <div class="section-head"><h2>节目单</h2></div>
    $epg_card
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

.shell-header { position: sticky; top: 0; z-index: 30; background: var(--surface); border-bottom: 1px solid var(--line); }
.shell-inner { max-width: 1680px; margin: 0 auto; min-height: 60px; padding: 0 24px; display: flex; align-items: center; gap: 20px; }
.shell-brand { display: flex; align-items: center; gap: 9px; flex-shrink: 0; color: var(--ink); text-decoration: none; }
.shell-mark { width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; background: var(--ink); color: #fff; font-size: 12px; }
.shell-brand b { display: block; font-size: 14px; letter-spacing: .04em; }
.shell-brand small { display: block; margin-top: 2px; color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.shell-nav { display: flex; align-items: center; gap: 4px; flex: 1; overflow-x: auto; }
.shell-nav a { padding: 7px 13px; border-radius: 999px; color: var(--muted); font-size: 12px; text-decoration: none; white-space: nowrap; }
.shell-nav a:hover { background: var(--paper); color: var(--ink); }
.shell-nav a.active { background: var(--ink); color: #fff; }
.shell-updated { color: var(--muted); font-size: 11px; white-space: nowrap; }
.shell-title { padding: 32px 0 18px; border-bottom: 1px solid var(--line); }
.shell-title h1 { margin: 0; font-size: 28px; line-height: 1.2; letter-spacing: -.02em; }
.shell-title p { margin: 7px 0 0; color: var(--muted); font-size: 12px; }
@media (max-width: 720px) {
  .shell-inner { flex-wrap: wrap; padding: 10px 16px; }
  .shell-nav { order: 3; flex-basis: 100%; }
  .shell-updated { display: none; }
  .shell-title { padding: 24px 0 14px; }
}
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
<header class="shell-header">
  <div class="shell-inner">
    <a class="shell-brand" href="../">
      <span class="shell-mark" aria-hidden="true">▶</span>
      <span><b>HEIPTV</b><small>河北联通 IPTV</small></span>
    </a>
    <nav class="shell-nav" aria-label="主导航">
      <a href="../">我的频道</a>
      <a href="../sources.html">播放列表</a>
      <a class="active" href="./">频道 Logo</a>
      <a href="../#settings">设置</a>
      <a href="../#about">关于</a>
    </nav>
    <span class="shell-updated">更新于 $updated</span>
  </div>
</header>
<div class="wrap">
  <div class="shell-title">
    <h1>频道 Logo</h1>
    <p>共 $channel_count 个频道图标。按名称或分组查找，点击图标查看原图。</p>
  </div>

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

.shell-header { position: sticky; top: 0; z-index: 30; background: var(--surface); border-bottom: 1px solid var(--line); }
.shell-inner { max-width: 1680px; margin: 0 auto; min-height: 60px; padding: 0 24px; display: flex; align-items: center; gap: 20px; }
.shell-brand { display: flex; align-items: center; gap: 9px; flex-shrink: 0; color: var(--ink); text-decoration: none; }
.shell-mark { width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; background: var(--ink); color: #fff; font-size: 12px; }
.shell-brand b { display: block; font-size: 14px; letter-spacing: .04em; }
.shell-brand small { display: block; margin-top: 2px; color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.shell-nav { display: flex; align-items: center; gap: 4px; flex: 1; overflow-x: auto; }
.shell-nav a { padding: 7px 13px; border-radius: 999px; color: var(--muted); font-size: 12px; text-decoration: none; white-space: nowrap; }
.shell-nav a:hover { background: var(--paper); color: var(--ink); }
.shell-nav a.active { background: var(--ink); color: #fff; }
.shell-updated { color: var(--muted); font-size: 11px; white-space: nowrap; }
.shell-title { padding: 32px 0 18px; border-bottom: 1px solid var(--line); }
.shell-title h1 { margin: 0; font-size: 28px; line-height: 1.2; letter-spacing: -.02em; }
.shell-title p { margin: 7px 0 0; color: var(--muted); font-size: 12px; }
@media (max-width: 720px) {
  .shell-inner { flex-wrap: wrap; padding: 10px 16px; }
  .shell-nav { order: 3; flex-basis: 100%; }
  .shell-updated { display: none; }
  .shell-title { padding: 24px 0 14px; }
}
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

.shell-header { position: sticky; top: 0; z-index: 30; background: var(--surface); border-bottom: 1px solid var(--line); }
.shell-inner { max-width: 1680px; margin: 0 auto; min-height: 60px; padding: 0 24px; display: flex; align-items: center; gap: 20px; }
.shell-brand { display: flex; align-items: center; gap: 9px; flex-shrink: 0; color: var(--ink); text-decoration: none; }
.shell-mark { width: 32px; height: 32px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; background: var(--ink); color: #fff; font-size: 12px; }
.shell-brand b { display: block; font-size: 14px; letter-spacing: .04em; }
.shell-brand small { display: block; margin-top: 2px; color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.shell-nav { display: flex; align-items: center; gap: 4px; flex: 1; overflow-x: auto; }
.shell-nav a { padding: 7px 13px; border-radius: 999px; color: var(--muted); font-size: 12px; text-decoration: none; white-space: nowrap; }
.shell-nav a:hover { background: var(--paper); color: var(--ink); }
.shell-nav a.active { background: var(--ink); color: #fff; }
.shell-updated { color: var(--muted); font-size: 11px; white-space: nowrap; }
.shell-title { padding: 32px 0 18px; border-bottom: 1px solid var(--line); }
.shell-title h1 { margin: 0; font-size: 28px; line-height: 1.2; letter-spacing: -.02em; }
.shell-title p { margin: 7px 0 0; color: var(--muted); font-size: 12px; }
@media (max-width: 720px) {
  .shell-inner { flex-wrap: wrap; padding: 10px 16px; }
  .shell-nav { order: 3; flex-basis: 100%; }
  .shell-updated { display: none; }
  .shell-title { padding: 24px 0 14px; }
}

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
<header class="shell-header">
  <div class="shell-inner">
    <a class="shell-brand" href="./">
      <span class="shell-mark" aria-hidden="true">▶</span>
      <span><b>HEIPTV</b><small>河北联通 IPTV</small></span>
    </a>
    <nav class="shell-nav" aria-label="主导航">
      <a href="./">我的频道</a>
      <a class="active" href="sources.html">播放列表</a>
      <a href="logo/">频道 Logo</a>
      <a href="./#settings">设置</a>
      <a href="./#about">关于</a>
    </nav>
    <span class="shell-updated">更新于 $updated</span>
  </div>
</header>
<div class="wrap">
  <div class="shell-title">
    <h1>播放列表文本</h1>
    <p>直接查看生成的 M3U 文本，播放器使用的仍然是原始文件地址。</p>
  </div>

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
    <span><a href="./">我的频道</a></span>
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

# “我的频道”仪表盘模板。
DASHBOARD_TEMPLATE = string.Template("""<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>我的频道 · HEIPTV</title>
<script>
(function () {
  try {
    var pref = localStorage.getItem('heiptv-theme');
    var dark = pref === 'dark' || (!pref && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  } catch (e) {}
})();
</script>
<style>
:root {
  --bg: #f4f5f7;
  --surface: #ffffff;
  --surface-soft: #f7f8fa;
  --surface-muted: #eef1f4;
  --ink: #171a1f;
  --text: #2b3038;
  --muted: #6b7280;
  --subtle: #9aa3ad;
  --line: #e4e7eb;
  --line-strong: #cfd5dc;
  --on-ink: #ffffff;
  --blue: #1890ff;
  --blue-soft: #e6f4ff;
  --success: #16a34a;
  --success-soft: #e8f7ee;
  --danger: #dc2626;
  --danger-soft: #fef2f2;
  --warning: #d97706;
  --radius: 10px;
  --shadow: 0 8px 26px rgba(17, 24, 39, .08);
  --mono: "SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, "Liberation Mono", monospace;
}
[data-theme="dark"] {
  --bg: #101418;
  --surface: #191f25;
  --surface-soft: #20272e;
  --surface-muted: #252d35;
  --ink: #f1f5f8;
  --text: #d8e0e7;
  --muted: #9ba8b4;
  --subtle: #73808c;
  --line: #2b353e;
  --line-strong: #3a4650;
  --on-ink: #101418;
  --blue: #5aa9ff;
  --blue-soft: #142a3e;
  --success: #46d18a;
  --success-soft: #123224;
  --danger: #ff7b7b;
  --danger-soft: #35191b;
  --warning: #f5b34c;
  --shadow: 0 8px 26px rgba(0, 0, 0, .35);
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  font-size: 14px;
  line-height: 1.55;
}
a { color: inherit; }
button, input, select { font: inherit; }
button { -webkit-tap-highlight-color: transparent; }
button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }

.app-header {
  position: sticky; top: 0; z-index: 30;
  background: var(--surface);
  border-bottom: 1px solid var(--line);
}
.header-inner {
  max-width: 1680px; margin: 0 auto; min-height: 64px; padding: 0 24px;
  display: flex; align-items: center; gap: 22px;
}
.brand { display: flex; align-items: center; gap: 10px; text-decoration: none; flex-shrink: 0; }
.brand-icon {
  width: 36px; height: 36px; display: inline-flex; align-items: center; justify-content: center;
  border-radius: 9px; background: var(--ink); color: var(--on-ink); font-size: 14px;
}
.brand-name { display: flex; flex-direction: column; font-size: 15px; font-weight: 700; letter-spacing: .04em; line-height: 1.15; }
.brand-name small { color: var(--muted); font-size: 10px; font-weight: 500; letter-spacing: .08em; margin-top: 3px; }
.tabs { display: flex; align-items: center; gap: 4px; flex: 1; overflow-x: auto; scrollbar-width: none; }
.tabs::-webkit-scrollbar { display: none; }
.tab {
  flex-shrink: 0; padding: 8px 14px; border: 0; border-radius: 999px; background: transparent;
  color: var(--muted); font-size: 13px; font-weight: 500; text-decoration: none; cursor: pointer; white-space: nowrap;
}
.tab:hover { color: var(--ink); background: var(--surface-soft); }
.tab.active { color: var(--on-ink); background: var(--ink); }
.header-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.status-chip { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: 11px; white-space: nowrap; }
.status-chip i { width: 7px; height: 7px; border-radius: 50%; background: var(--success); }
.status-chip.offline i { background: var(--subtle); }
.btn {
  display: inline-flex; align-items: center; justify-content: center; min-height: 34px; padding: 0 12px;
  border: 1px solid var(--line-strong); border-radius: 6px; background: var(--surface); color: var(--ink);
  font-size: 12px; font-weight: 500; text-decoration: none; cursor: pointer;
}
.btn:hover { border-color: var(--ink); }
.btn.primary { background: var(--ink); border-color: var(--ink); color: var(--on-ink); }
.btn.primary:hover { opacity: .88; }
.btn[disabled] { opacity: .5; cursor: not-allowed; }
.icon-btn { width: 34px; height: 34px; display: inline-flex; align-items: center; justify-content: center; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); color: var(--text); cursor: pointer; }
.icon-btn:hover { border-color: var(--ink); }
.link-btn { border: 0; background: transparent; color: var(--muted); padding: 0; cursor: pointer; font-size: inherit; text-decoration: underline; text-underline-offset: 3px; }

.app-body { max-width: 1680px; margin: 0 auto; padding: 20px 24px 32px; display: grid; grid-template-columns: 248px minmax(0, 1fr); gap: 18px; align-items: start; }
.sidebar { position: sticky; top: 84px; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 16px 12px; max-height: calc(100vh - 104px); display: flex; flex-direction: column; }
.sidebar-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 0 4px 10px; }
.sidebar-head h2 { margin: 0; font-size: 14px; font-weight: 700; }
.sidebar-head span { color: var(--subtle); font-size: 11px; }
.search-box { display: flex; align-items: center; gap: 7px; margin: 0 4px 10px; padding: 0 9px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface-soft); }
.search-box svg { width: 14px; height: 14px; fill: none; stroke: var(--subtle); stroke-width: 1.8; flex-shrink: 0; }
.search-box input { width: 100%; height: 34px; border: 0; outline: 0; background: transparent; color: var(--text); font-size: 12px; }
.group-list { overflow-y: auto; padding: 2px 0; }
.group-item { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 10px; border: 0; border-radius: 6px; background: transparent; color: var(--muted); font-size: 13px; text-align: left; cursor: pointer; }
.group-item:hover { background: var(--surface-soft); color: var(--ink); }
.group-item.active { background: var(--ink); color: var(--on-ink); }
.group-item b { font-family: var(--mono); font-size: 11px; font-weight: 500; opacity: .8; }
.sidebar-foot { display: flex; flex-wrap: wrap; gap: 8px 12px; padding: 12px 4px 0; margin-top: auto; border-top: 1px solid var(--line); }
.sidebar-foot a { color: var(--muted); font-size: 11px; text-decoration: none; }
.sidebar-foot a:hover { color: var(--ink); }

.content { min-width: 0; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 4px 2px 16px; }
.page-head h1 { margin: 0; font-size: 25px; line-height: 1.25; letter-spacing: -.02em; }
.page-head h1 span { color: var(--muted); font-size: 14px; font-weight: 500; }
.page-head p { margin: 6px 0 0; color: var(--muted); font-size: 12px; max-width: 72em; }
.page-actions { display: flex; gap: 8px; flex-shrink: 0; }
.subscription-bar { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 12px 14px; display: grid; gap: 8px; }
.subscription-row { display: flex; align-items: center; gap: 9px; min-width: 0; }
.subscription-row label { width: 72px; flex-shrink: 0; color: var(--muted); font-size: 12px; }
.subscription-row select { width: 128px; flex-shrink: 0; height: 34px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface-soft); color: var(--text); padding: 0 8px; font-size: 12px; }
.subscription-row input { flex: 1; min-width: 0; height: 34px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface-soft); color: var(--muted); padding: 0 10px; font-family: var(--mono); font-size: 11px; }
.channels-section { padding-top: 18px; }
.list-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.list-head h2 { margin: 0; font-size: 17px; }
.list-head span { color: var(--muted); font-size: 12px; }
.channel-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.channel-card { display: flex; align-items: center; gap: 10px; min-width: 0; padding: 10px 11px; background: var(--surface); border: 1px solid var(--line); border-radius: 8px; }
.channel-card[hidden] { display: none; }
.channel-card:hover { border-color: var(--line-strong); }
.channel-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--success); flex-shrink: 0; }
.channel-dot.off { background: var(--subtle); opacity: .55; }
.channel-logo { width: 48px; height: 34px; flex-shrink: 0; display: flex; align-items: center; justify-content: center; overflow: hidden; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 4px; }
.channel-logo img { max-width: 100%; max-height: 100%; width: auto; height: auto; object-fit: contain; }
.logo-empty { display: none; color: var(--subtle); font-size: 10px; }
.channel-logo.missing img { display: none; }
.channel-logo.missing .logo-empty { display: block; }
.channel-main { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 3px; }
.channel-name { overflow: hidden; color: var(--ink); font-size: 13px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.channel-meta { display: flex; align-items: center; gap: 7px; min-width: 0; color: var(--subtle); font-size: 10px; }
.channel-tag { overflow: hidden; padding: 1px 5px; border: 1px solid var(--line); border-radius: 3px; color: var(--muted); text-overflow: ellipsis; white-space: nowrap; }
.channel-num { font-family: var(--mono); }
.play-btn { flex-shrink: 0; min-height: 29px; padding: 0 9px; border: 1px solid var(--line-strong); border-radius: 5px; background: var(--surface); color: var(--ink); font-size: 11px; font-weight: 500; cursor: pointer; }
.play-btn:hover { background: var(--ink); color: var(--on-ink); border-color: var(--ink); }
.play-btn[disabled] { opacity: .45; cursor: not-allowed; }
.empty { margin: 30px 0; padding: 34px; border: 1px dashed var(--line-strong); border-radius: var(--radius); color: var(--muted); text-align: center; font-size: 13px; }
.empty[hidden] { display: none; }
.app-footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 18px; margin-top: 28px; padding-top: 16px; border-top: 1px solid var(--line); color: var(--subtle); font-size: 11px; }

.player-modal, .modal { position: fixed; inset: 0; z-index: 60; display: flex; align-items: center; justify-content: center; padding: 18px; }
.player-modal[hidden], .modal[hidden] { display: none; }
.player-backdrop, .modal-backdrop { position: absolute; inset: 0; background: rgba(12, 17, 22, .72); }
.player-dialog { position: relative; display: flex; flex-direction: column; width: min(1100px, 100%); height: min(720px, 100%); overflow: hidden; background: #0a0f13; border: 1px solid var(--line-strong); border-radius: 10px; box-shadow: var(--shadow); }
.player-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 14px; background: var(--surface); color: var(--ink); font-size: 12px; }
.player-actions { display: flex; align-items: center; gap: 12px; }
.player-external { color: var(--muted); text-decoration: none; border-bottom: 1px solid var(--line); }
.player-external:hover { color: var(--ink); border-color: var(--ink); }
.player-close, .modal-close { border: 0; background: transparent; color: inherit; font-size: 22px; line-height: 1; cursor: pointer; padding: 0 2px; }
#player-frame { flex: 1; width: 100%; border: 0; background: #000; }
.modal-card { position: relative; width: min(900px, 100%); max-height: min(86vh, 900px); overflow: auto; background: var(--surface); border: 1px solid var(--line-strong); border-radius: 10px; box-shadow: var(--shadow); }
.modal-head { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 14px 18px; background: var(--surface); border-bottom: 1px solid var(--line); }
.modal-head h2 { margin: 0; font-size: 17px; }
.settings-body { padding: 16px 18px 20px; display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.setting-block { padding: 13px 14px; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 8px; }
.setting-block.wide { grid-column: 1 / -1; }
.setting-block h3 { margin: 0 0 8px; font-size: 13px; }
.setting-block p, .setting-block .hint { margin: 6px 0; color: var(--muted); font-size: 11px; }
.setting-block input { width: 100%; height: 34px; margin: 4px 0 8px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); color: var(--text); padding: 0 9px; font-size: 12px; }
.task-status { min-height: 34px; margin-bottom: 8px; color: var(--muted); font-size: 12px; }
.config-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.config-table th, .config-table td { padding: 5px 7px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
.config-table th { width: 180px; color: var(--muted); font-weight: 500; }
.config-table td { color: var(--text); font-family: var(--mono); font-size: 11px; word-break: break-all; }
.log-actions { margin-bottom: 8px; }
.log-output { max-height: 300px; overflow: auto; margin: 0; padding: 10px; background: #0b1218; color: #dbe7ee; border-radius: 6px; font-family: var(--mono); font-size: 11px; line-height: 1.6; white-space: pre-wrap; }
.about-body { padding: 18px; color: var(--muted); font-size: 13px; line-height: 1.8; }
.about-body h3 { color: var(--ink); margin: 16px 0 6px; font-size: 14px; }
.about-body h3:first-child { margin-top: 0; }
.about-body a { color: var(--blue); }
.toast { position: fixed; left: 50%; bottom: 26px; z-index: 80; transform: translateX(-50%); padding: 9px 16px; background: var(--ink); color: var(--on-ink); border-radius: 999px; font-size: 12px; box-shadow: var(--shadow); }
.toast[hidden] { display: none; }

@media (max-width: 1180px) {
  .channel-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 900px) {
  .header-inner { flex-wrap: wrap; gap: 10px; padding: 10px 16px; }
  .tabs { order: 3; flex-basis: 100%; }
  .app-body { padding: 14px 16px 24px; grid-template-columns: 1fr; }
  .sidebar { position: static; max-height: none; }
  .group-list { display: flex; flex-wrap: wrap; gap: 4px; overflow: visible; }
  .group-item { width: auto; }
  .sidebar-foot { margin-top: 0; }
  .status-chip { display: none; }
}
@media (max-width: 640px) {
  .page-head { flex-direction: column; }
  .page-head h1 { font-size: 22px; }
  .subscription-row { flex-wrap: wrap; }
  .subscription-row label { width: 100%; }
  .subscription-row select { width: 100%; }
  .subscription-row input { flex-basis: calc(100% - 60px); }
  .channel-grid { grid-template-columns: 1fr; }
  .settings-body { grid-template-columns: 1fr; }
  .setting-block.wide { grid-column: auto; }
  .modal { padding: 0; }
  .modal-card { max-height: 100vh; border-radius: 0; }
  .player-modal { padding: 0; }
  .player-dialog { width: 100%; height: 100%; border-radius: 0; }
  .header-actions .btn.primary { padding: 0 9px; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; }
}
</style>
</head>
<body data-player-base="$player_base">
<header class="app-header">
  <div class="header-inner">
    <a class="brand" href="./" aria-label="HEIPTV 首页">
      <span class="brand-icon" aria-hidden="true">▶</span>
      <span class="brand-name">HEIPTV<small>河北联通 IPTV</small></span>
    </a>
    <nav class="tabs" aria-label="主导航">
      <a class="tab active" href="./">我的频道</a>
      <a class="tab" href="sources.html">播放列表</a>
      <a class="tab" href="logo/">频道 Logo</a>
      <button class="tab" type="button" data-open-settings>设置</button>
      <button class="tab" type="button" data-open-about>关于</button>
    </nav>
    <div class="header-actions">
      <span class="status-chip" id="status-chip" title="最近一次生成时间"><i></i><span id="status-text">更新于 $updated</span></span>
      <button class="icon-btn" id="theme-toggle" type="button" aria-label="切换浅色/深色主题" title="切换主题">◐</button>
      $player_button
      <button class="btn primary" id="refresh-btn" type="button">立即刷新</button>
    </div>
  </div>
</header>

<div class="app-body">
  <aside class="sidebar">
    <div class="sidebar-head"><h2>频道分组</h2><span>$group_count 组</span></div>
    <label class="search-box">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg>
      <input id="channel-search" type="search" placeholder="搜索频道名或台号" autocomplete="off">
    </label>
    <div class="group-list" id="group-list">
      <button class="group-item active" type="button" data-group=""><span>全部频道</span><b>$channel_count</b></button>
      $group_items
    </div>
    <div class="sidebar-foot">
      <a href="sources.html">管理播放列表</a>
      <a href="logo/">Logo 预览</a>
      <a href="playlists.html">M3U 文本</a>
    </div>
  </aside>

  <main class="content">
    <section class="page-head">
      <div>
        <h1>我的频道 <span id="visible-count">（$channel_count）</span></h1>
        <p>共 $channel_count 个频道，$program_count 条节目单记录。点击频道“播放”打开 rtp2httpd 播放器；回看请在播放器节目单里选择已播出节目。</p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-open-settings>状态 / 设置</button>
      </div>
    </section>

    <section class="subscription-bar" aria-label="订阅地址">
      <div class="subscription-row">
        <label for="m3u-select">订阅地址</label>
        <select id="m3u-select">$m3u_options</select>
        <input id="m3u-url" type="text" readonly value="$primary_m3u">
        <button class="btn" type="button" data-copy-input="m3u-url">复制</button>
      </div>
      <div class="subscription-row">
        <label for="epg-url">EPG 节目单</label>
        <input id="epg-url" type="text" readonly value="$epg_url">
        <button class="btn" type="button" data-copy-input="epg-url">复制</button>
      </div>
    </section>

    <section class="channels-section" aria-live="polite">
      <div class="list-head"><h2 id="active-group-title">全部频道</h2><span id="list-count">$channel_count 个频道</span></div>
      <div class="channel-grid" id="channel-grid">
        $channel_cards
      </div>
      <p class="empty" id="empty" hidden>没有匹配的频道。</p>
    </section>

    <footer class="app-footer">
      <span>页面生成于 $updated</span>
      <span><button class="link-btn" type="button" data-open-about>关于 HEIPTV</button></span>
    </footer>
  </main>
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

<div class="modal" id="settings-modal" hidden>
  <div class="modal-backdrop" data-close-modal></div>
  <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="settings-title">
    <div class="modal-head"><h2 id="settings-title">设置与管理</h2><button type="button" class="modal-close" data-close-modal aria-label="关闭">×</button></div>
    <div class="settings-body">
      <section class="setting-block">
        <h3>任务状态</h3>
        <div class="task-status" id="task-status">正在读取…</div>
        <button class="btn primary" type="button" id="settings-refresh">立即刷新</button>
      </section>
      <section class="setting-block">
        <h3>管理令牌</h3>
        <p class="hint">在 .env 设置 ADMIN_TOKEN 并重启容器后，刷新和日志接口需要此令牌。令牌只保存在当前浏览器会话。</p>
        <input id="admin-token" type="password" autocomplete="off" placeholder="ADMIN_TOKEN">
        <button class="btn" type="button" id="save-token">保存令牌</button>
      </section>
      <section class="setting-block wide">
        <h3>配置</h3>
        <div id="config-table" class="config-table">正在读取…</div>
      </section>
      <section class="setting-block wide">
        <h3>日志</h3>
        <div class="log-actions"><button class="btn" type="button" id="load-logs">加载最近日志</button></div>
        <pre class="log-output" id="log-output" hidden></pre>
      </section>
    </div>
  </div>
</div>

<div class="modal" id="about-modal" hidden>
  <div class="modal-backdrop" data-close-modal></div>
  <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="about-title">
    <div class="modal-head"><h2 id="about-title">关于 HEIPTV</h2><button type="button" class="modal-close" data-close-modal aria-label="关闭">×</button></div>
    <div class="about-body">
      <p>HEIPTV 是一个自托管的河北联通 IPTV 工具集：获取频道与节目单，生成 M3U 和 EPG，提供频道预览和浏览器播放。</p>
      <h3>浏览器播放</h3>
      <p>播放器使用 rtp2httpd 的 <code>/player</code>，回看需要在播放器节目单里选择已播出节目。</p>
      <h3>数据与隐私</h3>
      <p>频道和回看地址可能包含运营商鉴权参数，请仅在授权范围内使用，不要把生成的 M3U 公开到外网。</p>
      <h3>项目地址</h3>
      <p><a href="https://github.com/qiangge1988/heiptv" target="_blank" rel="noopener">https://github.com/qiangge1988/heiptv</a></p>
      <h3>相关项目</h3>
      <p><a href="https://github.com/stackia/rtp2httpd" target="_blank" rel="noopener">rtp2httpd</a> · MIT License</p>
    </div>
  </div>
</div>

<div class="toast" id="toast" hidden></div>

<script>
(function () {
  var playerBase = document.body.getAttribute('data-player-base') || '';
  var cards = Array.prototype.slice.call(document.querySelectorAll('.channel-card'));
  var groupButtons = Array.prototype.slice.call(document.querySelectorAll('.group-item'));
  var searchInput = document.getElementById('channel-search');
  var activeGroup = '';
  var activeLabel = '全部频道';

  function applyFilter() {
    var query = (searchInput.value || '').trim().toLowerCase();
    var shown = 0;
    cards.forEach(function (card) {
      var matchGroup = !activeGroup || card.getAttribute('data-group') === activeGroup;
      var matchQuery = !query || (card.getAttribute('data-search') || '').indexOf(query) !== -1;
      var show = matchGroup && matchQuery;
      card.hidden = !show;
      if (show) { shown += 1; }
    });
    document.getElementById('visible-count').textContent = '（' + shown + '）';
    document.getElementById('list-count').textContent = shown + ' 个频道';
    document.getElementById('active-group-title').textContent = activeLabel;
    document.getElementById('empty').hidden = shown !== 0;
  }

  groupButtons.forEach(function (button) {
    button.addEventListener('click', function () {
      groupButtons.forEach(function (item) { item.classList.remove('active'); });
      button.classList.add('active');
      activeGroup = button.getAttribute('data-group') || '';
      var labelNode = button.querySelector('span');
      activeLabel = labelNode ? labelNode.textContent : '全部频道';
      applyFilter();
    });
  });
  searchInput.addEventListener('input', applyFilter);
  applyFilter();

  var toastTimer = null;
  function toast(message) {
    var node = document.getElementById('toast');
    node.textContent = message;
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { node.hidden = true; }, 2200);
  }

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

  function copyValue(value, button) {
    var absolute = new URL(value, window.location.href).href;
    var done = function () {
      toast('已复制：' + absolute);
      if (button) {
        var original = button.textContent;
        button.textContent = '已复制';
        setTimeout(function () { button.textContent = original; }, 1400);
      }
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(absolute).then(done, function () { fallbackCopy(absolute); done(); });
    } else {
      fallbackCopy(absolute);
      done();
    }
  }

  var m3uSelect = document.getElementById('m3u-select');
  var m3uInput = document.getElementById('m3u-url');
  if (m3uSelect && m3uInput) {
    m3uSelect.addEventListener('change', function () {
      m3uInput.value = m3uSelect.value;
    });
  }
  document.querySelectorAll('[data-copy-input]').forEach(function (button) {
    button.addEventListener('click', function () {
      var input = document.getElementById(button.getAttribute('data-copy-input'));
      if (input) { copyValue(input.value, button); }
    });
  });

  var themeToggle = document.getElementById('theme-toggle');
  function updateThemeButton() {
    var dark = document.documentElement.getAttribute('data-theme') === 'dark';
    themeToggle.setAttribute('aria-label', dark ? '切换到浅色主题' : '切换到深色主题');
    themeToggle.textContent = dark ? '☀' : '◐';
  }
  themeToggle.addEventListener('click', function () {
    var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('heiptv-theme', next); } catch (e) {}
    updateThemeButton();
  });
  updateThemeButton();

  function openModal(id) {
    document.getElementById(id).hidden = false;
    document.body.style.overflow = 'hidden';
    if (id === 'settings-modal') { loadStatus(); loadConfig(); }
  }
  function closeModals() {
    document.querySelectorAll('.modal').forEach(function (node) { node.hidden = true; });
    document.body.style.overflow = '';
    if (window.location.hash === '#settings' || window.location.hash === '#about') {
      try { history.replaceState(null, '', window.location.pathname + window.location.search); } catch (e) {}
    }
  }
  document.querySelectorAll('[data-open-settings]').forEach(function (button) {
    button.addEventListener('click', function () { openModal('settings-modal'); });
  });
  document.querySelectorAll('[data-open-about]').forEach(function (button) {
    button.addEventListener('click', function () { openModal('about-modal'); });
  });
  document.querySelectorAll('[data-close-modal]').forEach(function (node) {
    node.addEventListener('click', closeModals);
  });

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
    if (!playerBase) { toast('未配置 BOFANG_SERVER，无法打开播放器'); return; }
    var url = playerBase + '#' + encodeURIComponent(channel);
    lastPlayButton = button || null;
    playerTitle.textContent = channel;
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
  document.querySelectorAll('[data-close-player]').forEach(function (node) {
    node.addEventListener('click', closePlayer);
  });
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') { return; }
    if (!playerModal.hidden) { closePlayer(); }
    else { closeModals(); }
  });

  function getToken() {
    try { return sessionStorage.getItem('heiptv-admin-token') || ''; } catch (e) { return ''; }
  }
  function setToken(value) {
    try {
      if (value) { sessionStorage.setItem('heiptv-admin-token', value); }
      else { sessionStorage.removeItem('heiptv-admin-token'); }
    } catch (e) {}
  }
  async function api(path, options) {
    options = options || {};
    var headers = options.headers || {};
    var token = getToken();
    if (token) { headers['X-Admin-Token'] = token; }
    options.headers = headers;
    options.cache = 'no-store';
    var response = await fetch(path, options);
    var data = null;
    try { data = await response.json(); } catch (e) {}
    if (!response.ok) {
      var error = new Error((data && data.error) || ('HTTP ' + response.status));
      error.status = response.status;
      throw error;
    }
    return data || {};
  }

  var statusPoll = null;
  async function loadStatus() {
    try {
      var status = await api('/api/status?t=' + Date.now());
      var chip = document.getElementById('status-chip');
      chip.classList.remove('offline');
      var text = status.updated ? '更新于 ' + status.updated : '页面已生成';
      if (status.running && (status.running.iptv || status.running.logo)) {
        text = status.running.iptv ? '正在刷新频道…' : '正在下载 Logo…';
      }
      document.getElementById('status-text').textContent = text;
      var running = !!(status.running && (status.running.iptv || status.running.logo));
      document.getElementById('refresh-btn').disabled = running;
      document.getElementById('settings-refresh').disabled = running;
      var task = document.getElementById('task-status');
      if (task) {
        task.textContent = running ? '任务运行中，请稍候…' : '空闲 · 最近生成 ' + (status.updated || '未知');
      }
      return status;
    } catch (error) {
      var chip = document.getElementById('status-chip');
      chip.classList.add('offline');
      document.getElementById('status-text').textContent = '管理服务未连接';
      var task = document.getElementById('task-status');
      if (task) { task.textContent = '管理服务未连接，请确认 admin 服务已启动。'; }
      return null;
    }
  }

  async function startRefresh() {
    try {
      document.getElementById('refresh-btn').disabled = true;
      await api('/api/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      toast('刷新任务已启动');
      if (statusPoll) { clearInterval(statusPoll); }
      statusPoll = setInterval(async function () {
        var status = await loadStatus();
        if (status && !(status.running && (status.running.iptv || status.running.logo))) {
          clearInterval(statusPoll);
          statusPoll = null;
          toast('刷新完成，正在重新加载页面');
          setTimeout(function () { window.location.reload(); }, 900);
        }
      }, 3000);
    } catch (error) {
      document.getElementById('refresh-btn').disabled = false;
      if (error.status === 401 || error.status === 403) {
        openModal('settings-modal');
        toast('需要管理令牌，请在设置里填写 ADMIN_TOKEN');
      } else if (error.status === 409) {
        toast('已有刷新任务在运行');
      } else {
        toast('刷新失败：' + error.message);
      }
    }
  }
  document.getElementById('refresh-btn').addEventListener('click', startRefresh);
  document.getElementById('settings-refresh').addEventListener('click', startRefresh);

  async function loadConfig() {
    var container = document.getElementById('config-table');
    try {
      var data = await api('/api/config');
      var config = data.config || {};
      var keys = Object.keys(config);
      container.innerHTML = '';
      var table = document.createElement('table');
      table.className = 'config-table';
      keys.forEach(function (key) {
        var tr = document.createElement('tr');
        var th = document.createElement('th');
        th.textContent = key;
        var td = document.createElement('td');
        td.textContent = config[key];
        tr.appendChild(th);
        tr.appendChild(td);
        table.appendChild(tr);
      });
      container.appendChild(table);
      var tokenInput = document.getElementById('admin-token');
      if (tokenInput && !tokenInput.value) { tokenInput.value = getToken(); }
    } catch (error) {
      container.textContent = '管理服务未连接，无法读取配置。';
    }
  }

  document.getElementById('save-token').addEventListener('click', function () {
    setToken(document.getElementById('admin-token').value.trim());
    toast('令牌已保存到当前会话');
  });

  document.getElementById('load-logs').addEventListener('click', async function () {
    var pre = document.getElementById('log-output');
    try {
      var data = await api('/api/logs?lines=200');
      var parts = [];
      Object.keys(data.logs || {}).forEach(function (name) {
        parts.push('===== ' + name + ' =====');
        parts.push(data.logs[name] || '（暂无日志）');
      });
      pre.textContent = parts.join(String.fromCharCode(10)) || '（暂无日志）';
      pre.hidden = false;
    } catch (error) {
      if (error.status === 401 || error.status === 403) {
        openModal('settings-modal');
        toast('需要管理令牌才能查看日志');
      } else {
        toast('日志读取失败：' + error.message);
      }
    }
  });

  function openFromHash() {
    if (window.location.hash === '#settings') {
      openModal('settings-modal');
    } else if (window.location.hash === '#about') {
      openModal('about-modal');
    }
  }
  window.addEventListener('hashchange', openFromHash);
  openFromHash();

  loadStatus();
  setInterval(loadStatus, 15000);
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
                fcc_ip = re.search(r'ChannelFCCIP="(.*?)"', channel_config)
                fcc_port = re.search(r'ChannelFCCPort="(.*?)"', channel_config)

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

                # 提取 FCC 服务器地址（IP:端口）
                fcc_server = ""
                if fcc_ip and fcc_port:
                    fcc_ip_val = fcc_ip.group(1).strip()
                    fcc_port_val = fcc_port.group(1).strip()
                    if re.fullmatch(r'[0-9a-fA-F:.]+', fcc_ip_val) and fcc_port_val.isdigit():
                        fcc_server = f'{fcc_ip_val}:{fcc_port_val}'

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
                        igmp_url,
                        fcc_server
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

    def _fcc_params(self, fcc_server):
        """返回直播 URL 需要追加的 FCC 查询参数；无需 FCC 时返回空字符串。"""
        if not fcc_server or not self.config.FccEnabled:
            return ''
        params = f'fcc={fcc_server}'
        # 端口 8027 为华为 FCC 协议，其余按 rtp2httpd 默认的电信协议处理
        if fcc_server.rsplit(':', 1)[-1] == '8027':
            params += '&fcc-type=huawei'
        return params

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
                for index, (_, channelID, channelname, userchannelID, _, _, _, _)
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
        self.generate_Replaym3u(channeldata)
        self.generate_LanLivem3u(channeldata)
        self.generate_iptvm3u(channeldata)
        self.generate_NetLivem3u(channeldata)
        self.generate_NetReplaym3u(channeldata)
        self.generate_LanReplaym3u(channeldata)
        self.generate_Ku9m3u(channeldata)

        # 生成节目单文件
        self.generate_playlist(playlistdata)
        self.generate_playlistgz()

        # 生成 Web 首页、播放列表管理页、Logo 预览、频道列表和 M3U 预览
        self.generate_index(channeldata, playlistdata)
        self.generate_sources_page(channeldata, playlistdata)
        self.generate_logo_index(channeldata)
        self.generate_channel_index(channeldata)
        self.generate_playlist_preview()
        self.generate_status(channeldata, playlistdata)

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

    def generate_Replaym3u(self, channeldata):
        """生成普通回看 M3U（append 写法，不兼容 rtp2httpd 回看）。"""
        file_path = os.path.join(self.config.web_path, self.config.Replay_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'
        self._write_m3u_file(
            file_path,
            self._generate_m3u_content(channeldata, epg_url, is_replay=True),
            "普通回看"
        )

    def generate_iptvm3u(self, channeldata):
        """生成IPTV M3U文件"""
        file_path = os.path.join(self.config.web_path, self.config.iptv_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, _, igmpurl, fccserver in channeldata:
                    if igmpurl:
                        fcc_params = self._fcc_params(fccserver)
                        lanliveurl = f"rtp://{igmpurl}/?{fcc_params}" if fcc_params else f"rtp://{igmpurl}"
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
                for _, _, channelname, userchannelID, group_title, _, igmpurl, fccserver in channeldata:
                    if igmpurl:
                        netliveurl = f"http://{self.config.NetServer}:{self.config.LivePort}/udp/{igmpurl}"
                        fcc_params = self._fcc_params(fccserver)
                        if fcc_params:
                            netliveurl += f'?{fcc_params}'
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
                for _, _, channelname, userchannelID, group_title, rtspurl, _, _ in channeldata:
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

    def generate_LanReplaym3u(self, channeldata):
        """生成内网回看 M3U：完整 catchup-source，兼容 rtp2httpd 回看。"""
        file_path = os.path.join(self.config.web_path, self.config.LanReplay_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, rtspurl, _, _ in channeldata:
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
            logging.info(f'内网回看 M3U 已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成内网回看 M3U 失败: {e}')

    def generate_Ku9m3u(self, channeldata):
        """生成酷9专用直播+回看 M3U：HTTP 直播主地址 + 完整 RTSP catchup-source。"""
        file_path = os.path.join(self.config.web_path, self.config.Ku9_name)
        epg_url = f'http://{self.config.LanServer}:{self.config.WebPort}/{self.config.playlistgz}'

        try:
            with self._atomic_open(file_path) as f:
                f.write(f'#EXTM3U name="河北联通IPTV" x-tvg-url="{epg_url}"\n')
                for _, _, channelname, userchannelID, group_title, rtspurl, igmpurl, fccserver in channeldata:
                    if not rtspurl or not igmpurl:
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
                    live_url = f'http://{self.config.BofangServer}:{self.config.LivePort}/udp/{igmpurl}'
                    fcc_params = self._fcc_params(fccserver)
                    if fcc_params:
                        live_url += f'?{fcc_params}'
                    channellogo = f"http://{self.config.LanServer}:{self.config.WebPort}/logo/{userchannelID}.png"

                    f.write(
                        f'#EXTINF:-1 tvg-id="{userchannelID}" tvg-name="{channelname}" '
                        f'tvg-logo="{channellogo}" group-title="{group_title}" '
                        f'catchup="default" catchup-source="{catchup_source}",{channelname}\n'
                    )
                    f.write(f'{live_url}\n')
            logging.info(f'酷9 直播+回看 M3U 已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成酷9 M3U 失败: {e}')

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

    def _render_dashboard_group(self, group_name, count):
        escaped = html.escape(group_name)
        return (
            f'<button class="group-item" type="button" data-group="{escaped}">'
            f'<span>{escaped}</span><b>{count}</b></button>'
        )

    def _render_dashboard_channel(self, channel, player_url):
        _, _, channelname, user_channel_id, group_title, _, _, _ = channel
        user_channel_id = str(user_channel_id)
        number = f'{int(user_channel_id):03d}' if user_channel_id.isdigit() else user_channel_id
        name_html = html.escape(channelname)
        group_html = html.escape(group_title)
        search_html = html.escape(
            f'{channelname} {user_channel_id} {number} {group_title}'.lower()
        )
        filename = f'{user_channel_id}.png'
        logo_exists = os.path.isfile(os.path.join(self.config.web_path, 'logo', filename))
        logo_class = 'channel-logo'
        dot_class = 'channel-dot' if logo_exists else 'channel-dot off'
        dot_title = 'Logo 已就绪' if logo_exists else 'Logo 未下载'
        if player_url:
            play_html = (
                f'<button class="play-btn" type="button" data-play-channel="{name_html}" '
                f'aria-label="播放 {name_html}">播放</button>'
            )
        else:
            play_html = '<button class="play-btn" type="button" disabled>未配置</button>'
        return (
            f'<article class="channel-card" data-group="{group_html}" data-search="{search_html}">'
            f'<span class="{dot_class}" title="{dot_title}"></span>'
            f'<span class="{logo_class}">'
            f'<img src="logo/{html.escape(filename)}" alt="{name_html}" loading="lazy" decoding="async" '
            'onload="var d=this.closest(\'.channel-card\'); if(d){d.querySelector(\'.channel-dot\').classList.remove(\'off\');}" '
            'onerror="this.parentNode.classList.add(\'missing\'); var d=this.closest(\'.channel-card\'); if(d){d.querySelector(\'.channel-dot\').classList.add(\'off\');}">'
            '<span class="logo-empty">无</span>'
            '</span>'
            '<span class="channel-main">'
            f'<span class="channel-name" title="{name_html}">{name_html}</span>'
            '<span class="channel-meta">'
            f'<span class="channel-tag">{group_html}</span>'
            f'<span class="channel-num">{html.escape(number)}</span>'
            '</span></span>'
            f'{play_html}'
            '</article>'
        )

    def generate_index(self, channeldata, playlistdata):
        """生成“我的频道”首页。"""
        file_path = os.path.join(self.config.web_path, 'index.html')
        groups = {}
        for channel in channeldata:
            if len(channel) >= 7:
                groups.setdefault(channel[4], []).append(channel)

        channel_count = sum(len(items) for items in groups.values())
        program_count = 0
        for item in playlistdata:
            if len(item) < 4:
                continue
            for day in item[3] or []:
                program_count += len(day)

        player_url = self._player_url()
        player_button = (
            f'<a class="btn" href="{html.escape(player_url)}" target="_blank" rel="noopener">打开播放器</a>'
            if player_url else ''
        )
        m3u_options = [
            (self.config.LanLive_name, '内网直播'),
            (self.config.LanReplay_name, '内网回看'),
            (self.config.Replay_name, '普通回看'),
            (self.config.Ku9_name, '酷9 直播+回看'),
            (self.config.NetLive_name, '外网直播'),
            (self.config.NetReplay_name, '外网回看'),
            (self.config.iptv_name, '组播源'),
        ]
        options_html = ''.join(
            f'<option value="{html.escape(name)}"'
            f'{" selected" if name == self.config.LanLive_name else ""}>'
            f'{html.escape(label)}</option>'
            for name, label in m3u_options
        )

        page = DASHBOARD_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            channel_count=channel_count,
            program_count=program_count,
            group_count=len(groups),
            group_items=''.join(
                self._render_dashboard_group(name, len(items))
                for name, items in groups.items()
            ),
            channel_cards='\n'.join(
                self._render_dashboard_channel(channel, player_url)
                for channel in channeldata
                if len(channel) >= 7
            ),
            m3u_options=options_html,
            primary_m3u=html.escape(self.config.LanLive_name),
            epg_url=html.escape(self.config.playlistgz),
            player_base=html.escape(player_url),
            player_button=player_button,
        )

        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'我的频道首页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成我的频道首页失败: {e}')

    def generate_status(self, channeldata, playlistdata):
        """生成管理接口和页面共用的状态快照。"""
        groups = Counter(channel[4] for channel in channeldata if len(channel) > 4)
        program_count = 0
        for item in playlistdata:
            if len(item) < 4:
                continue
            for day in item[3] or []:
                program_count += len(day)

        files = {}
        for name in (
            self.config.LanLive_name,
            self.config.LanReplay_name,
            self.config.Replay_name,
            self.config.Ku9_name,
            self.config.NetLive_name,
            self.config.NetReplay_name,
            self.config.iptv_name,
            self.config.playlistgz,
        ):
            files[name] = self._file_meta(name)

        status = {
            'updated': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'channel_count': len(channeldata),
            'program_count': program_count,
            'group_count': len(groups),
            'player_url': self._player_url(),
            'files': files,
            'schedule': {
                'iptv': '01:00 / 13:00',
                'logo': '01:01 / 13:01',
            },
        }
        file_path = os.path.join(self.config.web_path, self.config.status_name)
        try:
            with self._atomic_open(file_path) as f:
                json.dump(status, f, ensure_ascii=False, indent=2)
            logging.info(f'状态快照已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成状态快照失败: {e}')

    def _custom_playlist_names(self):
        """列出用户自己放在 Web 根目录的 m3u/m3u8 文件。"""
        known = {
            self.config.LanLive_name,
            self.config.Replay_name,
            self.config.NetLive_name,
            self.config.NetReplay_name,
            self.config.LanReplay_name,
            self.config.Ku9_name,
            self.config.iptv_name,
            'Rtp2httpdReplay.m3u',  # 旧版本文件名，避免残留文件被当成自定义列表
            'RtpReplay.m3u',        # 上一版文件名
        }
        try:
            names = os.listdir(self.config.web_path)
        except OSError:
            return []
        return sorted(
            name for name in names
            if not name.startswith('.')
            and name.lower().endswith(('.m3u', '.m3u8'))
            and name not in known
        )

    def generate_sources_page(self, channeldata, playlistdata):
        """生成播放列表管理页，汇总 M3U、节目单和频道统计。"""
        file_path = os.path.join(self.config.web_path, 'sources.html')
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
                '内网回看', '完整 catchup-source，兼容 rtp2httpd 回看。',
                self.config.LanReplay_name, '内网', 'blue'
            ),
            self._render_playlist_card(
                '普通回看', '相对 catchup（append）写法，不兼容 rtp2httpd 回看。',
                self.config.Replay_name, '普通', 'slate'
            ),
            self._render_playlist_card(
                '酷9 直播+回看', '酷9 专用：HTTP 直播 + 完整 RTSP catchup-source。',
                self.config.Ku9_name, '酷9', 'teal'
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
        ]
        for name in self._custom_playlist_names():
            title = os.path.splitext(name)[0] or name
            cards.append(
                self._render_playlist_card(
                    title, '你自己放入的自定义 M3U 播放列表。',
                    name, '自定义', 'slate'
                )
            )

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

        page = INDEX_TEMPLATE.substitute(
            updated=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            channel_count=len(channeldata),
            program_count=program_count,
            group_count=len(groups),
            playlist_cards='\n'.join(cards),
            epg_card=epg_card,
        )

        try:
            with self._atomic_open(file_path) as f:
                f.write(page)
            logging.info(f'播放列表管理页已生成：{file_path}')
        except Exception as e:
            logging.error(f'生成播放列表管理页失败: {e}')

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
            (self.config.Replay_name, '普通回看'),
            (self.config.Ku9_name, '酷9 直播+回看'),
            (self.config.NetLive_name, '外网直播'),
            (self.config.NetReplay_name, '外网回看'),
            (self.config.iptv_name, '组播源'),
        ]
        for name in self._custom_playlist_names():
            playlists.append((name, os.path.splitext(name)[0] or name))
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
            except (OSError, UnicodeError):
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
        preview_href = html.escape('playlists.html?file=' + quote(filename))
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
            f'<a class="btn" href="{preview_href}">预览</a>'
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
        _, _, channelname, user_channel_id, group_title, _, _, _ = channel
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
        _, _, channelname, user_channel_id, group_title, _, _, _ = channel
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

        for _, _, channelname, userchannelID, group_title, rtspurl, igmpurl, fccserver in channeldata:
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
                    fcc_params = self._fcc_params(fccserver)
                    if fcc_params:
                        lanliveurl += f'?{fcc_params}'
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
            _, _, channelname, _, _, rtspurl, _, _ = channeldata[i]
            logging.info(f"频道{i+1}: {channelname}")
            logging.info(f"  RTSP地址: {rtspurl[:200]}")

        # 获取节目单数据
        playlistdata = iptv_service.get_playlist_data(channeldata)

        # 标准化快照 + EPG 覆盖保护：上游偶发空数据时不覆盖上一版可用文件
        snapshot = subscriptions.build_snapshot(channeldata, playlistdata)
        snap_path = heiptv_env.snapshot_path(config.web_path)
        previous = subscriptions.load_snapshot(snap_path)
        if (previous and previous.get('program_count', 0) > 0
                and snapshot['program_count'] < previous['program_count'] * 0.5):
            logging.error(
                "节目单条数异常减少（上一版 %s，本次 %s），中止本次生成并保留旧文件",
                previous.get('program_count'), snapshot['program_count'])
            return

        # 生成所有文件（旧产物保持原有生成方式）
        iptv_service.generate_all_files(channeldata, playlistdata)

        # 保存快照（供离线重渲染与前端 API 使用）
        try:
            subscriptions.save_snapshot(snap_path, snapshot)
        except OSError as e:
            logging.error("保存快照失败: %s", e)

        # 自定义分组布局：首次运行自动生成种子，已有 layout.json 无效时不覆盖
        layout_file = heiptv_env.layout_path()
        layout, layout_err = grouping.load_layout_file(layout_file)
        layout_warning = ''
        if layout is None:
            layout = grouping.seed_layout(snapshot['channels'])
            if layout_err:
                layout_warning = 'layout.json 无效，已使用默认种子：%s' % layout_err
                logging.error(layout_warning)
            else:
                try:
                    layout, save_err = grouping.save_layout_file(layout_file, layout)
                    if save_err:
                        layout_warning = 'layout.json 保存失败：%s' % save_err
                        layout = grouping.seed_layout(snapshot['channels'])
                    else:
                        logging.info("已生成自定义分组种子：%s", layout_file)
                except OSError as e:
                    layout_warning = 'layout.json 保存失败：%s' % e
                    layout = grouping.seed_layout(snapshot['channels'])
                    logging.error(layout_warning)

        # 生成并校验新增订阅产物（Smart/Mine、FongMi、TVBox、按天 EPG 等）
        render_result = subscriptions.render_and_publish(
            snapshot,
            subscriptions.options_from_env(),
            layout,
            config.web_path,
            config.web_path,
            layout_error=layout_warning,
        )
        if render_result.get('ok'):
            logging.info("新增订阅产物已发布：%s", render_result.get('stats'))
        else:
            logging.error("新增订阅产物生成失败，保留旧文件：%s", render_result.get('errors'))

        # 输出结果信息
        logging.info("所有文件生成完成！")
        logging.info(f"生成的节目单文件:")
        logging.info(f"  - 原始XML文件: {os.path.join(config.web_path, config.playlist)}")
        logging.info(f"  - 压缩文件: {os.path.join(config.web_path, config.playlistgz)}")
        logging.info(f"生成的M3U文件:")
        logging.info(f"  - 内网直播: {os.path.join(config.web_path, config.LanLive_name)}")
        logging.info(f"  - 内网回看: {os.path.join(config.web_path, config.LanReplay_name)}")
        logging.info(f"  - 普通回看: {os.path.join(config.web_path, config.Replay_name)}")
        logging.info(f"  - 酷9 直播+回看: {os.path.join(config.web_path, config.Ku9_name)}")
        logging.info(f"  - 外网直播: {os.path.join(config.web_path, config.NetLive_name)}")
        logging.info(f"  - 外网回看: {os.path.join(config.web_path, config.NetReplay_name)}")
        logging.info(f"  - 我的频道首页: {os.path.join(config.web_path, 'index.html')}")
        logging.info(f"  - 播放列表管理页: {os.path.join(config.web_path, 'sources.html')}")
        logging.info(f"  - Logo 预览页: {os.path.join(config.web_path, 'logo', 'index.html')}")
        logging.info(f"  - 频道列表: {os.path.join(config.web_path, 'channels', 'index.html')}")
        logging.info(f"  - M3U 预览页: {os.path.join(config.web_path, 'playlists.html')}")
        logging.info(f"  - 状态快照: {os.path.join(config.web_path, config.status_name)}")

    except Exception as e:
        logging.error(f"程序执行出错: {e}")
        traceback.print_exc()

if __name__ == '__main__':
    main()
