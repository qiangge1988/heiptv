import json
import os
import tempfile
import unittest
from unittest import mock

import grouping
import subscriptions


def legacy_fixture():
    channeldata = [
        (1, 'ch1', 'CCTV-1 综合', '1', '央视台',
         'rtsp://10.0.0.1/live/1.smil?token=abc', '239.1.1.1:8012', '10.7.10.1:8027'),
        (2, 'ch5', 'CCTV-5 体育', '5', '央视台',
         'rtsp://10.0.0.1/live/5.smil', '239.1.1.5:8012', ''),
        (3, 'ch30', '河北卫视', '30', '全国卫视',
         'rtsp://10.0.0.1/live/30.smil', '239.1.1.30:8012', '10.7.10.1:8027'),
    ]
    playlistdata = [
        ('ch1', '1', 'CCTV-1 综合', [[
            ('ch1', '20261220120000 +0800', '新闻30分', '20261220130000 +0800'),
            ('ch1', '20261220235900 +0800', '午夜剧场', '20261221001000 +0800'),
        ]]),
        ('ch5', '5', 'CCTV-5 体育', [[
            ('ch5', '20261220190000 +0800', '体育新闻', '20261220200000 +0800'),
        ]]),
        ('ch30', '30', '河北卫视', [[]]),
    ]
    return channeldata, playlistdata


def options():
    return {
        'lan_server': '192.168.1.10',
        'bofang_server': '192.168.1.20',
        'live_port': '5140',
        'web_port': '18123',
        'net_server': '',
        'rtsp_server_ip': '10.0.0.1',
        'fcc_enabled': True,
    }


