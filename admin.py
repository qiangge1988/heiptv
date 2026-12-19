#!/usr/bin/env python3
"""HEIPTV 轻量管理接口。

只监听 127.0.0.1，由容器内的 lighttpd 反向代理 /api/。
提供状态、只读配置、日志尾部、立即刷新；刷新和日志需要 ADMIN_TOKEN。
"""

import fcntl
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv


BASE_DIR = os.getenv('HEIPTV_BASE_DIR', '/app')
CONFIG_DIR = os.getenv('HEIPTV_CONFIG_DIR', os.path.join(BASE_DIR, 'config'))
RUN_CWD = os.getenv('HEIPTV_RUN_CWD', BASE_DIR)
ENV_FILE = os.getenv('HEIPTV_ENV_FILE', os.path.join(CONFIG_DIR, '.env'))
load_dotenv(ENV_FILE)

WEB_PATH = os.getenv(
    'WEB_PATH', os.path.join(BASE_DIR, 'output', 'lighttpd', 'root') + os.sep
).replace('/lighttps/', '/lighttpd/')
if not WEB_PATH.endswith(os.sep):
    WEB_PATH += os.sep

STATUS_FILE = os.path.join(WEB_PATH, 'status.json')
ADMIN_TOKEN = os.getenv('ADMIN_TOKEN', '').strip()
ADMIN_HOST = os.getenv('ADMIN_HOST', '127.0.0.1')
ADMIN_PORT = int(os.getenv('ADMIN_PORT', '8091'))

IPTV_SCRIPT = os.getenv('ADMIN_IPTV_SCRIPT', os.path.join(CONFIG_DIR, 'iptv.py'))
LOGO_SCRIPT = os.getenv('ADMIN_LOGO_SCRIPT', os.path.join(CONFIG_DIR, 'getlogo.py'))
ADMIN_LOG = os.getenv('ADMIN_LOG', os.path.join(BASE_DIR, 'admin-refresh.log'))

LOCK_FILES = {
    'iptv': '/tmp/heiptv-iptv.lock',
    'logo': '/tmp/heiptv-logo.lock',
}

LOG_FILES = {
    '频道任务': os.getenv('ADMIN_IPTV_LOG', os.path.join(BASE_DIR, 'iptv.log')),
    'Logo 任务': os.getenv('ADMIN_LOGO_LOG', os.path.join(BASE_DIR, 'getlogo.log')),
    '调度器': os.getenv('ADMIN_STARTTASK_LOG', os.path.join(BASE_DIR, 'starttask.log')),
    '手动刷新': ADMIN_LOG,
}

CONFIG_KEYS = [
    'IPTV_SERVER', 'RTSP_SERVER_IP', 'USER_ID',
    'LAN_SERVER', 'BOFANG_SERVER', 'NET_SERVER',
    'WEB_PORT', 'LIVE_PORT', 'REPLAY_PORT',
    'WEB_PATH', 'LOGO_PATH',
]

# 这些值不返回明文，只返回是否已设置。
SECRET_KEYS = {
    'USER_ID', 'AUTHENTICATOR', 'USER_TOKEN', 'STB_ID', 'MAC',
    'STB_VERSION', 'AREA_ID', 'USER_TOKEN_SERVICE', 'TEMP_KEY',
    'STB_ID_SHORT', 'ADMIN_TOKEN', 'RTSP_PROXY_TARGET', 'RTSP_PROXY_BAD_TARGET',
}

REFRESH_LOCK = threading.Lock()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
)


def task_running(name):
    """判断另一个进程是否持有任务文件锁。"""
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


def _append_admin_log(message):
    try:
        os.makedirs(os.path.dirname(ADMIN_LOG) or '.', exist_ok=True)
        with open(ADMIN_LOG, 'a', encoding='utf-8') as log:
            log.write('[' + time.strftime('%Y-%m-%d %H:%M:%S') + '] ' + message + '\n')
    except OSError:
        pass


def run_task(name, script_path):
    """用和 starttask.py 相同的文件锁执行一个任务。"""
    lock_path = LOCK_FILES[name]
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_file = open(lock_path, 'a+', encoding='utf-8')
    try:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _append_admin_log(f'{name}: 已有任务持有锁，跳过')
            return False

        _append_admin_log(f'{name}: 开始执行 {script_path}')
        try:
            with open(ADMIN_LOG, 'a', encoding='utf-8') as log:
                result = subprocess.run(
                    [sys.executable, script_path],
                    cwd=RUN_CWD,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=1800,
                )
            _append_admin_log(f'{name}: 执行结束，返回码 {result.returncode}')
            return result.returncode == 0
        except subprocess.TimeoutExpired:
            _append_admin_log(f'{name}: 执行超时（30 分钟）')
            return False
        except Exception as exc:
            _append_admin_log(f'{name}: 执行异常 {exc}')
            return False
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
    finally:
        lock_file.close()


def refresh_job():
    try:
        run_task('iptv', IPTV_SCRIPT)
        if not task_running('logo'):
            run_task('logo', LOGO_SCRIPT)
    finally:
        REFRESH_LOCK.release()


