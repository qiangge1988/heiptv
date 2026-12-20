#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HEIPTV 统一订阅生成器与校验发布（只依赖标准库 + grouping）。

输入是采集快照（标准化的频道与节目数据），输出：
  - Smart.m3u / SmartLive.m3u / SmartReplay.m3u
  - Mine.m3u  / MineLive.m3u  / MineReplay.m3u
  - fongmi.json / tvbox.json
  - epg/{频道ID}/{YYYY-MM-DD}.json（FongMi 按天节目单）
  - channels.json / programs.json（前端 API 与外部分享）

生成流程：写入 output/.staging/<ts>/ → 校验 → 备份旧文件到 output/.backup/<ts>/ → 逐文件原子替换。
校验失败不触碰正式文件。
"""

import datetime
import json
import os
import re
import shutil
import time

import grouping
from heiptv_env import backup_dir, cache_dir, staging_dir

TZ8 = datetime.timezone(datetime.timedelta(hours=8))
AP_START = '${(b)yyyyMMddHHmmss}'
AP_END = '${(e)yyyyMMddHHmmss}'

SCHEME_FILE_PREFIX = {'smart': 'Smart', 'mine': 'Mine'}

NEW_ARTIFACT_FILES = (
    'Smart.m3u', 'SmartLive.m3u', 'SmartReplay.m3u',
    'Mine.m3u', 'MineLive.m3u', 'MineReplay.m3u',
    'fongmi.json', 'tvbox.json', 'channels.json', 'programs.json',
)
NEW_ARTIFACT_DIRS = ('epg',)
BACKUP_KEEP = 3


# ---------------------------------------------------------------- 快照

def parse_legacy_time(value):
    """把 'YYYYMMDDHHMMSS +0800' 转为 epoch 秒；失败返回 None。"""
    try:
        return int(datetime.datetime.strptime(value.strip(), '%Y%m%d%H%M%S %z').timestamp())
    except (ValueError, AttributeError):
        return None


def build_snapshot(channeldata, playlistdata, now_ts=None):
    """把 iptv.py 的旧元组结构整理成标准快照（可直接 JSON 化）。"""
    now_ts = int(now_ts if now_ts is not None else time.time())
    channels = []
    seen = set()
    for item in channeldata:
        if len(item) < 8:
            continue
        _index, channel_id, name, uid, group, rtsp, igmp, fcc = item[:8]
        cid = str(uid)
        if cid in seen:
            continue
        seen.add(cid)
        ch = {
            'id': cid,
            'num': cid,
            'channel_id': str(channel_id),
            'name': str(name),
            'default_group': str(group),
            'rtsp': rtsp or '',
            'igmp': igmp or '',
            'fcc': fcc or '',
            'has_catchup': bool(rtsp),
            'has_fcc': bool(fcc),
            'name_4k': bool(grouping.NAME_4K_RE.search(str(name))),
        }
        channels.append(ch)

    programs = {}
    for item in playlistdata or []:
        if len(item) < 4:
            continue
        _channel_id, uid, _name, days = item[:4]
        cid = str(uid)
        entries = []
        seen_times = set()
        for day in days or []:
            for prog in day or []:
                if len(prog) < 4:
                    continue
                _pcid, start_text, title, end_text = prog[:4]
                start = parse_legacy_time(str(start_text))
                end = parse_legacy_time(str(end_text))
                if start is None or end is None or end <= start:
                    continue
                key = (start, end, str(title))
                if key in seen_times:
                    continue
                seen_times.add(key)
                entries.append({'s': start, 'e': end, 'title': str(title)})
        if entries:
            entries.sort(key=lambda p: (p['s'], p['e']))
            programs[cid] = entries

    return {
        'version': 1,
        'updated': datetime.datetime.now(TZ8).strftime('%Y-%m-%d %H:%M:%S'),
        'updated_ts': now_ts,
        'channel_count': len(channels),
        'program_count': sum(len(v) for v in programs.values()),
        'channels': channels,
        'programs': programs,
    }


def load_snapshot(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('channels'), list):
        return None
    if not isinstance(data.get('programs'), dict):
        data['programs'] = {}
    return data


def save_snapshot(path, snapshot):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(snapshot, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


# ---------------------------------------------------------------- 配置与 URL

def options_from_env(env=None):
    env = os.environ if env is None else env
    return {
        'lan_server': (env.get('LAN_SERVER') or '').strip(),
        'bofang_server': (env.get('BOFANG_SERVER') or '').strip(),
        'live_port': (env.get('LIVE_PORT') or '5140').strip() or '5140',
        'web_port': (env.get('WEB_PORT') or '18123').strip() or '18123',
        'net_server': (env.get('NET_SERVER') or '').strip(),
        'rtsp_server_ip': (env.get('RTSP_SERVER_IP') or '').strip(),
        'fcc_enabled': (env.get('FCC_ENABLED') or '1').strip().lower()
                       not in ('0', 'false', 'no', 'off'),
        'player_url': '',
    }


def _strip_scheme(host):
    host = (host or '').strip()
    if '://' in host:
        host = host.split('://', 1)[1]
    return host.rstrip('/')


def web_base(options):
    return 'http://%s:%s' % (_strip_scheme(options.get('lan_server')), options.get('web_port'))


def bofang_base(options):
    return 'http://%s:%s' % (_strip_scheme(options.get('bofang_server')), options.get('live_port'))


def fcc_query(fcc_server, enabled):
    if not enabled or not fcc_server:
        return ''
    params = 'fcc=%s' % fcc_server
    if str(fcc_server).rsplit(':', 1)[-1] == '8027':
        params += '&fcc-type=huawei'
    return params


def _rtsp_url(ch, options):
    url = (ch.get('rtsp') or '').strip()
    if not url:
        return ''
    if not url.startswith('rtsp://'):
        url = 'rtsp://' + url
    if 'REDACTED_RTSP_SERVER' in url:
        url = url.replace('REDACTED_RTSP_SERVER', options.get('rtsp_server_ip') or '')
    return url


def _live_url(ch, options):
    igmp = (ch.get('igmp') or '').strip()
    if not igmp:
        return ''
    url = '%s/udp/%s' % (bofang_base(options), igmp)
    query = fcc_query(ch.get('fcc') or '', options.get('fcc_enabled', True))
    if query:
        url += ('&' if '?' in url else '?') + query
    return url


def _playseek(rtsp):
    sep = '&' if '?' in rtsp else '?'
    return '%s%splayseek=%s-%s' % (rtsp, sep, AP_START, AP_END)


def _attr(value):
    text = str(value)
    return text.replace('"', "'").replace('\r', ' ').replace('\n', ' ')


def _extinf(ch, group_title, options, chno=None, catchup_source=''):
    logo = '%s/logo/%s.png' % (web_base(options), ch['id'])
    number = str(chno if chno not in (None, '') else ch['id'])
    catch = ''
    if catchup_source:
        catch = ' catchup="default" catchup-days="7" catchup-source="%s"' % _attr(catchup_source)
    return ('#EXTINF:-1 tvg-id="%s" tvg-chno="%s" tvg-name="%s" tvg-logo="%s" group-title="%s"%s,%s'
            % (_attr(ch['id']), _attr(number), _attr(ch['name']), _attr(logo),
               _attr(group_title), catch, _attr(ch['name'])))


# ---------------------------------------------------------------- 产物生成

def _scheme_entries(snapshot, scheme, layout):
    channels = snapshot.get('channels') or []
    entries, stats, _groups = grouping.scheme_entries(channels, scheme, layout)
    return entries, stats


def _filter_profile(entries, options, profile, chno):
    """按播放器配置过滤并产出 (ch, group_title, chno, url, catchup_source)。"""
    rows = []
    for ch, group_title, _gid in entries:
        live = _live_url(ch, options)
        rtsp = _rtsp_url(ch, options)
        if profile == 'live':
            if not live:
                continue
            rows.append((ch, group_title, chno.get(str(ch['id']), ch['id']), live, ''))
        elif profile == 'replay':
            if not rtsp:
                continue
            rows.append((ch, group_title, chno.get(str(ch['id']), ch['id']), rtsp, _playseek(rtsp)))
        else:  # ap：HTTP 直播 + RTSP catchup-source
            if not live:
                continue
            source = _playseek(rtsp) if rtsp else ''
            rows.append((ch, group_title, chno.get(str(ch['id']), ch['id']), live, source))
    return rows


def _render_m3u(snapshot, options, layout, scheme, profile):
    entries, _stats = _scheme_entries(snapshot, scheme, layout)
    chno = grouping.renumber_map(entries, scheme, layout)
    rows = _filter_profile(entries, options, profile, chno)
    epg_url = '%s/PL.xml.gz' % web_base(options)
    lines = ['#EXTM3U name="河北联通IPTV" x-tvg-url="%s"' % _attr(epg_url)]
    for ch, group_title, number, url, source in rows:
        lines.append(_extinf(ch, group_title, options, number, source))
        lines.append(url)
    return '\n'.join(lines) + '\n', len(rows)


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def _iso_day(ts):
    return datetime.datetime.fromtimestamp(ts, TZ8).strftime('%Y-%m-%d')


def _day_start_ts(ts):
    dt = datetime.datetime.fromtimestamp(ts, TZ8)
    start = datetime.datetime(dt.year, dt.month, dt.day, tzinfo=TZ8)
    return int(start.timestamp())


def _hhmm(ts, day_start):
    seconds = int(ts - day_start)
    if seconds >= 86400:
        return '24:00'
    minutes = max(0, seconds // 60)
    return '%02d:%02d' % (minutes // 60, minutes % 60)


def write_daily_epg(epg_root, programs):
    """生成 epg/{频道ID}/{YYYY-MM-DD}.json，返回写入文件数。"""
    written = 0
    for uid, items in (programs or {}).items():
        uid = str(uid)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', uid):
            continue
        per_day = {}
        for item in items or []:
            try:
                start, end = int(item['s']), int(item['e'])
            except (KeyError, TypeError, ValueError):
                continue
            if end <= start:
                continue
            title = str(item.get('title', ''))
            day_start = _day_start_ts(start)
            while day_start < end:
                day_end = day_start + 86400
                seg_s = max(start, day_start)
                seg_e = min(end, day_end)
                if seg_e > seg_s:
                    day = _iso_day(day_start)
                    per_day.setdefault(day, []).append({
                        's': seg_s, 'e': seg_e, 'title': title, 'day_start': day_start,
                    })
                day_start = day_end
        for day, segs in per_day.items():
            segs.sort(key=lambda x: (x['s'], x['e']))
            entries = [{
                'start': _hhmm(seg['s'], seg['day_start']),
                'end': _hhmm(seg['e'], seg['day_start']),
                'title': seg['title'],
            } for seg in segs]
            folder = os.path.join(epg_root, uid)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, day + '.json'), 'w', encoding='utf-8') as f:
                json.dump({'date': day, 'epg_data': entries}, f, ensure_ascii=False,
                          separators=(',', ':'))
            written += 1
    return written


def write_artifacts(stage_dir, snapshot, options, layout):
    """把全部新增产物写入暂存目录，返回统计信息。"""
    os.makedirs(stage_dir, exist_ok=True)
    stats = {'files': 0, 'epg_files': 0, 'm3u_entries': {}}
    for scheme, prefix in SCHEME_FILE_PREFIX.items():
        for profile, suffix in (('ap', '.m3u'), ('live', 'Live.m3u'), ('replay', 'Replay.m3u')):
            content, count = _render_m3u(snapshot, options, layout, scheme, profile)
            filename = prefix + suffix
            _write_text(os.path.join(stage_dir, filename), content)
            stats['files'] += 1
            stats['m3u_entries'][filename] = count

    base = web_base(options)
    channels = snapshot.get('channels') or []
    fongmi = {
        'notice': '河北联通IPTV · %d 频道' % len(channels),
        'sites': [],
        'lives': [
            {'group': '河北联通IPTV', 'name': '智能分组', 'type': 0,
             'url': '%s/Smart.m3u' % base, 'playerType': 1},
            {'group': '河北联通IPTV', 'name': '自定义分组', 'type': 0,
             'url': '%s/Mine.m3u' % base, 'playerType': 1},
            {'group': '河北联通IPTV', 'name': '默认分组', 'type': 0,
             'url': '%s/Ku9.m3u' % base, 'playerType': 1},
        ],
        'epg': ['%s/epg/{id}/{date}.json' % base],
    }
    _write_text(os.path.join(stage_dir, 'fongmi.json'),
                json.dumps(fongmi, ensure_ascii=False, indent=2))

    tvbox = {
        'lives': [
            {'name': '河北联通IPTV·默认', 'type': 0, 'url': '%s/Ku9.m3u' % base, 'playerType': 1},
            {'name': '河北联通IPTV·智能', 'type': 0, 'url': '%s/Smart.m3u' % base, 'playerType': 1},
            {'name': '河北联通IPTV·自定义', 'type': 0, 'url': '%s/Mine.m3u' % base, 'playerType': 1},
        ],
        'epg': ['%s/PL.xml.gz' % base],
        'epg_url': '%s/PL.xml.gz' % base,
    }
    _write_text(os.path.join(stage_dir, 'tvbox.json'),
                json.dumps(tvbox, ensure_ascii=False, indent=2))

    channels_doc = []
    for ch in channels:
        channels_doc.append({
            'id': ch['id'],
            'num': ch['num'],
            'name': ch['name'],
            'channel_id': ch.get('channel_id', ''),
            'group': ch.get('default_group', ''),
            'logo': 'logo/%s.png' % ch['id'],
            'has_catchup': bool(ch.get('has_catchup')),
            'has_fcc': bool(ch.get('has_fcc')),
            'name_4k': bool(ch.get('name_4k')),
            'is_4k': bool(ch.get('name_4k') or ch.get('default_group') == '超高清4K'),
        })
    _write_text(os.path.join(stage_dir, 'channels.json'),
                json.dumps(channels_doc, ensure_ascii=False, separators=(',', ':')))
    _write_text(os.path.join(stage_dir, 'programs.json'),
                json.dumps(snapshot.get('programs') or {}, ensure_ascii=False,
                           separators=(',', ':')))
    stats['files'] += 4

    stats['epg_files'] = write_daily_epg(os.path.join(stage_dir, 'epg'),
                                         snapshot.get('programs') or {})
    return stats


# ---------------------------------------------------------------- 校验

def _validate_m3u(path, expected, errors, name):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = [line.rstrip('\n') for line in f]
    except OSError:
        errors.append('%s 无法读取' % name)
        return
    if not lines or not lines[0].startswith('#EXTM3U'):
        errors.append('%s 缺少 #EXTM3U 头' % name)
        return
    extinf = sum(1 for line in lines if line.startswith('#EXTINF'))
    if extinf != expected:
        errors.append('%s 频道数不符：期望 %d，实际 %d' % (name, expected, extinf))
    urls = [line for line in lines[1:] if line and not line.startswith('#')]
    if len(urls) != extinf:
        errors.append('%s 地址行数与 #EXTINF 不一致（%d / %d）' % (name, len(urls), extinf))
    for url in urls:
        if not (url.startswith('http://') or url.startswith('https://') or url.startswith('rtsp://')):
            errors.append('%s 含无效地址：%s' % (name, url[:60]))
            break


def validate_bundle(stage_dir, snapshot, options, layout):
    """校验暂存目录中的新增产物，返回错误列表（空表示通过）。"""
    errors = []
    for filename in NEW_ARTIFACT_FILES:
        if not os.path.isfile(os.path.join(stage_dir, filename)):
            errors.append('缺少文件：%s' % filename)

    channels = snapshot.get('channels') or []
    for scheme, prefix in SCHEME_FILE_PREFIX.items():
        entries, _stats = _scheme_entries(snapshot, scheme, layout)
        chno = grouping.renumber_map(entries, scheme, layout)
        checks = (
            (prefix + '.m3u', 'ap'),
            (prefix + 'Live.m3u', 'live'),
            (prefix + 'Replay.m3u', 'replay'),
        )
        for filename, profile in checks:
            expected = len(_filter_profile(entries, options, profile, chno))
            _validate_m3u(os.path.join(stage_dir, filename), expected, errors, filename)

    for filename in ('fongmi.json', 'tvbox.json'):
        path = os.path.join(stage_dir, filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                doc = json.load(f)
            lives = doc.get('lives')
            if not isinstance(lives, list) or not lives:
                errors.append('%s 缺少 lives' % filename)
            else:
                for item in lives:
                    url = item.get('url') if isinstance(item, dict) else ''
                    if not isinstance(url, str) or not url.startswith('http'):
                        errors.append('%s 含无效直播地址' % filename)
                        break
        except (OSError, ValueError) as exc:
            errors.append('%s 无法解析：%s' % (filename, exc))

    for filename in ('channels.json', 'programs.json'):
        path = os.path.join(stage_dir, filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8') as f:
                json.load(f)
        except (OSError, ValueError) as exc:
            errors.append('%s 无法解析：%s' % (filename, exc))

    channels_path = os.path.join(stage_dir, 'channels.json')
    if os.path.isfile(channels_path):
        try:
            with open(channels_path, 'r', encoding='utf-8') as f:
                if len(json.load(f)) != len(channels):
                    errors.append('channels.json 频道数与快照不一致')
        except (OSError, ValueError):
            pass

    programs = snapshot.get('programs') or {}
    if programs:
        epg_root = os.path.join(stage_dir, 'epg')
        if not os.path.isdir(epg_root):
            errors.append('缺少 epg 目录')
        else:
            missing = 0
            for uid in programs:
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', str(uid)):
                    continue
                folder = os.path.join(epg_root, str(uid))
                if not os.path.isdir(folder) or not any(
                        name.endswith('.json') for name in os.listdir(folder)):
                    missing += 1
            if missing:
                errors.append('%d 个有节目单的频道缺少按天 EPG 文件' % missing)
    return errors


# ---------------------------------------------------------------- 发布

def _timestamp():
    return datetime.datetime.now(TZ8).strftime('%Y%m%d-%H%M%S')


def _safe_rmtree(path):
    try:
        shutil.rmtree(path)
    except OSError:
        pass


def _prune_backups(root):
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return
    for name in names[:-BACKUP_KEEP]:
        _safe_rmtree(os.path.join(root, name))


def publish_bundle(stage_dir, web_root, web_path_value=None,
                   files=NEW_ARTIFACT_FILES, dirs=NEW_ARTIFACT_DIRS):
    """备份旧产物后，把暂存文件逐个原子替换到 Web 根目录。"""
    web_root = web_root.rstrip('/\\')
    os.makedirs(web_root, exist_ok=True)
    stamp = _timestamp()
    backup_root = backup_dir(web_path_value or web_root)
    backup_path = os.path.join(backup_root, stamp)
    os.makedirs(backup_path, exist_ok=True)

    for filename in files:
        source = os.path.join(web_root, filename)
        if os.path.isfile(source):
            try:
                shutil.copy2(source, os.path.join(backup_path, filename))
            except OSError:
                pass

    for filename in files:
        staged = os.path.join(stage_dir, filename)
        if os.path.isfile(staged):
            os.replace(staged, os.path.join(web_root, filename))

    for dirname in dirs:
        staged_dir = os.path.join(stage_dir, dirname)
        if not os.path.isdir(staged_dir):
            continue
        target_dir = os.path.join(web_root, dirname)
        for walk_root, _dirs, names in os.walk(staged_dir):
            rel = os.path.relpath(walk_root, staged_dir)
            dest_root = target_dir if rel == '.' else os.path.join(target_dir, rel)
            os.makedirs(dest_root, exist_ok=True)
            for name in names:
                os.replace(os.path.join(walk_root, name), os.path.join(dest_root, name))

    _prune_backups(backup_root)
    _safe_rmtree(stage_dir)


MINE_ARTIFACT_FILES = ('Mine.m3u', 'MineLive.m3u', 'MineReplay.m3u')


def write_mine_artifacts(stage_dir, snapshot, options, layout):
    os.makedirs(stage_dir, exist_ok=True)
    counts = {}
    for profile, filename in (('ap', 'Mine.m3u'), ('live', 'MineLive.m3u'), ('replay', 'MineReplay.m3u')):
        content, count = _render_m3u(snapshot, options, layout, 'mine', profile)
        _write_text(os.path.join(stage_dir, filename), content)
        counts[filename] = count
    return {'files': 3, 'm3u_entries': counts}


def validate_mine(stage_dir, snapshot, options, layout):
    errors = []
    entries, _stats = _scheme_entries(snapshot, 'mine', layout)
    chno = grouping.renumber_map(entries, 'mine', layout)
    for profile, filename in (('ap', 'Mine.m3u'), ('live', 'MineLive.m3u'), ('replay', 'MineReplay.m3u')):
        if not os.path.isfile(os.path.join(stage_dir, filename)):
            errors.append('缺少文件：%s' % filename)
            continue
        expected = len(_filter_profile(entries, options, profile, chno))
        _validate_m3u(os.path.join(stage_dir, filename), expected, errors, filename)
    return errors


def render_mine_and_publish(snapshot, options, layout, web_root, web_path_value=None):
    """只重渲染自定义方案的三份 M3U（布局保存后离线应用，不抓取上游）。"""
    stamp = '%s-%d' % (_timestamp(), os.getpid())
    stage_root = staging_dir(web_path_value or web_root)
    stage_dir = os.path.join(stage_root, 'mine-' + stamp)
    result = {
        'ok': False,
        'time': datetime.datetime.now(TZ8).strftime('%Y-%m-%d %H:%M:%S'),
        'errors': [],
        'stats': {},
    }
    try:
        stats = write_mine_artifacts(stage_dir, snapshot, options, layout)
        result['stats'] = stats
        errors = validate_mine(stage_dir, snapshot, options, layout)
        if errors:
            result['errors'] = errors
            _safe_rmtree(stage_dir)
            return result
        publish_bundle(stage_dir, web_root, web_path_value or web_root,
                       files=MINE_ARTIFACT_FILES, dirs=())
        result['ok'] = True
    except Exception as exc:  # noqa: BLE001
        result['errors'] = ['生成/发布异常：%r' % exc]
        _safe_rmtree(stage_dir)
    return result


def render_status_file(web_path_value=None):
    return os.path.join(cache_dir(web_path_value), 'render-status.json')


def read_render_status(web_path_value=None):
    try:
        with open(render_status_file(web_path_value), 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_render_status(web_path_value, payload):
    path = render_status_file(web_path_value)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def render_and_publish(snapshot, options, layout, web_root, web_path_value=None,
                       layout_error=''):
    """写暂存 → 校验 → 发布。返回结果字典，不抛校验异常。"""
    stamp = '%s-%d' % (_timestamp(), os.getpid())
    stage_root = staging_dir(web_path_value or web_root)
    stage_dir = os.path.join(stage_root, stamp)
    result = {
        'ok': False,
        'time': datetime.datetime.now(TZ8).strftime('%Y-%m-%d %H:%M:%S'),
        'errors': [],
        'stats': {},
    }
    try:
        stats = write_artifacts(stage_dir, snapshot, options, layout)
        result['stats'] = stats
        errors = validate_bundle(stage_dir, snapshot, options, layout)
        if layout_error:
            errors.append(layout_error)
        if errors:
            # layout 损坏退回种子的提示不阻断发布，只记录；真正校验错误才失败
            blocking = [e for e in errors if not e.startswith('layout.json')]
            result['warnings'] = errors
            if blocking:
                result['errors'] = blocking
                _write_render_status(web_path_value or web_root, result)
                _safe_rmtree(stage_dir)
                return result
        publish_bundle(stage_dir, web_root, web_path_value or web_root)
        result['ok'] = True
    except Exception as exc:  # noqa: BLE001
        result['errors'] = ['生成/发布异常：%r' % exc]
        _safe_rmtree(stage_dir)
    _write_render_status(web_path_value or web_root, result)
    return result