class SnapshotTest(unittest.TestCase):
    def test_build_snapshot(self):
        channeldata, playlistdata = legacy_fixture()
        snap = subscriptions.build_snapshot(channeldata, playlistdata, now_ts=123456)
        self.assertEqual(snap['channel_count'], 3)
        self.assertEqual(snap['program_count'], 3)
        ch = snap['channels'][0]
        self.assertEqual((ch['id'], ch['name'], ch['default_group']), ('1', 'CCTV-1 综合', '央视台'))
        self.assertTrue(ch['has_fcc'] and ch['has_catchup'])
        self.assertFalse(snap['channels'][1]['has_fcc'])
        progs = snap['programs']['1']
        self.assertEqual(len(progs), 2)
        self.assertEqual(progs[0]['title'], '新闻30分')
        self.assertEqual(progs[0]['e'] - progs[0]['s'], 3600)
        # +0800 12:00 == 04:00 UTC
        import datetime
        self.assertEqual(progs[0]['s'], int(datetime.datetime(
            2026, 12, 20, 4, 0, tzinfo=datetime.timezone.utc).timestamp()))

    def test_url_helpers(self):
        opts = options()
        self.assertEqual(subscriptions.web_base(opts), 'http://192.168.1.10:18123')
        self.assertEqual(subscriptions.bofang_base(opts), 'http://192.168.1.20:5140')
        self.assertEqual(subscriptions.fcc_query('10.7.10.1:8027', True), 'fcc=10.7.10.1:8027&fcc-type=huawei')
        self.assertEqual(subscriptions.fcc_query('10.7.10.1:8028', True), 'fcc=10.7.10.1:8028')
        self.assertEqual(subscriptions.fcc_query('10.7.10.1:8027', False), '')
        ch = {'rtsp': 'rtsp://10.0.0.1/x.smil?a=1', 'igmp': '239.1.1.1:8012', 'fcc': '10.7.10.1:8027'}
        self.assertEqual(
            subscriptions._live_url(ch, opts),
            'http://192.168.1.20:5140/udp/239.1.1.1:8012?fcc=10.7.10.1:8027&fcc-type=huawei')
        self.assertEqual(
            subscriptions._playseek(ch['rtsp']),
            'rtsp://10.0.0.1/x.smil?a=1&playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}')


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.output = os.path.join(self.tmp.name, 'output')
        self.web = os.path.join(self.output, 'lighttpd', 'root')
        os.makedirs(self.web)
        channeldata, playlistdata = legacy_fixture()
        self.snapshot = subscriptions.build_snapshot(channeldata, playlistdata)
        self.opts = options()
        self.layout = grouping.validate_layout({
            'groups': [
                {'id': 'g1', 'title': '央视', 'rules': [{'type': 'default_group', 'value': '央视台'}]},
            ],
            'placements': {},
            'hide': [],
            'order': [],
            'renumber': False,
        })[0]

    def tearDown(self):
        self.tmp.cleanup()

    def render(self):
        return subscriptions.render_and_publish(
            self.snapshot, self.opts, self.layout, self.web, self.web)

    def test_render_publish_outputs(self):
        result = self.render()
        self.assertTrue(result['ok'], result)
        for name in subscriptions.NEW_ARTIFACT_FILES:
            self.assertTrue(os.path.isfile(os.path.join(self.web, name)), name)
        smart = open(os.path.join(self.web, 'Smart.m3u'), encoding='utf-8').read()
        self.assertTrue(smart.startswith('#EXTM3U'))
        self.assertIn('x-tvg-url="http://192.168.1.10:18123/PL.xml.gz"', smart)
        self.assertIn('tvg-id="1" tvg-chno="1"', smart)
        self.assertIn('group-title="央视"', smart)
        self.assertIn('catchup-source="rtsp://10.0.0.1/live/1.smil?token=abc&playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}"', smart)
        self.assertIn('http://192.168.1.20:5140/udp/239.1.1.1:8012?fcc=10.7.10.1:8027&fcc-type=huawei', smart)
        self.assertEqual(smart.count('#EXTINF'), 3)
        # 没有 FCC 的频道不附加 fcc 参数
        self.assertIn('http://192.168.1.20:5140/udp/239.1.1.5:8012\n', smart)

        replay = open(os.path.join(self.web, 'MineReplay.m3u'), encoding='utf-8').read()
        self.assertIn('\nrtsp://10.0.0.1/live/5.smil\n', replay)
        self.assertIn('catchup="default"', replay)
        live = open(os.path.join(self.web, 'SmartLive.m3u'), encoding='utf-8').read()
        self.assertNotIn('catchup-source', live)

        fongmi = json.load(open(os.path.join(self.web, 'fongmi.json'), encoding='utf-8'))
        self.assertEqual([x['name'] for x in fongmi['lives']], ['智能分组', '自定义分组', '默认分组'])
        self.assertEqual(fongmi['epg'], ['http://192.168.1.10:18123/epg/{id}/{date}.json'])
        tvbox = json.load(open(os.path.join(self.web, 'tvbox.json'), encoding='utf-8'))
        self.assertEqual(len(tvbox['lives']), 3)
        self.assertEqual(tvbox['epg_url'], 'http://192.168.1.10:18123/PL.xml.gz')

        channels = json.load(open(os.path.join(self.web, 'channels.json'), encoding='utf-8'))
        self.assertEqual(len(channels), 3)
        programs = json.load(open(os.path.join(self.web, 'programs.json'), encoding='utf-8'))
        self.assertEqual(len(programs['1']), 2)

        day = json.load(open(os.path.join(self.web, 'epg', '1', '2026-12-20.json'), encoding='utf-8'))
        self.assertEqual(day['date'], '2026-12-20')
        self.assertEqual([x['start'] for x in day['epg_data']], ['12:00', '23:59'])
        self.assertEqual(day['epg_data'][1]['end'], '24:00')
        next_day = json.load(open(os.path.join(self.web, 'epg', '1', '2026-12-21.json'), encoding='utf-8'))
        self.assertEqual(next_day['epg_data'][0]['start'], '00:00')
        self.assertEqual(next_day['epg_data'][0]['end'], '00:10')

        status = subscriptions.read_render_status(self.web)
        self.assertTrue(status['ok'])

    def test_backup_created_on_second_render(self):
        self.assertTrue(self.render()['ok'])
        self.assertTrue(self.render()['ok'])
        backup_root = os.path.join(self.output, '.backup')
        backups = os.listdir(backup_root)
        self.assertTrue(backups)
        # 备份里应有上一版 Smart.m3u
        found = any(os.path.isfile(os.path.join(backup_root, b, 'Smart.m3u')) for b in backups)
        self.assertTrue(found)

    def test_validation_failure_keeps_old_files(self):
        self.assertTrue(self.render()['ok'])
        old = open(os.path.join(self.web, 'Smart.m3u'), encoding='utf-8').read()
        broken = 'not an m3u'

        real_write = subscriptions.write_artifacts

        def fake_write(stage_dir, snapshot, options, layout):
            stats = real_write(stage_dir, snapshot, options, layout)
            with open(os.path.join(stage_dir, 'Smart.m3u'), 'w', encoding='utf-8') as f:
                f.write(broken)
            return stats

        with mock.patch.object(subscriptions, 'write_artifacts', side_effect=fake_write):
            result = self.render()
        self.assertFalse(result['ok'])
        self.assertTrue(any('Smart.m3u' in e for e in result['errors']))
        self.assertEqual(open(os.path.join(self.web, 'Smart.m3u'), encoding='utf-8').read(), old)

    def test_layout_renumber_and_hide(self):
        self.layout['groups'][0]['order'] = ['5', '1']
        self.layout['placements'] = {'30': [], '5': ['g1']}
        self.layout['renumber'] = True
        result = self.render()
        self.assertTrue(result['ok'], result)
        mine = open(os.path.join(self.web, 'Mine.m3u'), encoding='utf-8').read()
        self.assertEqual(mine.count('#EXTINF'), 2)
        self.assertNotIn('河北卫视', mine)
        self.assertRegex(mine, r'tvg-id="5" tvg-chno="1"[^\n]*\nhttp')
        self.assertRegex(mine, r'tvg-id="1" tvg-chno="2"')
        # 智能方案不受自定义布局影响
        smart = open(os.path.join(self.web, 'Smart.m3u'), encoding='utf-8').read()
        self.assertEqual(smart.count('#EXTINF'), 3)


if __name__ == '__main__':
    unittest.main()