def start_refresh():
    if not REFRESH_LOCK.acquire(blocking=False):
        return False, '已有刷新任务正在运行'
    if task_running('iptv') or task_running('logo'):
        REFRESH_LOCK.release()
        return False, '已有定时任务正在运行'
    if not os.path.isfile(IPTV_SCRIPT):
        REFRESH_LOCK.release()
        return False, f'找不到 {IPTV_SCRIPT}'
    threading.Thread(target=refresh_job, daemon=True).start()
    return True, ''


def read_status():
    status = {}
    try:
        with open(STATUS_FILE, 'r', encoding='utf-8') as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = {}

    status['running'] = {
        'iptv': task_running('iptv'),
        'logo': task_running('logo'),
    }
    status['refresh_in_progress'] = REFRESH_LOCK.locked()
    status['admin_token_set'] = bool(ADMIN_TOKEN)
    status['auth_required'] = True
    status['schedule'] = status.get('schedule', {
        'iptv': '01:00 / 13:00',
        'logo': '01:01 / 13:01',
    })
    status['server_time'] = time.strftime('%Y-%m-%d %H:%M:%S')
    try:
        status['disk_free_gb'] = round(shutil.disk_usage(WEB_PATH).free / (1024 ** 3), 2)
    except OSError:
        status['disk_free_gb'] = None

    if 'files' not in status:
        files = {}
        try:
            names = sorted(name for name in os.listdir(WEB_PATH) if name.endswith('.m3u'))
            if os.path.exists(os.path.join(WEB_PATH, 'PL.xml.gz')):
                names.append('PL.xml.gz')
            for name in names:
                path = os.path.join(WEB_PATH, name)
                try:
                    stat = os.stat(path)
                    files[name] = {
                        'size': stat.st_size,
                        'updated': time.strftime('%Y-%m-%d %H:%M', time.localtime(stat.st_mtime)),
                    }
                except OSError:
                    files[name] = {'size': None, 'updated': '待生成'}
        except OSError:
            pass
        status['files'] = files

    return status


def read_config():
    config = {}
    for key in CONFIG_KEYS:
        value = os.getenv(key, '')
        if key in SECRET_KEYS:
            config[key] = '已设置' if value else '未设置'
        else:
            config[key] = value
    config['ADMIN_TOKEN'] = '已设置' if ADMIN_TOKEN else '未设置'
    return config


def tail_file(path, lines=200):
    if not os.path.isfile(path):
        return ''
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return ''.join(deque(f, maxlen=lines))
    except OSError as exc:
        return f'（读取失败：{exc}）'


def sanitize_log(text):
    # 日志里可能带运营商地址的鉴权参数，默认打码。
    return re.sub(
        r'(?i)(accountinfo|authenticator|usertoken|user_token|tempkey|temp_key|token|password|passwd|pwd)=([^&\s"\'<>]+)',
        r'\1=***',
        text,
    )


def read_logs(lines=200):
    logs = {}
    for name, path in LOG_FILES.items():
        logs[name] = sanitize_log(tail_file(path, lines))
    return logs


class Handler(BaseHTTPRequestHandler):
    server_version = 'HEIPTV-Admin/1.0'

    def log_message(self, fmt, *args):
        logging.info('%s - %s', self.client_address[0], fmt % args)

    def send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _check_token(self):
        if not ADMIN_TOKEN:
            return False, '未设置 ADMIN_TOKEN，拒绝执行管理操作'
        supplied = self.headers.get('X-Admin-Token', '')
        authorization = self.headers.get('Authorization', '')
        if authorization.lower().startswith('bearer '):
            supplied = authorization[7:].strip()
        if supplied and hmac.compare_digest(supplied, ADMIN_TOKEN):
            return True, ''
        return False, '管理令牌错误'

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/api/status':
            self.send_json(200, read_status())
            return
        if path == '/api/config':
            self.send_json(200, {'config': read_config(), 'admin_token_set': bool(ADMIN_TOKEN)})
            return
        if path == '/api/logs':
            ok, message = self._check_token()
            if not ok:
                self.send_json(403, {'error': message})
                return
            query = parse_qs(urlparse(self.path).query)
            try:
                lines = max(20, min(1000, int(query.get('lines', ['200'])[0])))
            except ValueError:
                lines = 200
            self.send_json(200, {'logs': read_logs(lines)})
            return
        self.send_json(404, {'error': 'not found'})

    def do_POST(self):
        # 丢弃请求体，避免 keep-alive 连接里残留数据影响下一次请求。
        try:
            length = int(self.headers.get('Content-Length', '0') or '0')
            if length > 0:
                self.rfile.read(min(length, 65536))
        except (TypeError, ValueError, OSError):
            pass

        path = urlparse(self.path).path
        if path != '/api/refresh':
            self.send_json(404, {'error': 'not found'})
            return
        ok, message = self._check_token()
        if not ok:
            self.send_json(403, {'error': message})
            return
        started, message = start_refresh()
        if started:
            self.send_json(202, {'started': True})
        else:
            self.send_json(409, {'error': message})
            return


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    os.makedirs(WEB_PATH, exist_ok=True)
    server = Server((ADMIN_HOST, ADMIN_PORT), Handler)
    logging.info('HEIPTV admin listening on http://%s:%s', ADMIN_HOST, ADMIN_PORT)
    if not ADMIN_TOKEN:
        logging.warning('ADMIN_TOKEN 未设置：刷新和日志接口将拒绝请求')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
