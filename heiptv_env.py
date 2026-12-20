#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HEIPTV 运行路径解析（标准库）。

兼容三种运行形态：
  - Docker      ：/app/config、/app/output/lighttpd/root
  - systemd 原生：/opt/heiptv/config、/opt/heiptv/output/lighttpd/root
  - 飞牛 FPK    ：$TRIM_PKGETC、$TRIM_PKGVAR/output/lighttpd/root、$TRIM_APPDEST

可覆盖的环境变量：
  HEIPTV_CONFIG_DIR  配置目录（.env、layout.json）
  HEIPTV_ENV_FILE    指定 .env 文件
  HEIPTV_DATA_DIR    数据目录（默认由 WEB_PATH 上推两级，或 $TRIM_PKGVAR/output）
  WEB_PATH           Web 根目录
  LOGO_PATH          Logo 目录（默认 WEB_PATH/logo）
  HEIPTV_LOG_DIR     日志目录（默认当前工作目录）
  HEIPTV_UI_DIR      新前端静态资源目录（默认 script_dir/www 或 script_dir/web）
"""

import os

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _clean_path(path):
    # 兼容旧配置里 lighttps 的拼写错误
    return (path or '').replace('/lighttps/', '/lighttpd/')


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
    env_web = _clean_path((os.environ.get('WEB_PATH') or '').strip())
    if env_web:
        return env_web if env_web.endswith(os.sep) else env_web + os.sep
    trim_var = (os.environ.get('TRIM_PKGVAR') or '').strip()
    if trim_var:
        return os.path.join(trim_var, 'output', 'lighttpd', 'root') + os.sep
    data = (os.environ.get('HEIPTV_DATA_DIR') or '').strip()
    if data:
        return os.path.join(data, 'output', 'lighttpd', 'root') + os.sep
    return '/app/output/lighttpd/root/'


def web_path():
    return default_web_path()


def output_dir(web_path_value=None):
    """产物根目录（Web 根目录的上级两级，或 HEIPTV_DATA_DIR）。"""
    # 显式传入 web 根目录时按它上推，避免测试/多实例时被环境变量串台
    if web_path_value:
        wp = _clean_path(web_path_value).rstrip('/\\')
        parent = os.path.dirname(os.path.dirname(wp))
        if parent:
            return parent
    data = (os.environ.get('HEIPTV_DATA_DIR') or '').strip()
    if data:
        return data
    wp = _clean_path(default_web_path()).rstrip('/\\')
    # /app/output/lighttpd/root -> /app/output
    parent = os.path.dirname(os.path.dirname(wp))
    if parent:
        return parent
    trim_var = (os.environ.get('TRIM_PKGVAR') or '').strip()
    return os.path.join(trim_var, 'output') if trim_var else '/app/output'


def cache_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.cache')


def staging_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.staging')


def backup_dir(web_path_value=None):
    return os.path.join(output_dir(web_path_value), '.backup')


def logo_path(web_path_value=None):
    value = _clean_path((os.environ.get('LOGO_PATH') or '').strip())
    if value:
        return value if value.endswith(os.sep) else value + os.sep
    return os.path.join((web_path_value or default_web_path()).rstrip('/\\'), 'logo') + os.sep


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
