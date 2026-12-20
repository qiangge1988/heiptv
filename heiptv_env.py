#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HEIPTV 运行路径解析（标准库）。

输出目录直接作为 Web 根目录（不再有 lighttpd 子目录）：
  - Docker      ：/app/config、/app/output/
  - systemd 原生：/opt/heiptv/config、/opt/heiptv/output/
  - 飞牛 FPK    ：$TRIM_PKGETC、$TRIM_PKGVAR/output/、$TRIM_APPDEST

可覆盖的环境变量：
  HEIPTV_CONFIG_DIR  配置目录（.env、layout.json）
  HEIPTV_ENV_FILE    指定 .env 文件
  WEB_PATH           输出 / Web 根目录（默认见 default_web_path）
  LOGO_PATH          Logo 目录（默认 WEB_PATH/logo）
  HEIPTV_LOG_DIR     日志目录（默认当前工作目录）
  HEIPTV_UI_DIR      新前端静态资源目录（默认 script_dir/www 或 script_dir/web）

内部状态（.cache / .staging / .backup）放在输出目录下的隐藏子目录里，
服务端静态路由会拒绝以 . 开头的路径，不会对外暴露。
"""

import os

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _clean_path(path):
    return (path or '').strip()


def _with_sep(path):
    return path if path.endswith(os.sep) else path + os.sep


def config_dir():
    value = (os.environ.get('HEIPTV_CONFIG_DIR') or '').strip()
    if value:
        return value
    trim = (os.environ.get('TRIM_PKGETC') or '').strip()
    if trim:
        return trim
    return _SCRIPT_DIR


def env_file():
    value = (os.environ.get('HEIPTV_ENV_FILE') or '').strip()
    if value:
        return value
    return os.path.join(config_dir(), '.env')


def default_web_path():
    env_web = _clean_path(os.environ.get('WEB_PATH') or '')
    if env_web:
        return _with_sep(env_web)
    trim_var = (os.environ.get('TRIM_PKGVAR') or '').strip()
    if trim_var:
        return _with_sep(os.path.join(trim_var, 'output'))
    return _with_sep('/app/output')


def web_path():
    return default_web_path()


def output_dir(web_path_value=None):
    """输出目录 = Web 根目录（直接就是 output）。"""
    return _clean_path(web_path_value or default_web_path()).rstrip('/\\')


def cache_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.cache')


def staging_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.staging')


def backup_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.backup')


def logo_path(web_path_value=None):
    value = _clean_path(os.environ.get('LOGO_PATH') or '')
    if value:
        return _with_sep(value)
    return _with_sep(os.path.join(output_dir(web_path_value), 'logo'))


def layout_path():
    return os.path.join(config_dir(), 'layout.json')


def snapshot_path(web_path_value=None):
    return os.path.join(cache_dir(web_path_value), 'snapshot.json')


def log_dir():
    return (os.environ.get('HEIPTV_LOG_DIR') or '').strip() or os.getcwd()


def log_file(name):
    return os.path.join(log_dir(), name)


def ui_dir():
    """查找新前端静态资源目录。"""
    candidates = []
    env_ui = (os.environ.get('HEIPTV_UI_DIR') or '').strip()
    if env_ui:
        candidates.append(env_ui)
    appdest = (os.environ.get('TRIM_APPDEST') or '').strip()
    if appdest:
        candidates.append(os.path.join(appdest, 'www'))
    candidates.extend([
        os.path.join(_SCRIPT_DIR, 'www'),
        os.path.join(_SCRIPT_DIR, 'web'),
    ])
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, 'index.html')):
            return candidate
    return candidates[-1]
