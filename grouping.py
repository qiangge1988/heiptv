#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HEIPTV 频道分组引擎（只依赖标准库）。

三套分组方案并存：
  - default：沿用 iptv.py get_group_title() 的台号/名称规则，只读；
  - smart  ：按内容重新分类，4K 置顶，频道只落一个组；
  - mine   ：读取 config/layout.json，规则 + 显式归组 + 隐藏 + 排序。

分组引擎不访问网络，也不依赖 requests；iptv.py 与 server.py 共用。
"""

import copy
import json
import os
import re
import tempfile

SCHEMES = ('default', 'smart', 'mine')
SCHEME_LABELS = {'default': '默认', 'smart': '智能', 'mine': '自定义'}

# 智能分组顺序：4K 置顶，其余按内容。空分组不会出现在产物里。
SMART_GROUP_ORDER = (
    '超高清4K', '央视', '卫视', '河北', '地方',
    '影视', '少儿', '体育', '生活纪录', '音乐戏曲', '购物', '其他',
)

NAME_4K_RE = re.compile(r'(?:4K|UHD|2160|超高清)', re.I)
CCTV_RE = re.compile(r'CCTV|央视|中央', re.I)

# 名称关键词 → 内容分组；按顺序命中第一个，未命中落「其他」。
SMART_NAME_RULES = (
    ('影视', re.compile(r'影视|电影|剧场|影院|电视剧|CHC|动作|喜剧|悬疑|家庭影院')),
    ('少儿', re.compile(r'少儿|卡通|动画|卡酷|优漫|炫动|哈哈|金鹰|动漫')),
    ('体育', re.compile(r'体育|足球|篮球|网球|高尔夫|搏击|武术|电竞|台球|赛车|垂钓|竞技')),
    ('生活纪录', re.compile(
        r'纪录|纪实|生活|健康|科教|农业|探索|地理|美食|旅游|法治|社会与法|新闻|财经|发现|气象')),
    ('音乐戏曲', re.compile(r'音乐|戏曲|梨园|京剧|评剧|梆子|广播|爱乐|MTV|戏剧')),
    ('购物', re.compile(r'购物|家有|优购|快乐购|风尚购|环球购|央广购|乐购')),
)

# ---------------------------------------------------------------- 分组判定

def is_4k_name(ch):
    return bool(NAME_4K_RE.search(str(ch.get('name', ''))))


def channel_num(ch):
    """用于排序的台号数字，非数字返回很大的值。"""
    raw = str(ch.get('num') if ch.get('num') is not None else ch.get('id', ''))
    return int(raw) if raw.isdigit() else 999999


def classify_smart(ch):
    """把一个频道归入智能分组（恰好一个组）。"""
    name = str(ch.get('name', ''))
    dgroup = str(ch.get('default_group', ''))

    if dgroup == '超高清4K' or ch.get('name_4k') or NAME_4K_RE.search(name):
        return '超高清4K'
    if dgroup == '央视台' or CCTV_RE.search(name):
        return '央视'
    if dgroup == '全国卫视' or '卫视' in name:
        return '卫视'
    if dgroup == '河北省台':
        return '河北'
    if dgroup in ('河北市级台', '县级台'):
        return '地方'
    for group, pattern in SMART_NAME_RULES:
        if pattern.search(name):
            return group
    if dgroup == '购物台':
        return '购物'
    return '其他'


def _group_sort(channels, title_of):
    return sorted(channels, key=lambda ch: (
        channel_num(ch), str(ch.get('name', '')), str(ch.get('id', ''))))


def default_groups(channels):
    buckets = {}
    for ch in channels:
        title = str(ch.get('default_group') or '其他')
        buckets.setdefault(title, []).append(ch)
    return [
        {'id': 'default:' + title, 'title': title, 'channels': list(items)}
        for title, items in buckets.items()
    ]


def smart_groups(channels):
    buckets = {title: [] for title in SMART_GROUP_ORDER}
    for ch in channels:
        buckets[classify_smart(ch)].append(ch)
    groups = []
    for title in SMART_GROUP_ORDER:
        if buckets[title]:
            groups.append({
                'id': 'smart:' + title,
                'title': title,
                'channels': buckets[title],
            })
    return groups


# ---------------------------------------------------------------- 自定义布局

LAYOUT_FILE_NAME = 'layout.json'
MINE_GROUP_LIMIT = 50
MINE_TITLE_LIMIT = 24
MINE_RULE_LIMIT = 500
MINE_CHANNEL_LIMIT = 4096
MINE_LAYOUT_BYTES = 262144
MINE_OTHER_ID = ':other'
MINE_GROUP_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,32}$')
MINE_RULE_TYPES = ('channel', 'default_group', 'match', 'flag')
MINE_FLAGS = ('has_catchup', 'has_fcc', 'name_4k')


def _valid_channel_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 64
            and all(c.isprintable() and not c.isspace() for c in value))


def _valid_rule(rule):
    if not isinstance(rule, dict):
        return False
    rtype = rule.get('type')
    if rtype not in MINE_RULE_TYPES:
        return False
    if rtype == 'channel':
        return _valid_channel_id(rule.get('id'))
    if rtype == 'default_group':
        value = rule.get('value')
        return isinstance(value, str) and 0 < len(value) <= 64
    if rtype == 'flag':
        return rule.get('flag') in MINE_FLAGS
    field, op, val = rule.get('field'), rule.get('op'), rule.get('value')
    if field not in ('name', 'num') or op not in ('contains', 'equals', 'regex'):
        return False
    if not isinstance(val, str) or not val or len(val) > 64:
        return False
    if op == 'regex':
        try:
            re.compile(val)
        except re.error:
            return False
    return True


def rule_match(ch, rule):
    rtype = rule.get('type')
    if rtype == 'channel':
        return str(ch.get('id')) == str(rule.get('id'))
    if rtype == 'default_group':
        return str(ch.get('default_group', '')) == rule.get('value')
    if rtype == 'flag':
        flag = rule.get('flag')
        if flag == 'has_catchup':
            return bool(ch.get('has_catchup'))
        if flag == 'has_fcc':
            return bool(ch.get('has_fcc'))
        if flag == 'name_4k':
            return bool(ch.get('name_4k'))
        return False
    if rtype == 'match':
        field, op, val = rule.get('field'), rule.get('op'), rule.get('value')
        src = str(ch.get('name', '')) if field == 'name' else str(ch.get('num', ch.get('id', '')))
        if op == 'contains':
            return val in src
        if op == 'equals':
            return src == val
        if op == 'regex':
            try:
                return re.search(val, src) is not None
            except re.error:
                return False
    return False


def validate_layout(layout):
    """返回 (规范化后的布局, 错误信息)。错误信息为空表示通过。"""
    if not isinstance(layout, dict):
        return None, '布局必须是 JSON 对象'
    groups = layout.get('groups')
    if not isinstance(groups, list):
        return None, 'groups 必须是数组'
    if len(groups) > MINE_GROUP_LIMIT:
        return None, '分组不能超过 %d 个' % MINE_GROUP_LIMIT

    seen = set()
    total_rules = 0
    total_channel_refs = 0
    out_groups = []
    for group in groups:
        if not isinstance(group, dict):
            return None, '分组项必须是对象'
        gid = group.get('id')
        if not isinstance(gid, str) or not MINE_GROUP_ID_RE.fullmatch(gid):
            return None, '分组 id 只能包含字母、数字、下划线和短横线（1-32 位）'
        if gid in seen:
            return None, '分组 id 重复：%s' % gid
        seen.add(gid)
        title = group.get('title')
        if not isinstance(title, str) or not title.strip():
            return None, '分组标题不能为空'
        title = title.strip()
        if len(title) > MINE_TITLE_LIMIT:
            return None, '分组标题不能超过 %d 个字符：%s' % (MINE_TITLE_LIMIT, title)
        rules = group.get('rules') or []
        if not isinstance(rules, list):
            return None, '分组「%s」的 rules 必须是数组' % title
        for rule in rules:
            if not _valid_rule(rule):
                return None, '分组「%s」里有无效规则' % title
        total_rules += len(rules)
        order = group.get('order') or []
        if not isinstance(order, list) or not all(_valid_channel_id(x) for x in order):
            return None, '分组「%s」的 order 必须是频道 ID 数组' % title
        total_channel_refs += len(order)
        out_groups.append({
            'id': gid,
            'title': title,
            'rules': copy.deepcopy(rules),
            'multi': bool(group.get('multi')),
            'order': list(dict.fromkeys(order)),
        })

    if total_rules > MINE_RULE_LIMIT:
        return None, '规则总数不能超过 %d 条' % MINE_RULE_LIMIT

    placements = layout.get('placements') or {}
    if not isinstance(placements, dict):
        return None, 'placements 必须是对象'
    out_placements = {}
    for cid, gids in placements.items():
        if not _valid_channel_id(cid) or not isinstance(gids, list):
            return None, 'placements 必须把频道 ID 映射到分组 id 数组'
        if not all(isinstance(gid, str) and (gid in seen or gid == MINE_OTHER_ID) for gid in gids):
            return None, 'placements 引用了不存在的分组 id'
        unique = list(dict.fromkeys(gids))
        if MINE_OTHER_ID in unique and len(unique) > 1:
            return None, '「其他」不能和自定义分组同时指定'
        total_channel_refs += 1 + len(unique)
        out_placements[cid] = unique

    if total_channel_refs > MINE_CHANNEL_LIMIT:
        return None, '频道编辑引用不能超过 %d 项' % MINE_CHANNEL_LIMIT

    hide = layout.get('hide') or []
    if not isinstance(hide, list):
        return None, 'hide 必须是数组'
    for rule in hide:
        if not _valid_rule(rule):
            return None, '隐藏列表里有无效规则'

    order = layout.get('order') or []
    if not isinstance(order, list):
        return None, 'order 必须是数组'
    out_order = []
    for item in order:
        if not isinstance(item, dict):
            return None, '排序项必须是对象'
        pos = item.get('pos')
        if not isinstance(pos, int) or isinstance(pos, bool) or pos < 1:
            return None, '排序位次必须是正整数'
        rule = {k: v for k, v in item.items() if k != 'pos'}
        if not _valid_rule(rule):
            return None, '排序项里有无效规则'
        out_order.append(dict(rule, pos=pos))

    return {
        'version': 1,
        'seeded_from': layout.get('seeded_from') or 'default',
        'groups': out_groups,
        'placements': out_placements,
        'hide': copy.deepcopy(hide),
        'order': out_order,
        'renumber': bool(layout.get('renumber')),
    }, ''


def seed_layout(channels):
    """首次运行时按现有默认分组生成种子布局（之后永不自动覆盖）。"""
    groups = []
    seen = set()
    for ch in channels:
        title = str(ch.get('default_group') or '其他')
        if title in seen:
            continue
        seen.add(title)
        if len(groups) >= MINE_GROUP_LIMIT:
            break
        groups.append({
            'id': 'g%d' % (len(groups) + 1),
            'title': title[:MINE_TITLE_LIMIT],
            'rules': [{'type': 'default_group', 'value': title}],
            'multi': False,
            'order': [],
        })
    return {
        'version': 1,
        'seeded_from': 'default',
        'groups': groups,
        'placements': {},
        'hide': [],
        'order': [],
        'renumber': False,
    }


def deserialize_layout(raw):
    """从 JSON 字符串/字节解析校验，返回 (layout, error)。"""
    if isinstance(raw, bytes):
        if len(raw) > MINE_LAYOUT_BYTES:
            return None, 'layout.json 超过 %d 字节' % MINE_LAYOUT_BYTES
        try:
            raw = raw.decode('utf-8')
        except UnicodeDecodeError:
            return None, 'layout.json 不是 UTF-8 编码'
    if isinstance(raw, str):
        if len(raw.encode('utf-8')) > MINE_LAYOUT_BYTES:
            return None, 'layout.json 超过 %d 字节' % MINE_LAYOUT_BYTES
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            return None, 'JSON 解析失败：%s' % exc
    return validate_layout(raw)


def load_layout_file(path):
    """读取 layout.json。文件不存在返回 (None, '')；损坏返回 (None, 原因)。"""
    try:
        with open(path, 'rb') as f:
            raw = f.read(MINE_LAYOUT_BYTES + 1)
    except FileNotFoundError:
        return None, ''
    except OSError as exc:
        return None, '读取失败：%s' % exc
    return deserialize_layout(raw)


def save_layout_file(path, layout):
    """校验并原子写入 layout.json；返回 (规范化布局, 错误信息)。"""
    normalized, err = validate_layout(layout)
    if err:
        return None, err
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix='.layout.', suffix='.tmp', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(normalized, f, ensure_ascii=False, indent=2)
            f.write('\n')
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return normalized, ''


def load_or_seed_layout(path, channels):
    """读布局；不存在时（仅内存/由调用方决定是否落盘）返回种子。"""
    layout, err = load_layout_file(path)
    if layout is not None:
        return layout, ''
    if err:
        return seed_layout(channels), 'layout.json 无效，已退回默认种子：%s' % err
    return seed_layout(channels), ''


def mine_buckets(channels, layout):
    """按 layout 求值：返回 (有序分组列表, 统计信息)。

    规则与 jsydiptv 保持一致：
      · groups 顺序即输出顺序；一个频道自动规则只进第一个命中的组；
      · 只有标了 multi 的组会额外收录后续命中的频道；
      · placements 显式指定覆盖自动规则；值为空数组表示隐藏；
      · hide 规则命中的频道隐藏（显式 placements 优先）；
      · 未命中任何分组的频道落末尾「其他」。
    """
    groups = layout.get('groups') or []
    view = layout.get('view_groups') or None
    placements = layout.get('placements') or {}
    hide = layout.get('hide') or []
    order = layout.get('order') or []

    pos_of = {}
    for item in order:
        rule = {k: v for k, v in item.items() if k != 'pos'}
        for ch in channels:
            if rule_match(ch, rule):
                pos_of.setdefault(str(ch.get('id')), item['pos'])

    by_gid = {g['id']: i for i, g in enumerate(groups)}
    buckets = [[] for _ in groups]
    ungrouped = []
    hidden = 0

    for ch in channels:
        cid = str(ch.get('id'))
        if cid in placements:
            targets_raw = placements[cid]
            if not targets_raw:
                hidden += 1
                continue
        else:
            if any(rule_match(ch, r) for r in hide):
                hidden += 1
                continue
            targets_raw = None

        if targets_raw is not None:
            target_ids = list(targets_raw)
            emitted = False
            for gid in target_ids:
                if gid in by_gid:
                    buckets[by_gid[gid]].append(ch)
                    emitted = True
                elif gid == MINE_OTHER_ID:
                    ungrouped.append(ch)
                    emitted = True
            if not emitted:
                ungrouped.append(ch)
            continue

        hits = [i for i, g in enumerate(groups)
                if any(rule_match(ch, r) for r in g.get('rules') or [])]
        if not hits:
            ungrouped.append(ch)
            continue
        buckets[hits[0]].append(ch)
        for i in hits[1:]:
            if groups[i].get('multi'):
                buckets[i].append(ch)

    big = 10 ** 9

    def ch_sort_key(ch, rank):
        return (
            rank.get(str(ch.get('id')), big),
            pos_of.get(str(ch.get('id')), big),
            channel_num(ch),
            str(ch.get('name', '')),
        )

    ordered_groups = []
    entry_count = 0
    seen_ids = set()
    for group, bucket in zip(groups, buckets):
        if not bucket:
            continue
        rank = {}
        for idx, cid in enumerate(group.get('order') or []):
            rank.setdefault(cid, idx)
        bucket.sort(key=lambda ch: ch_sort_key(ch, rank))
        for ch in bucket:
            entry_count += 1
            seen_ids.add(str(ch.get('id')))
        ordered_groups.append({'id': group['id'], 'title': group['title'], 'channels': bucket})

    if ungrouped:
        ungrouped.sort(key=lambda ch: ch_sort_key(ch, {}))
        for ch in ungrouped:
            entry_count += 1
            seen_ids.add(str(ch.get('id')))
        ordered_groups.append({'id': MINE_OTHER_ID, 'title': '其他', 'channels': ungrouped})

    stats = {
        'groups': len(ordered_groups),
        'entries': entry_count,
        'channels': len(seen_ids),
        'multi': entry_count - len(seen_ids),
        'hidden': hidden,
        'ungrouped': len(ungrouped),
        'total': len(channels),
    }
    return ordered_groups, stats


def group_channels(channels, scheme, layout=None):
    """返回 (非空分组列表, 统计)。分组项：{id, title, channels}。"""
    if scheme not in SCHEMES:
        scheme = 'default'
    if scheme == 'default':
        groups = default_groups(channels)
        stats = {'groups': len(groups), 'entries': len(channels),
                 'channels': len(channels), 'multi': 0, 'hidden': 0,
                 'ungrouped': 0, 'total': len(channels)}
        return groups, stats
    if scheme == 'smart':
        groups = smart_groups(channels)
        stats = {'groups': len(groups), 'entries': len(channels),
                 'channels': len(channels), 'multi': 0, 'hidden': 0,
                 'ungrouped': 0, 'total': len(channels)}
        return groups, stats
    # mine
    if layout is None:
        layout = seed_layout(channels)
    else:
        normalized, err = validate_layout(layout)
        layout = normalized if not err else seed_layout(channels)
    return mine_buckets(channels, layout)


def entries_from_groups(groups):
    """把分组列表摊平成 [(频道, 分组标题, 分组 id)]。"""
    entries = []
    for group in groups:
        for ch in group.get('channels') or []:
            entries.append((ch, group['title'], group['id']))
    return entries


def scheme_entries(channels, scheme, layout=None):
    """方案 → (entries, stats, groups)。"""
    groups, stats = group_channels(channels, scheme, layout)
    return entries_from_groups(groups), stats, groups


def renumber_map(entries, scheme, layout=None):
    """mine 方案启用 renumber 时返回频道 ID → 序号（首次出现为准）；否则空字典。"""
    if scheme != 'mine' or not layout or not layout.get('renumber'):
        return {}
    chno = {}
    for idx, (ch, _title, _gid) in enumerate(entries, 1):
        chno.setdefault(str(ch.get('id')), idx)
    return chno
