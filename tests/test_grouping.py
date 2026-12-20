import json
import os
import tempfile
import unittest

import grouping


def ch(cid, name, group, **extra):
    base = {
        'id': str(cid), 'num': str(cid), 'name': name, 'default_group': group,
        'has_catchup': True, 'has_fcc': True, 'name_4k': grouping.is_4k_name({'name': name}),
    }
    base.update(extra)
    return base


class SmartGroupingTest(unittest.TestCase):
    def test_classify_examples(self):
        cases = [
            (ch(1, 'CCTV-1 4K', '超高清4K'), '超高清4K'),
            (ch(2, 'CCTV-2 财经', '央视台'), '央视'),
            (ch(3, '湖南卫视', '全国卫视'), '卫视'),
            (ch(4, '河北公共', '河北省台'), '河北'),
            (ch(5, '石家庄新闻', '河北市级台'), '地方'),
            (ch(6, '卡酷少儿', '数字节目'), '少儿'),
            (ch(7, 'CCTV-5+ 体育赛事', '央视台'), '央视'),
            (ch(8, '某影视剧场', '数字节目'), '影视'),
            (ch(9, '某某购物', '购物台'), '购物'),
            (ch(10, '未知数字节目', '数字节目'), '其他'),
        ]
        for channel, expected in cases:
            self.assertEqual(grouping.classify_smart(channel), expected, channel['name'])

    def test_smart_group_order_and_structure(self):
        channels = [ch(3, '湖南卫视', '全国卫视'), ch(1, 'CCTV-1', '央视台'), ch(2, '未知', '数字节目')]
        groups, stats = grouping.group_channels(channels, 'smart')
        self.assertEqual([g['title'] for g in groups], ['央视', '卫视', '其他'])
        self.assertEqual(stats['entries'], 3)
        self.assertEqual(groups[0]['channels'][0]['id'], '1')

    def test_default_grouping_keeps_order(self):
        channels = [ch(3, 'c', 'B'), ch(1, 'a', 'A'), ch(2, 'b', 'B')]
        groups, _ = grouping.group_channels(channels, 'default')
        self.assertEqual([g['title'] for g in groups], ['B', 'A'])
        self.assertEqual([c['id'] for c in groups[0]['channels']], ['3', '2'])


class LayoutValidationTest(unittest.TestCase):
    def sample(self):
        return {
            'version': 1,
            'groups': [
                {'id': 'g1', 'title': '央视', 'rules': [{'type': 'default_group', 'value': '央视台'}]},
                {'id': 'g2', 'title': '我的体育', 'rules': [
                    {'type': 'match', 'field': 'name', 'op': 'contains', 'value': '体育'}]},
            ],
            'placements': {'1': ['g1'], '5': []},
            'hide': [{'type': 'match', 'field': 'name', 'op': 'contains', 'value': '广告'}],
            'order': [{'type': 'flag', 'flag': 'name_4k', 'pos': 1}],
            'renumber': False,
        }

    def test_seed_layout_valid(self):
        channels = [ch(1, 'CCTV-1', '央视台'), ch(2, '湖南卫视', '全国卫视')]
        seed = grouping.seed_layout(channels)
        normalized, err = grouping.validate_layout(seed)
        self.assertEqual(err, '')
        self.assertEqual([g['title'] for g in normalized['groups']], ['央视台', '全国卫视'])

    def test_valid_layout_normalizes(self):
        normalized, err = grouping.validate_layout(self.sample())
        self.assertEqual(err, '')
        self.assertEqual(normalized['placements']['1'], ['g1'])
        self.assertEqual(normalized['order'][0]['pos'], 1)

    def test_invalid_layouts(self):
        layout = self.sample()
        layout['groups'][1]['id'] = 'g1'
        self.assertIn('重复', grouping.validate_layout(layout)[1])

        layout = self.sample()
        layout['groups'][0]['rules'] = [
            {'type': 'match', 'field': 'name', 'op': 'regex', 'value': '['}]
        self.assertIn('无效规则', grouping.validate_layout(layout)[1])

        layout = self.sample()
        layout['placements'] = {'1': ['missing']}
        self.assertIn('不存在', grouping.validate_layout(layout)[1])

        layout = self.sample()
        layout['placements'] = {'1': [':other', 'g1']}
        self.assertIn('不能和', grouping.validate_layout(layout)[1])

        layout = self.sample()
        layout['groups'][0]['title'] = 'x' * 25
        self.assertIn('不能超过', grouping.validate_layout(layout)[1])

        layout = self.sample()
        layout['order'] = [{'type': 'flag', 'flag': 'name_4k', 'pos': 0}]
        self.assertIn('正整数', grouping.validate_layout(layout)[1])

        self.assertIn('必须是 JSON', grouping.validate_layout([])[1])
        self.assertIn('超过', grouping.deserialize_layout('x' * (grouping.MINE_LAYOUT_BYTES + 1))[1])

    def test_save_and_load_seed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'layout.json')
            layout, err = grouping.load_layout_file(path)
            self.assertIsNone(layout)
            self.assertEqual(err, '')
            seed = grouping.seed_layout([ch(1, 'CCTV-1', '央视台')])
            saved, err = grouping.save_layout_file(path, seed)
            self.assertEqual(err, '')
            loaded, err = grouping.load_layout_file(path)
            self.assertEqual(err, '')
            self.assertEqual(loaded, saved)
            with open(path, 'w', encoding='utf-8') as f:
                f.write('{bad json')
            loaded, err = grouping.load_layout_file(path)
            self.assertIsNone(loaded)
            self.assertTrue(err)


