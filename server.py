#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HEIPTV 单一 Python HTTP 服务（方案 B）。

一个进程同时负责：
  - 新前端静态资源（/、/ui/*）
  - 旧页面与订阅产物等静态文件（/channels/、/logo/、/sources.html、*.m3u ...）
  - JSON API（/api/status、/api/channels、/api/programs、/api/layout、/api/subscriptions 等）
  - FongMi 按天节目单（/epg/<频道ID>/<YYYY-MM-DD>.json）
  - 进程内定时任务（每天 01:00 / 13:00 抓取，01:01 / 13:01 下载 Logo）

不再依赖 lighttpd、supervisord、admin.py、starttask.py。
"""

import argparse
import fcntl
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

import heiptv_env

load_dotenv(heiptv_env.env_file())

import grouping  # noqa: E402
import subscriptions  # noqa: E402

TZ8 = timezone(timedelta(hours=8))


def admin_token():
    """运行时读取管理令牌（页面保存 ADMIN_TOKEN 后立即生效）。"""
    return (os.getenv('ADMIN_TOKEN') or '').strip()

# 旧产物 + 新产物中需要展示大小的文件
STATUS_FILES = (
    'LanLive.m3u', 'LanReplay.m3u', 'Replay.m3u', 'Ku9.m3u',
    'NetLive.m3u', 'NetReplay.m3u', 'iptv.m3u',
    'Smart.m3u', 'SmartLive.m3u', 'SmartReplay.m3u',
    'Mine.m3u', 'MineLive.m3u', 'MineReplay.m3u',
    'fongmi.json', 'tvbox.json', 'channels.json', 'programs.json',
    'PL.xml.gz',
)

CONFIG_KEYS = [
    'IPTV_SERVER', 'RTSP_SERVER_IP', 'USER_ID',
    'LAN_SERVER', 'BOFANG_SERVER', 'NET_SERVER',
    'WEB_PORT', 'LIVE_PORT', 'REPLAY_PORT', 'FCC_ENABLED',
    'WEB_PATH', 'LOGO_PATH',
]

SECRET_KEYS = {
    'USER_ID', 'AUTHENTICATOR', 'USER_TOKEN', 'STB_ID', 'MAC',
    'STB_VERSION', 'AREA_ID', 'USER_TOKEN_SERVICE', 'TEMP_KEY',
    'STB_ID_SHORT', 'ADMIN_TOKEN', 'RTSP_PROXY_TARGET', 'RTSP_PROXY_BAD_TARGET',
}

# 页面上可直接修改的参数（写入 .env，保存后立即生效；WEB_PORT / 路径等系统项不在此列）
CONFIG_FIELDS = [
    {'group': '网络与播放', 'key': 'LAN_SERVER', 'label': '内网服务器地址 LAN_SERVER',
     'hint': '部署本项目的服务器 IP 或域名（页面链接与 M3U 地址使用）'},
    {'group': '网络与播放', 'key': 'BOFANG_SERVER', 'label': 'rtp2httpd 地址 BOFANG_SERVER',
     'hint': '组播转单播与浏览器播放器所在设备 IP'},
    {'group': '网络与播放', 'key': 'NET_SERVER', 'label': '外网域名 NET_SERVER',
     'hint': '可选，旧外网清单使用'},
    {'group': '网络与播放', 'key': 'LIVE_PORT', 'label': '直播端口 LIVE_PORT', 'type': 'port',
     'hint': 'rtp2httpd 直播端口，默认 5140'},
    {'group': '网络与播放', 'key': 'REPLAY_PORT', 'label': '回看端口 REPLAY_PORT', 'type': 'port',
     'hint': '回看端口，默认 554'},
    {'group': '网络与播放', 'key': 'RTSP_SERVER_IP', 'label': 'RTSP 服务器 IP RTSP_SERVER_IP',
     'hint': '替换抓包 RTSP 地址中的服务器 IP'},
    {'group': '网络与播放', 'key': 'FCC_ENABLED', 'label': 'FCC 快速换台', 'type': 'bool',
     'hint': '开启后直播 / 回看地址附加 FCC 快速换台参数'},
    {'group': '定时任务', 'key': 'UPDATE_TIMES', 'label': '自动更新时间 UPDATE_TIMES',
     'hint': '每天执行时间，多个用英文逗号分隔，如 01:00,13:00；Logo 在每次后 1 分钟下载'},
    {'group': '管理', 'key': 'ADMIN_TOKEN', 'label': '管理令牌 ADMIN_TOKEN', 'secret': True,
     'hint': '刷新、日志、分组保存需要；留空保持不变；首次保存请填写'},
    {'group': '河北联通鉴权', 'key': 'IPTV_SERVER', 'label': 'IPTV_SERVER',
     'hint': '抓包得到的 IPTV 服务器地址，例如 http://10.x.x.x:8080'},
    {'group': '河北联通鉴权', 'key': 'USER_ID', 'label': 'USER_ID', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'AUTHENTICATOR', 'label': 'AUTHENTICATOR', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'USER_TOKEN', 'label': 'USER_TOKEN', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'STB_ID', 'label': 'STB_ID', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'MAC', 'label': 'MAC', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'STB_VERSION', 'label': 'STB_VERSION', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'AREA_ID', 'label': 'AREA_ID', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'USER_TOKEN_SERVICE', 'label': 'USER_TOKEN_SERVICE', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'TEMP_KEY', 'label': 'TEMP_KEY', 'secret': True},
    {'group': '河北联通鉴权', 'key': 'STB_ID_SHORT', 'label': 'STB_ID_SHORT', 'secret': True},
]
EDITABLE_CONFIG_KEYS = tuple(field['key'] for field in CONFIG_FIELDS)
SECRET_CONFIG_KEYS = {field['key'] for field in CONFIG_FIELDS if field.get('secret')}
PORT_CONFIG_RANGES = {'LIVE_PORT': (1, 65535), 'REPLAY_PORT': (1, 65535)}
DEFAULT_UPDATE_TIMES = '01:00,13:00'
MAX_UPDATE_TIMES = 24


def normalize_update_times(value):
    """规范化 UPDATE_TIMES，返回 (逗号分隔的排序时间去重字符串, 错误信息)。"""
    raw = (value or '').replace('，', ',')
    parts = [part.strip() for part in raw.split(',') if part.strip()]
    if not parts:
        return None, 'UPDATE_TIMES 至少需要一个时间（HH:MM），如 01:00,13:00'
    result = []
    for part in parts:
        match = re.fullmatch(r'(\d{1,2}):(\d{2})', part)
        if not match:
            return None, '更新时间格式应为 HH:MM：%s' % part
        hour, minute = int(match.group(1)), int(match.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None, '更新时间超出范围：%s' % part
        result.append('%02d:%02d' % (hour, minute))
    result = sorted(set(result))
    if len(result) > MAX_UPDATE_TIMES:
        return None, '更新时间不能超过 %d 个' % MAX_UPDATE_TIMES
    return ','.join(result), ''


def update_times(env_value=None):
    raw = env_value if env_value is not None else os.getenv('UPDATE_TIMES', DEFAULT_UPDATE_TIMES)
    normalized, err = normalize_update_times(raw)
    if err:
        normalized, _ = normalize_update_times(DEFAULT_UPDATE_TIMES)
    return normalized.split(',')


def shift_hhmm(hhmm, minutes=1):
    hour, minute = [int(x) for x in hhmm.split(':')]
    total = (hour * 60 + minute + minutes) % 1440
    return '%02d:%02d' % (total // 60, total % 60)


def logo_times(times):
    return sorted(set(shift_hhmm(item) for item in times))


def schedule_summary():
    times = update_times()
    return {'iptv': ' / '.join(times), 'logo': ' / '.join(logo_times(times))}

LOCK_FILES = {
    'iptv': os.getenv('HEIPTV_IPTV_LOCK', '/tmp/heiptv-iptv.lock'),
    'logo': os.getenv('HEIPTV_LOGO_LOCK', '/tmp/heiptv-logo.lock'),
}

REFRESH_LOCK = threading.Lock()
_SNAPSHOT_CACHE = {'key': None, 'data': None}
_SNAPSHOT_LOCK = threading.Lock()

MIME_BY_EXT = {
    '.m3u': 'application/vnd.apple.mpegurl; charset=utf-8',
    '.m3u8': 'application/vnd.apple.mpegurl; charset=utf-8',
    '.xml': 'application/xml; charset=utf-8',
    '.gz': 'application/gzip',
    '.json': 'application/json; charset=utf-8',
    '.html': 'text/html; charset=utf-8',
    '.htm': 'text/html; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
    '.csv': 'text/csv; charset=utf-8',
    '.png': 'image/png',
    '.svg': 'image/svg+xml',
    '.ico': 'image/x-icon',
    '.js': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
}

STATIC_EXTS = set(MIME_BY_EXT) | {'.jpg', '.jpeg', '.webp', '.woff2'}


# ---------------------------------------------------------------- 路径与日志

def web_root():
    return heiptv_env.web_path()


def config_dir():
    return heiptv_env.config_dir()


def log_dir():
    return heiptv_env.log_dir()


def _script_path(filename):
    env_key = 'HEIPTV_IPTV_SCRIPT' if filename == 'iptv.py' else 'HEIPTV_LOGO_SCRIPT'
    explicit = (os.getenv(env_key) or '').strip()
    if explicit:
        return explicit
    candidate = os.path.join(config_dir(), filename)
    if os.path.isfile(candidate):
        return candidate
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


def iptv_script():
    return _script_path('iptv.py')


def logo_script():
    return _script_path('getlogo.py')


def _log_files():
    base = log_dir()
    return {
        '频道任务': os.getenv('HEIPTV_IPTV_LOG') or os.getenv('ADMIN_IPTV_LOG')
                 or os.path.join(base, 'iptv.log'),
        'Logo 任务': os.getenv('HEIPTV_LOGO_LOG') or os.getenv('ADMIN_LOGO_LOG')
                  or os.path.join(base, 'getlogo.log'),
        '服务日志': os.getenv('HEIPTV_SERVER_LOG') or os.path.join(base, 'server.log'),
        '手动刷新': os.getenv('HEIPTV_REFRESH_LOG') or os.getenv('ADMIN_LOG')
                 or os.path.join(base, 'refresh.log'),
    }


def setup_logging():
    os.makedirs(log_dir(), exist_ok=True)
    handlers = [logging.StreamHandler(sys.stdout)]
    try:
        handlers.append(logging.FileHandler(
            os.getenv('HEIPTV_SERVER_LOG') or os.path.join(log_dir(), 'server.log'),
            encoding='utf-8'))
    except OSError:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=handlers,
    )


def _append_refresh_log(message):
    try:
        path = _log_files()['手动刷新']
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write('[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), message))
    except OSError:
        pass


def _format_size(size):
    if size is None:
        return '待生成'
    if size < 1024:
        return '%d B' % size
    value = float(size)
    for unit in ('KB', 'MB', 'GB'):
        value /= 1024
        if value < 1024 or unit == 'GB':
            return '%.1f %s' % (value, unit)
    return '%.1f GB' % value


def _file_meta(name, base=None):
    path = os.path.join(base or web_root(), name)
    try:
        stat = os.stat(path)
    except OSError:
        return {'exists': False, 'size': None, 'size_text': '待生成',
                'updated': '', 'mtime': 0}
    return {
        'exists': True,
        'size': stat.st_size,
        'size_text': _format_size(stat.st_size),
        'updated': time.strftime('%Y-%m-%d %H:%M', time.localtime(stat.st_mtime)),
        'mtime': stat.st_mtime,
    }


# ---------------------------------------------------------------- 快照与布局

def _snapshot_file():
    return heiptv_env.snapshot_path(web_root())


def _layout_file():
    return heiptv_env.layout_path()


def get_snapshot():
    path = _snapshot_file()
    try:
        stat = os.stat(path)
        key = (path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None
    with _SNAPSHOT_LOCK:
        if _SNAPSHOT_CACHE['key'] == key:
            return _SNAPSHOT_CACHE['data']
    data = subscriptions.load_snapshot(path)
    with _SNAPSHOT_LOCK:
        _SNAPSHOT_CACHE['key'] = key
        _SNAPSHOT_CACHE['data'] = data
    return data


def current_layout(snapshot):
    """返回 (layout, error, seeded)。不写文件。"""
    layout, err = grouping.load_layout_file(_layout_file())
    if layout is not None:
        return layout, '', False
    channels = (snapshot or {}).get('channels') or []
    seed = grouping.seed_layout(channels)
    if err:
        return seed, 'layout.json 无效，已使用默认种子：%s' % err, True
    return seed, '', True


def _layout_preview(snapshot, layout):
    channels = (snapshot or {}).get('channels') or []
    groups, stats = grouping.group_channels(channels, 'mine', layout)
    return {
        'groups': [{'id': g['id'], 'title': g['title'], 'count': len(g['channels']),
                    'channel_ids': [str(ch['id']) for ch in g['channels']]}
                   for g in groups],
        'stats': stats,
    }


def _player_url(options):
    host = subscriptions._strip_scheme(options.get('bofang_server'))
    if not host:
        return ''
    return 'http://%s:%s/player' % (host, options.get('live_port') or '5140')


# ---------------------------------------------------------------- 状态/配置/日志

def task_running(name):
    path = LOCK_FILES.get(name)
    if not path or not os.path.exists(path):
        return False
    try:
        with open(path, 'a+') as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lock_file, fcntl.LOCK_UN)
                return False
            except BlockingIOError:
                return True
    except OSError:
        return False


def read_status():
    root = web_root()
    status = {}
    try:
        with open(os.path.join(root, 'status.json'), 'r', encoding='utf-8') as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}

    snapshot = get_snapshot()
    if snapshot:
        status['channel_count'] = snapshot.get('channel_count', len(snapshot.get('channels') or []))
        status['program_count'] = snapshot.get('program_count', 0)
        status['snapshot_updated_ts'] = snapshot.get('updated_ts', 0)
        status['updated'] = snapshot.get('updated') or status.get('updated')

    options = subscriptions.options_from_env()
    status['running'] = {'iptv': task_running('iptv'), 'logo': task_running('logo')}
    status['refresh_in_progress'] = REFRESH_LOCK.locked()
    status['admin_token_set'] = bool(admin_token())
    status['auth_required'] = True
    status['schedule_enabled'] = schedule_enabled()
    status['schedule'] = schedule_summary()
    status['server_time'] = datetime.now(TZ8).strftime('%Y-%m-%d %H:%M:%S')
    status['web_port'] = options.get('web_port')
    status['base_url'] = subscriptions.web_base(options)
    status['player_url'] = _player_url(options)
    try:
        status['disk_free_gb'] = round(shutil.disk_usage(root).free / (1024 ** 3), 2)
    except OSError:
        status['disk_free_gb'] = None

    files = {}
    names = list(STATUS_FILES)
    try:
        for name in os.listdir(root):
            if name.endswith(('.m3u', '.m3u8')) and name not in names:
                names.append(name)
    except OSError:
        pass
    for name in names:
        meta = _file_meta(name, root)
        if meta['exists'] or name in STATUS_FILES:
            files[name] = meta
    status['files'] = files
    status['render'] = subscriptions.read_render_status(root)
    status['snapshot_ready'] = bool(snapshot)
    return status


def read_config():
    config = {}
    for key in CONFIG_KEYS:
        value = os.getenv(key, '')
        if key in SECRET_KEYS:
            config[key] = '已设置' if value else '未设置'
        else:
            config[key] = value
    config['ADMIN_TOKEN'] = '已设置' if admin_token() else '未设置'
    config['WEB_PATH'] = web_root()
    config['LOGO_PATH'] = heiptv_env.logo_path(web_root())
    return config


def config_form_payload():
    """给设置页返回可编辑字段、非敏感当前值与敏感项是否已设置。"""
    values = {}
    secret_set = {}
    for field in CONFIG_FIELDS:
        key = field['key']
        raw = (os.getenv(key) or '').strip()
        if field.get('secret'):
            values[key] = ''
            secret_set[key] = bool(raw)
        else:
            values[key] = raw
    return {'fields': CONFIG_FIELDS, 'values': values, 'secret_set': secret_set}


def validate_config_updates(updates):
    """校验页面提交的配置更新，返回 (规范化字典, 错误信息)。"""
    if not isinstance(updates, dict):
        return None, 'config 必须是对象'
    clean = {}
    for key, raw in updates.items():
        if key not in EDITABLE_CONFIG_KEYS:
            return None, '不支持修改的配置项：%s' % key
        if raw is None:
            continue
        if isinstance(raw, bool) and key == 'FCC_ENABLED':
            raw = '1' if raw else '0'
        if not isinstance(raw, str):
            return None, '%s 必须是字符串' % key
        value = raw.strip()
        secret = key in SECRET_CONFIG_KEYS
        if secret and value == '':
            continue  # 敏感项留空表示保持原值
        if len(value) > 2048:
            return None, '%s 过长' % key
        if key == 'FCC_ENABLED':
            low = value.lower()
            if low in ('1', 'true', 'yes', 'on'):
                value = '1'
            elif low in ('0', 'false', 'no', 'off', ''):
                value = '0'
            else:
                return None, 'FCC_ENABLED 只能是 1 或 0'
        elif key in PORT_CONFIG_RANGES:
            lo, hi = PORT_CONFIG_RANGES[key]
            if not value.isdigit() or not (lo <= int(value) <= hi):
                return None, '%s 必须是 %d-%d 的整数' % (key, lo, hi)
        elif key == 'UPDATE_TIMES':
            normalized, err = normalize_update_times(value)
            if err:
                return None, err
            value = normalized
        else:
            if value and not re.fullmatch(r"[^\s#\"'\\]+", value):
                return None, '%s 不能包含空白、引号、反斜杠或 #' % key
            if key in ('LAN_SERVER', 'BOFANG_SERVER') and not value:
                return None, '%s 不能为空' % key
        clean[key] = value
    return clean, ''


def _env_key_of_line(line):
    match = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=', line)
    return match.group(1) if match else None


def update_env_file(path, updates):
    """更新 .env 中指定键并保留其他内容与注释；同目录临时文件原子替换。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    mode = 0o644
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        pass
    seen = set()
    out = []
    for line in lines:
        key = _env_key_of_line(line)
        if key in updates:
            if key not in seen:
                out.append('%s=%s' % (key, updates[key]))
                seen.add(key)
            continue
        out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append('%s=%s' % (key, value))
    text = '\n'.join(out) + '\n'
    fd, tmp_path = tempfile.mkstemp(prefix='.env.', suffix='.tmp', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def tail_file(path, lines=200):
    if not os.path.isfile(path):
        return ''
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return ''.join(deque(f, maxlen=lines))
    except OSError as exc:
        return '（读取失败：%s）' % exc


def sanitize_log(text):
    return re.sub(
        r'(?i)(accountinfo|authenticator|usertoken|user_token|tempkey|temp_key|token|password|passwd|pwd)=([^&\s"\'<>]+)',
        r'\1=***',
        text,
    )


def read_logs(lines=200):
    logs = {}
    for name, path in _log_files().items():
        logs[name] = sanitize_log(tail_file(path, lines))
    return logs


# ---------------------------------------------------------------- 任务与调度

def run_task(name, script_path):
    lock_path = LOCK_FILES[name]
    os.makedirs(os.path.dirname(lock_path) or '.', exist_ok=True)
    lock_file = open(lock_path, 'a+', encoding='utf-8')
    try:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _append_refresh_log('%s: 已有任务持有锁，跳过' % name)
            return False
        _append_refresh_log('%s: 开始执行 %s' % (name, script_path))
        cwd = log_dir()
        os.makedirs(cwd, exist_ok=True)
        try:
            with open(_log_files()['频道任务' if name == 'iptv' else 'Logo 任务'],
                      'a', encoding='utf-8') as out:
                result = subprocess.run(
                    [sys.executable, script_path],
                    cwd=cwd,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    timeout=1800,
                )
            _append_refresh_log('%s: 执行结束，返回码 %s' % (name, result.returncode))
            return result.returncode == 0
        except subprocess.TimeoutExpired:
            _append_refresh_log('%s: 执行超时（30 分钟）' % name)
            return False
        except Exception as exc:  # noqa: BLE001
            _append_refresh_log('%s: 执行异常 %r' % (name, exc))
            return False
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
    finally:
        lock_file.close()


def refresh_job():
    try:
        run_task('iptv', iptv_script())
        if not task_running('logo'):
            run_task('logo', logo_script())
    finally:
        REFRESH_LOCK.release()


def start_refresh():
    if not REFRESH_LOCK.acquire(blocking=False):
        return False, '已有刷新任务正在运行'
    if task_running('iptv') or task_running('logo'):
        REFRESH_LOCK.release()
        return False, '已有定时任务正在运行'
    script = iptv_script()
    if not os.path.isfile(script):
        REFRESH_LOCK.release()
        return False, '找不到 %s' % script
    threading.Thread(target=refresh_job, daemon=True).start()
    return True, ''


def schedule_enabled():
    return (os.getenv('HEIPTV_SCHEDULE_ENABLED') or '1').strip().lower() not in (
        '0', 'false', 'no', 'off')


class Scheduler(threading.Thread):
    def __init__(self):
        super().__init__(name='heiptv-scheduler', daemon=True)
        self.stop_event = threading.Event()

    def _spawn(self, name):
        script = iptv_script() if name == 'iptv' else logo_script()
        threading.Thread(target=run_task, args=(name, script), daemon=True).start()

    def run(self):
        initial = (os.getenv('HEIPTV_INITIAL_REFRESH') or 'auto').strip().lower()
        snapshot_missing = not os.path.isfile(_snapshot_file())
        if initial in ('1', 'true', 'always') or (initial == 'auto' and snapshot_missing):
            started, message = start_refresh()
            if started:
                logging.info('首次启动自动更新已开始')
            elif message:
                logging.info('首次启动自动更新未启动：%s', message)

        fired = set()
        while not self.stop_event.wait(10):
            if not schedule_enabled():
                continue
            now = datetime.now()
            date = now.strftime('%Y-%m-%d')
            hm = now.strftime('%H:%M')
            # 每次循环重新读取 UPDATE_TIMES：页面保存后无需重启即可生效
            times = update_times()
            slots = [('iptv', slot) for slot in times]
            slots.extend(('logo', slot) for slot in logo_times(times))
            fired = {key for key in fired if key[0] == date}
            for kind, slot in slots:
                key = (date, slot, kind)
                if hm == slot and key not in fired:
                    fired.add(key)
                    logging.info('定时任务触发：%s (%s)', kind, slot)
                    self._spawn(kind)


# ---------------------------------------------------------------- 数据 API

def _program_brief(programs, uid, now):
    current = None
    upcoming = None
    for item in programs.get(uid) or []:
        try:
            start, end = int(item['s']), int(item['e'])
        except (KeyError, TypeError, ValueError):
            continue
        if start <= now < end:
            current = {'t': item.get('title', ''), 's': start, 'e': end}
        elif start >= now:
            upcoming = {'t': item.get('title', ''), 's': start, 'e': end}
            break
    return current, upcoming


def _api_channels(query):
    scheme = (query.get('scheme') or ['default'])[0].strip()
    if scheme not in grouping.SCHEMES:
        return 400, {'ok': False, 'error': 'scheme 只能是 default / smart / mine'}
    snapshot = get_snapshot()
    if snapshot is None:
        return 404, {'ok': False, 'error': '频道数据尚未生成，请先执行一次更新'}
    layout = None
    layout_error = ''
    if scheme == 'mine':
        layout, layout_error, _seeded = current_layout(snapshot)
    channels = snapshot.get('channels') or []
    groups, stats = grouping.group_channels(channels, scheme, layout)
    programs = snapshot.get('programs') or {}
    now = int(time.time())
    options = subscriptions.options_from_env()
    player_url = _player_url(options)
    logo_dir = os.path.join(web_root(), 'logo')
    briefs = {}

    out_groups = []
    for group in groups:
        out_channels = []
        for ch in group['channels']:
            cid = str(ch.get('id'))
            if cid not in briefs:
                cur, nxt = _program_brief(programs, cid, now)
                briefs[cid] = (cur, nxt)
            cur, nxt = briefs[cid]
            out_channels.append({
                'id': cid,
                'num': ch.get('num', cid),
                'name': ch.get('name', ''),
                'group': group['title'],
                'default_group': ch.get('default_group', ''),
                'logo': 'logo/%s.png' % cid,
                'has_logo': os.path.isfile(os.path.join(logo_dir, '%s.png' % cid)),
                'has_catchup': bool(ch.get('has_catchup')),
                'has_fcc': bool(ch.get('has_fcc')),
                'is_4k': bool(ch.get('name_4k') or ch.get('default_group') == '超高清4K'),
                'name_4k': bool(ch.get('name_4k')),
                'live_url': subscriptions._live_url(ch, options),
                'now': cur,
                'next': nxt,
            })
        out_groups.append({'id': group['id'], 'title': group['title'], 'channels': out_channels})

    payload = {
        'ok': True,
        'scheme': scheme,
        'label': grouping.SCHEME_LABELS.get(scheme, scheme),
        'updated': snapshot.get('updated', ''),
        'updated_ts': snapshot.get('updated_ts', 0),
        'now': now,
        'channels_total': len(channels),
        'programs_total': snapshot.get('program_count', 0),
        'player_url': player_url,
        'groups': out_groups,
        'stats': stats,
        'hidden': stats.get('hidden', 0),
    }
    if layout_error:
        payload['layout_error'] = layout_error
    return 200, payload


def _api_programs(query):
    uid = (query.get('id') or query.get('channel') or [''])[0].strip()
    date = (query.get('date') or [''])[0].strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', uid):
        return 400, {'ok': False, 'error': '频道 id 无效'}
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
        return 400, {'ok': False, 'error': 'date 格式应为 YYYY-MM-DD'}
    try:
        day_start = int(datetime.strptime(date, '%Y-%m-%d').replace(tzinfo=TZ8).timestamp())
    except ValueError:
        return 400, {'ok': False, 'error': 'date 不是有效日期'}
    snapshot = get_snapshot()
    if snapshot is None:
        return 404, {'ok': False, 'error': '节目单尚未生成，请先执行一次更新'}
    channel = next((c for c in snapshot.get('channels') or [] if str(c.get('id')) == uid), None)
    day_end = day_start + 86400
    now = int(time.time())
    rows = []
    for item in (snapshot.get('programs') or {}).get(uid) or []:
        try:
            start, end = int(item['s']), int(item['e'])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= day_start or start >= day_end:
            continue
        seg_s = max(start, day_start)
        seg_e = min(end, day_end)

        def hhmm(ts):
            seconds = int(ts - day_start)
            if seconds >= 86400:
                return '24:00'
            minutes = max(0, seconds // 60)
            return '%02d:%02d' % (minutes // 60, minutes % 60)

        rows.append({
            'start': hhmm(seg_s), 'end': hhmm(seg_e),
            'title': item.get('title', ''),
            's': start, 'e': end,
            'past': end <= now, 'live': start <= now < end,
        })
    rows.sort(key=lambda r: (r['s'], r['e']))
    return 200, {
        'ok': True, 'id': uid, 'date': date, 'now': now,
        'channel': {'id': uid, 'name': channel.get('name', '') if channel else '',
                    'has_catchup': bool(channel.get('has_catchup')) if channel else False},
        'programs': rows,
    }


def _api_layout_get():
    snapshot = get_snapshot()
    layout, err, seeded = current_layout(snapshot)
    path = _layout_file()
    payload = {
        'ok': True,
        'layout': layout,
        'layout_error': err,
        'seeded': seeded,
        'has_file': os.path.isfile(path),
        'seed': grouping.seed_layout((snapshot or {}).get('channels') or []),
        'schemes': [{'id': s, 'label': grouping.SCHEME_LABELS[s]} for s in grouping.SCHEMES],
    }
    if snapshot is not None:
        payload.update(_layout_preview(snapshot, layout))
    else:
        payload['groups'] = []
        payload['stats'] = {}
    return 200, payload


def _api_subscriptions():
    root = web_root()
    options = subscriptions.options_from_env()
    base = subscriptions.web_base(options)

    def item(filename, label, desc=''):
        meta = _file_meta(filename, root)
        return {
            'name': filename,
            'label': label,
            'desc': desc,
            'url': '%s/%s' % (base, filename) if meta['exists'] else '',
            'exists': meta['exists'],
            'size': meta['size'],
            'size_text': meta['size_text'],
            'updated': meta['updated'],
        }

    def has_file(name):
        return os.path.isfile(os.path.join(root, name))

    by_scheme = [
        {
            'id': 'default', 'label': '默认分组', 'hint': '沿用现有台号/名称分组规则，旧文件与旧地址不变。',
            'files': [
                item('Ku9.m3u', '直播 + 回看（通用 / 酷9 / FongMi / DIYP）', 'HTTP 直播（rtp2httpd）+ RTSP catchup-source'),
                item('LanReplay.m3u', 'rtp2httpd 回看清单', 'RTSP 主地址 + catchup-source，供 external-m3u 节目单回看'),
                item('LanLive.m3u', '内网直播', 'HTTP 直播，经 rtp2httpd 组播转单播'),
                item('Replay.m3u', '普通回看（append 写法）', '不兼容 rtp2httpd 回看'),
                item('NetLive.m3u', '外网直播', '通过 NET_SERVER 访问'),
                item('NetReplay.m3u', '外网回看', '通过 NET_SERVER 访问'),
                item('iptv.m3u', '组播源', '原始 IGMP 组播地址'),
            ],
        },
        {
            'id': 'smart', 'label': '智能分组', 'hint': '按内容分类，4K 置顶。',
            'files': [
                item('Smart.m3u', '直播 + 回看（通用 / 酷9 / FongMi）', 'HTTP 直播 + 完整 RTSP catchup-source'),
                item('SmartLive.m3u', '纯直播（rtp2httpd）', 'HTTP 直播，无回看'),
                item('SmartReplay.m3u', 'rtp2httpd 回看清单', 'RTSP 主地址 + catchup-source'),
            ],
        },
        {
            'id': 'mine', 'label': '自定义分组', 'hint': '在「设置 → 自定义分组」里调整分组与顺序后更新。',
            'files': [
                item('Mine.m3u', '直播 + 回看（通用 / 酷9 / FongMi）', 'HTTP 直播 + 完整 RTSP catchup-source'),
                item('MineLive.m3u', '纯直播（rtp2httpd）', 'HTTP 直播，无回看'),
                item('MineReplay.m3u', 'rtp2httpd 回看清单', 'RTSP 主地址 + catchup-source'),
            ],
        },
    ]

    players = [
        {
            'id': 'fongmi', 'label': 'FongMi', 'hint': '在 FongMi 配置地址里填 fongmi.json；节目单使用按天 EPG。',
            'items': [item('fongmi.json', 'fongmi.json 配置地址', '内含智能 / 自定义 / 默认三套直播与按天 EPG')],
        },
        {
            'id': 'tvbox', 'label': 'TVBox / 影视仓', 'hint': '在直播设置里添加 tvbox.json，节目单使用 PL.xml.gz。',
            'items': [item('tvbox.json', 'tvbox.json 配置地址', '三套方案直播入口 + XMLTV 节目单')],
        },
        {
            'id': 'ap', 'label': '酷9 / APTV / DIYP / 通用',
            'hint': '播放列表支持 HTTP 直播 + catchup-source（${(b)...} 占位符）。',
            'items': [
                item('Smart.m3u', '智能分组'),
                item('Mine.m3u', '自定义分组'),
                item('Ku9.m3u', '默认分组'),
            ],
        },
        {
            'id': 'rtp2httpd-replay', 'label': 'rtp2httpd 回看（external-m3u）',
            'hint': '在 rtp2httpd 配置 external-m3u 指向以下地址，回看入口在播放器节目单里。',
            'items': [
                item('SmartReplay.m3u', '智能分组回看'),
                item('MineReplay.m3u', '自定义分组回看'),
                item('LanReplay.m3u', '默认分组回看'),
            ],
        },
        {
            'id': 'rtp2httpd-live', 'label': 'rtp2httpd 纯直播',
            'hint': '不需要回看的 rtp2httpd 直播清单。',
            'items': [
                item('SmartLive.m3u', '智能分组直播'),
                item('MineLive.m3u', '自定义分组直播'),
                item('LanLive.m3u', '默认分组直播'),
            ],
        },
        {
            'id': 'epg', 'label': '节目单与数据',
            'hint': 'XMLTV 节目单供播放器 EPG 设置；按天 JSON 由 FongMi 配置引用。',
            'items': [
                item('PL.xml.gz', 'XMLTV 节目单（gzip）'),
                item('PL.xml', 'XMLTV 节目单（原始）'),
                item('channels.json', '频道清单 JSON'),
                item('programs.json', '节目单 JSON'),
            ],
        },
    ]

    known = {f['name'] for sec in by_scheme for f in sec['files']}
    custom = []
    try:
        for name in sorted(os.listdir(root)):
            if name.startswith('.') or not name.lower().endswith(('.m3u', '.m3u8')):
                continue
            if name in known or name in STATUS_FILES:
                continue
            custom.append(item(name, name, '用户放入 Web 根目录的自定义列表'))
    except OSError:
        pass
    if custom:
        by_scheme.append({'id': 'custom', 'label': '自定义列表', 'hint': '放在 Web 根目录的自定义 M3U 文件。',
                          'files': custom})

    return 200, {'ok': True, 'base': base, 'by_scheme': by_scheme, 'by_player': players}


# ---------------------------------------------------------------- 静态文件

def _safe_join(root, rel):
    root_real = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(root_real, rel))
    if candidate != root_real and not candidate.startswith(root_real + os.sep):
        return None
    return candidate


def _epg_day_file(uid, day):
    """返回某频道某天 EPG JSON 字节；没有文件时返回空表。"""
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', uid):
        return None
    try:
        datetime.strptime(day, '%Y-%m-%d')
    except ValueError:
        return None
    path = _safe_join(os.path.join(web_root(), 'epg'), '%s/%s.json' % (uid, day))
    if path and os.path.isfile(path):
        try:
            with open(path, 'rb') as f:
                return f.read()
        except OSError:
            pass
    return json.dumps({'date': day, 'epg_data': []}, ensure_ascii=False,
                      separators=(',', ':')).encode('utf-8')


# ---------------------------------------------------------------- HTTP Handler

class Handler(BaseHTTPRequestHandler):
    server_version = 'HEIPTV/1.0'

    def log_message(self, fmt, *args):
        logging.info('%s - %s', self.client_address[0], fmt % args)

    # ---- 响应工具
    def _send_bytes(self, code, body, ctype, cache='no-store', headers=None, head=False):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if not head and body:
            self.wfile.write(body)

    def _json(self, code, payload, head=False, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self._send_bytes(code, body, 'application/json; charset=utf-8', headers=headers, head=head)

    def _file(self, path, head=False):
        try:
            stat = os.stat(path)
            ext = os.path.splitext(path)[1].lower()
            if path.lower().endswith('.xml.gz'):
                ctype = 'application/gzip'
            else:
                ctype = MIME_BY_EXT.get(ext, 'application/octet-stream')
            cache = ('public, max-age=86400'
                     if '/logo/' in path.replace('\\', '/') and ext == '.png' else 'no-cache')
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(stat.st_size))
            self.send_header('Cache-Control', cache)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            if head:
                return
            with open(path, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, 64 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError:
            self._json(404, {'ok': False, 'error': '文件不存在'}, head=head)

    def _check_token(self):
        token = admin_token()
        if not token:
            return False, '未设置 ADMIN_TOKEN，拒绝执行管理操作'
        supplied = self.headers.get('X-Admin-Token', '')
        authorization = self.headers.get('Authorization', '')
        if authorization.lower().startswith('bearer '):
            supplied = authorization[7:].strip()
        if supplied and hmac.compare_digest(supplied, token):
            return True, ''
        return False, '管理令牌错误'

    def _read_json_body(self):
        try:
            length = int(self.headers.get('Content-Length', '0') or '0')
        except (TypeError, ValueError):
            return None, 'Content-Length 无效'
        if length < 0 or length > grouping.MINE_LAYOUT_BYTES + 4096:
            return None, '请求体过大'
        raw = self.rfile.read(length) if length else b''
        try:
            return json.loads(raw.decode('utf-8')), ''
        except (UnicodeDecodeError, ValueError) as exc:
            return None, 'JSON 解析失败：%s' % exc

    def _post_config(self):
        doc, err = self._read_json_body()
        if err:
            self._json(400, {'ok': False, 'error': err})
            return
        updates = doc.get('config') if isinstance(doc, dict) and 'config' in doc else doc
        clean, err = validate_config_updates(updates)
        if err:
            self._json(400, {'ok': False, 'error': err})
            return
        current = admin_token()
        if current:
            ok, message = self._check_token()
            if not ok:
                self._json(403, {'ok': False, 'error': message})
                return
        elif not clean.get('ADMIN_TOKEN'):
            self._json(403, {'ok': False, 'error': '当前未设置 ADMIN_TOKEN，首次保存请同时填写“管理令牌”'})
            return
        env_path = heiptv_env.env_file()
        try:
            update_env_file(env_path, clean)
        except OSError as exc:
            self._json(500, {'ok': False, 'error': '写入 .env 失败：%s' % exc})
            return
        # 保存后热更新当前进程环境：生成器、配置页、子进程抓取立即使用新值
        for key, value in clean.items():
            os.environ[key] = value
        payload = {'ok': True, 'saved': list(clean.keys()),
                   'env_file': env_path, 'admin_token_set': bool(admin_token()),
                   'config': read_config()}
        payload.update(config_form_payload())
        self._json(200, payload)

    # ---- 分发
    def do_GET(self):
        try:
            self._handle_get(head=False)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            logging.exception('GET %s 处理失败：%r', self.path[:120], exc)
            try:
                self._json(500, {'ok': False, 'error': '服务端内部错误'})
            except Exception:  # noqa: BLE001
                pass

    def do_HEAD(self):
        try:
            self._handle_get(head=True)
        except Exception:  # noqa: BLE001
            try:
                self._json(500, {'ok': False, 'error': '服务端内部错误'}, head=True)
            except Exception:  # noqa: BLE001
                pass

    def _handle_get(self, head=False):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query, keep_blank_values=True)

        if path.startswith('/api/'):
            self._handle_api_get(path, query, head)
            return

        epg_match = re.match(r'^/epg/([^/]+)/([0-9]{4}-[0-9]{2}-[0-9]{2})\.json$', path)
        if epg_match:
            body = _epg_day_file(epg_match.group(1), epg_match.group(2))
            if body is None:
                self._json(400, {'ok': False, 'error': '无效的 EPG 请求'}, head=head)
                return
            self._send_bytes(200, body, 'application/json; charset=utf-8',
                             headers={'Access-Control-Allow-Origin': '*'}, head=head)
            return

        if path in ('/', '/index.html', '/ui', '/ui/'):
            index = os.path.join(heiptv_env.ui_dir(), 'index.html')
            if os.path.isfile(index):
                with open(index, 'rb') as f:
                    self._send_bytes(200, f.read(), 'text/html; charset=utf-8', cache='no-cache', head=head)
            else:
                self._send_bytes(500, b'frontend assets missing', 'text/plain; charset=utf-8',
                                 cache='no-store', head=head)
            return

        if path.startswith('/ui/'):
            name = path[4:]
            if re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', name) and \
                    os.path.splitext(name)[1].lower() in ('.js', '.css', '.svg', '.png', '.ico', '.html'):
                target = os.path.join(heiptv_env.ui_dir(), name)
                if os.path.isfile(target):
                    self._file(target, head=head)
                    return
            self._json(404, {'ok': False, 'error': '资源不存在'}, head=head)
            return

        if path == '/favicon.ico':
            target = os.path.join(heiptv_env.ui_dir(), 'favicon.ico')
            if os.path.isfile(target):
                self._file(target, head=head)
            else:
                self._send_bytes(204, b'', 'image/x-icon', head=head)
            return

        self._serve_web_root(path, head)

    def _serve_web_root(self, path, head):
        rel = path.lstrip('/')
        if not rel:
            rel = 'index.html'
        if '\x00' in rel or rel.startswith('.') or '/.' in rel:
            self._json(404, {'ok': False, 'error': 'not found'}, head=head)
            return
        target = _safe_join(web_root(), rel)
        if target is None:
            self._json(404, {'ok': False, 'error': 'not found'}, head=head)
            return
        if os.path.isdir(target):
            target = os.path.join(target, 'index.html')
        if not os.path.isfile(target):
            self._json(404, {'ok': False, 'error': 'not found'}, head=head)
            return
        ext = os.path.splitext(target)[1].lower()
        if ext not in STATIC_EXTS and not target.lower().endswith('.xml.gz'):
            self._json(404, {'ok': False, 'error': 'not found'}, head=head)
            return
        self._file(target, head=head)

    def _handle_api_get(self, path, query, head):
        if path == '/api/status':
            self._json(200, read_status(), head=head)
            return
        if path == '/api/config':
            payload = {'config': read_config(), 'admin_token_set': bool(admin_token())}
            payload.update(config_form_payload())
            self._json(200, payload, head=head)
            return
        if path == '/api/logs':
            ok, message = self._check_token()
            if not ok:
                self._json(403, {'ok': False, 'error': message}, head=head)
                return
            try:
                lines = max(20, min(1000, int((query.get('lines') or ['200'])[0])))
            except ValueError:
                lines = 200
            self._json(200, {'ok': True, 'logs': read_logs(lines)}, head=head)
            return
        if path == '/api/channels':
            code, payload = _api_channels(query)
            self._json(code, payload, head=head)
            return
        if path == '/api/programs':
            code, payload = _api_programs(query)
            self._json(code, payload, head=head)
            return
        if path == '/api/layout':
            code, payload = _api_layout_get()
            self._json(code, payload, head=head)
            return
        if path == '/api/subscriptions':
            code, payload = _api_subscriptions()
            self._json(code, payload, head=head)
            return
        self._json(404, {'ok': False, 'error': '接口不存在'}, head=head)

    def do_POST(self):
        try:
            self._handle_post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            logging.exception('POST %s 处理失败：%r', self.path[:120], exc)
            try:
                self._json(500, {'ok': False, 'error': '服务端内部错误'})
            except Exception:  # noqa: BLE001
                pass

    def _handle_post(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        if path not in ('/api/refresh', '/api/layout', '/api/config'):
            self._json(404, {'ok': False, 'error': '接口不存在'})
            return
        if path == '/api/config':
            self._post_config()
            return
        ok, message = self._check_token()
        if not ok:
            self._json(403, {'ok': False, 'error': message})
            return
        if path == '/api/refresh':
            try:
                length = int(self.headers.get('Content-Length', '0') or '0')
                if 0 < length <= 65536:
                    self.rfile.read(length)
            except (TypeError, ValueError, OSError):
                pass
            started, message = start_refresh()
            if started:
                self._json(202, {'ok': True, 'started': True})
            else:
                self._json(409, {'ok': False, 'error': message})
            return

        # POST /api/layout
        doc, err = self._read_json_body()
        if err:
            self._json(400, {'ok': False, 'error': err})
            return
        draft = doc.get('layout') if isinstance(doc, dict) and 'layout' in doc else doc
        normalized, validate_err = grouping.validate_layout(draft)
        if validate_err:
            self._json(400, {'ok': False, 'error': validate_err})
            return
        snapshot = get_snapshot()
        preview = _layout_preview(snapshot, normalized) if snapshot is not None else None
        is_preview = (query.get('preview') or ['0'])[0].strip().lower() in ('1', 'true', 'yes')
        if is_preview:
            payload = {'ok': True, 'valid': True, 'preview': True, 'layout': normalized}
            if preview:
                payload.update(preview)
            self._json(200, payload)
            return

        # 抓取/发布任务正在运行时不并发写布局产物，避免与后台发布互相覆盖
        if task_running('iptv'):
            self._json(409, {'ok': False, 'error': '频道任务正在运行，请稍后再保存布局'})
            return

        try:
            saved, save_err = grouping.save_layout_file(_layout_file(), normalized)
        except OSError as exc:
            self._json(500, {'ok': False, 'error': '保存 layout.json 失败：%s' % exc})
            return
        if save_err:
            self._json(400, {'ok': False, 'error': save_err})
            return
        payload = {'ok': True, 'saved': True, 'layout': saved}
        if snapshot is None:
            payload['warning'] = '频道数据尚未生成，布局已保存；执行一次更新后生效'
            self._json(200, payload)
            return
        result = subscriptions.render_mine_and_publish(
            snapshot, subscriptions.options_from_env(), saved, web_root(), web_root())
        payload['render'] = result
        if result.get('ok'):
            payload.update(_layout_preview(snapshot, saved))
            self._json(200, payload)
        else:
            payload['ok'] = False
            payload['error'] = '布局已保存，但重新生成自定义清单失败：%s' % '; '.join(result.get('errors') or [])
            self._json(500, payload)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv=None):
    parser = argparse.ArgumentParser(description='HEIPTV 单一 HTTP 服务')
    parser.add_argument('--host', default=os.getenv('HEIPTV_HOST', '0.0.0.0'))
    parser.add_argument('--port', type=int, default=int(os.getenv('WEB_PORT') or '18123'))
    parser.add_argument('--no-schedule', action='store_true')
    args = parser.parse_args(argv)

    # 实际监听端口即 .env / 向导提供的公开端口，生成的订阅地址必须与之一致
    os.environ['WEB_PORT'] = str(args.port)

    setup_logging()
    os.makedirs(web_root(), exist_ok=True)
    try:
        server = Server((args.host, args.port), Handler)
    except OSError as exc:
        logging.error('监听 %s:%s 失败：%s', args.host, args.port, exc)
        raise SystemExit(1)

    if not admin_token():
        logging.warning('ADMIN_TOKEN 未设置：刷新、日志和分组保存接口将拒绝请求（可在设置页首次保存时填写）')
    if not args.no_schedule and schedule_enabled():
        Scheduler().start()

    logging.info('HEIPTV server listening on http://%s:%s (web root: %s, ui: %s)',
                 args.host, args.port, web_root(), heiptv_env.ui_dir())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