class MineBucketsTest(unittest.TestCase):
    def channels(self):
        return [
            ch(1, 'CCTV-1 综合', '央视台'),
            ch(2, 'CCTV-5 体育', '央视台'),
            ch(3, '湖南卫视', '全国卫视'),
            ch(4, '广告频道', '数字节目'),
            ch(5, '本地台', '河北市级台'),
        ]

    def layout(self):
        return {
            'groups': [
                {'id': 'g1', 'title': '央视', 'rules': [{'type': 'default_group', 'value': '央视台'}]},
                {'id': 'g2', 'title': '体育', 'multi': True, 'rules': [
                    {'type': 'match', 'field': 'name', 'op': 'contains', 'value': '体育'}]},
                {'id': 'g3', 'title': '四K', 'rules': [{'type': 'flag', 'flag': 'name_4k'}]},
            ],
            'placements': {'5': ['g1']},
            'hide': [{'type': 'match', 'field': 'name', 'op': 'contains', 'value': '广告'}],
            'order': [{'type': 'flag', 'flag': 'name_4k', 'pos': 1}],
            'renumber': False,
        }

    def test_rules_multi_hide_placements(self):
        layout, err = grouping.validate_layout(self.layout())
        self.assertEqual(err, '')
        groups, stats = grouping.mine_buckets(self.channels(), layout)
        titles = {g['title']: [c['id'] for c in g['channels']] for g in groups}
        self.assertEqual(titles['央视'], ['1', '2', '5'])
        self.assertEqual(titles['体育'], ['2'])
        self.assertEqual(titles['其他'], ['3'])
        self.assertEqual(stats['hidden'], 1)
        self.assertNotIn('4', sum(titles.values(), []))

    def test_placement_override_and_hide_all(self):
        layout = grouping.validate_layout(self.layout())[0]
        layout['placements']['1'] = ['g2']
        layout['placements']['2'] = []
        groups, stats = grouping.mine_buckets(self.channels(), layout)
        titles = {g['title']: [c['id'] for c in g['channels']] for g in groups}
        self.assertEqual(titles['体育'], ['1'])
        self.assertNotIn('2', sum(titles.values(), []))
        self.assertEqual(stats['hidden'], 2)

        layout['placements'] = {str(i): [] for i in range(1, 6)}
        groups, stats = grouping.mine_buckets(self.channels(), layout)
        self.assertEqual(groups, [])
        self.assertEqual(stats['entries'], 0)

    def test_group_order_sorting_and_renumber(self):
        channels = [
            ch(3, 'CCTV-3', '央视台'), ch(1, 'CCTV-1', '央视台'), ch(2, 'CCTV-2', '央视台')]
        layout = grouping.validate_layout({
            'groups': [
                {'id': 'g1', 'title': '央视', 'rules': [{'type': 'default_group', 'value': '央视台'}],
                 'order': ['3', '1']},
            ],
        })[0]
        groups, _ = grouping.mine_buckets(channels, layout)
        self.assertEqual([c['id'] for c in groups[0]['channels']], ['3', '1', '2'])
        entries = grouping.entries_from_groups(groups)
        layout['renumber'] = True
        self.assertEqual(grouping.renumber_map(entries, 'mine', layout), {'3': 1, '1': 2, '2': 3})


if __name__ == '__main__':
    unittest.main()
