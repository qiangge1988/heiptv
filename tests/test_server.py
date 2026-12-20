import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

# 在导入 server 前设置运行环境（server 在 import 时读取 ADMIN_TOKEN 等）
_TMP = tempfile.mkdtemp(prefix='heiptv-server-test-')
_OUTPUT = os.path.join(_TMP, 'output')
_WEB = _OUTPUT
_CONFIG = os.path.join(_TMP, 'config')
KEY = 'unit-key-' + str(os.getpid())
os.makedirs(_WEB, exist_ok=True)
os.makedirs(_CONFIG, exist_ok=True)
os.environ.update({
    'HEIPTV_CONFIG_DIR': _CONFIG,
    'WEB_PATH': _WEB,
    'ADMIN_TOKEN': KEY,
    'LAN_SERVER': '192.168.1.10',
    'BOFANG_SERVER': '192.168.1.20',
    'WEB_PORT': '18123',
    'LIVE_PORT': '5140',
    'HEIPTV_SCHEDULE_ENABLED': '0',
    'HEIPTV_INITIAL_REFRESH': '0',
})

import grouping  # noqa: E402
import server  # noqa: E402
import subscriptions  # noqa: E402

try:
    from tests.test_subscriptions import legacy_fixture, options  # noqa: E402
except ImportError:  # unittest discover -s tests
    from test_subscriptions import legacy_fixture, options  # noqa: E402


class ServerApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(os.path.join(_WEB, 'logo'), exist_ok=True)
        with open(os.path.join(_WEB, 'logo', '1.png'), 'wb') as f:
            f.write(b'\x89PNG\r\n\x1a\n')
        with open(os.path.join(_WEB, 'logo', 'index.html'), 'w', encoding='utf-8') as f:
            f.write('<html>logo page</html>')
        channeldata, playlistdata = legacy_fixture()
        cls.snapshot = subscriptions.build_snapshot(channeldata, playlistdata)
        cls.opts = options()
        cls.layout = grouping.validate_layout({
            'groups': [
                {'id': 'g1', 'title': '央视', 'rules': [{'type': 'default_group', 'value': '央视台'}]},
            ],
        })[0]
        saved, err = grouping.save_layout_file(os.path.join(_CONFIG, 'layout.json'), cls.layout)
        assert not err, err
        cls.layout = saved
        result = subscriptions.render_and_publish(cls.snapshot, cls.opts, cls.layout, _WEB, _WEB)
        assert result['ok'], result
        subscriptions.save_snapshot(os.path.join(_OUTPUT, '.cache', 'snapshot.json'), cls.snapshot)
        with open(os.path.join(_WEB, 'PL.xml.gz'), 'wb') as f:
            f.write(b'gzip-placeholder')
        cls.httpd = server.Server(('127.0.0.1', 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(_TMP, ignore_errors=True)

    # ---- HTTP 工具
    def url(self, path):
        return 'http://127.0.0.1:%d%s' % (self.port, path)

    def request(self, path, method='GET', body=None, headers=None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(self.url(path), data=data, method=method)
        if body is not None:
            req.add_header('Content-Type', 'application/json')
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def get_json(self, path, headers=None):
        code, _headers, body = self.request(path, headers=headers)
        return code, json.loads(body.decode('utf-8'))

    def post_json(self, path, body, headers=None):
        code, _headers, payload = self.request(path, method='POST', body=body, headers=headers)
        return code, json.loads(payload.decode('utf-8'))

    # ---- 静态与新前端
    def test_ui_and_static_files(self):
        code, headers, body = self.request('/')
        self.assertEqual(code, 200)
        self.assertIn('text/html', headers.get('Content-Type'))
        self.assertIn('HEIPTV', body.decode('utf-8'))
        self.assertIn('/ui/app.js', body.decode('utf-8'))
        code, _headers, body = self.request('/ui/app.js')
        self.assertEqual(code, 200)
        self.assertIn('renderWatch', body.decode('utf-8'))
        code, _headers, body = self.request('/Smart.m3u')
        self.assertEqual(code, 200)
        self.assertIn('application/vnd.apple.mpegurl', _headers.get('Content-Type'))
        self.assertTrue(body.startswith(b'#EXTM3U'))
        code, _headers, _body = self.request('/logo/1.png')
        self.assertEqual(code, 200)
        code, _headers, body = self.request('/logo/')
        self.assertEqual(code, 200)
        self.assertIn(b'logo page', body)
        code, _headers, _body = self.request('/.env')
        self.assertEqual(code, 404)
        code, _headers, _body = self.request('/../config/.env')
        self.assertEqual(code, 404)

    def test_status_and_config(self):
        code, data = self.get_json('/api/status')
        self.assertEqual(code, 200)
        self.assertTrue(data['snapshot_ready'])
        self.assertEqual(data['channel_count'], 3)
        self.assertIn('Smart.m3u', data['files'])
        self.assertTrue(data['files']['Smart.m3u']['exists'])
        self.assertEqual(data['web_port'], '18123')
        self.assertEqual(data['player_url'], 'http://192.168.1.20:5140/player')
        code, data = self.get_json('/api/config')
        self.assertEqual(code, 200)
        self.assertEqual(data['config']['USER_ID'], '未设置')
        self.assertEqual(data['config']['ADMIN_TOKEN'], '已设置')

    def test_channels_api(self):
        code, data = self.get_json('/api/channels?scheme=smart')
        self.assertEqual(code, 200)
        titles = [g['title'] for g in data['groups']]
        self.assertIn('央视', titles)
        self.assertIn('卫视', titles)
        ch = next(c for g in data['groups'] for c in g['channels'] if c['id'] == '1')
        self.assertEqual(ch['name'], 'CCTV-1 综合')
        self.assertTrue(ch['has_catchup'] and ch['has_fcc'])
        self.assertIn('fcc=10.7.10.1:8027', ch['live_url'])
        self.assertEqual(ch['group'], '央视')
        code, data = self.get_json('/api/channels?scheme=mine')
        self.assertEqual(code, 200)
        self.assertEqual([g['id'] for g in data['groups']], ['g1', ':other'])
        code, _data = self.get_json('/api/channels?scheme=bad')
        self.assertEqual(code, 400)

    def test_programs_api(self):
        code, data = self.get_json('/api/programs?id=1&date=2026-12-20')
        self.assertEqual(code, 200)
        self.assertEqual([p['title'] for p in data['programs']], ['新闻30分', '午夜剧场'])
        self.assertEqual(data['programs'][0]['start'], '12:00')
        code, data = self.get_json('/api/programs?id=1&date=2030-01-01')
        self.assertEqual(code, 200)
        self.assertEqual(data['programs'], [])
        code, _data = self.get_json('/api/programs?id=../x&date=2026-12-20')
        self.assertEqual(code, 400)

    def test_epg_day_endpoint(self):
        code, _headers, body = self.request('/epg/1/2026-12-20.json')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['date'], '2026-12-20')
        self.assertTrue(len(json.loads(body)['epg_data']) >= 2)
        code, _headers, body = self.request('/epg/1/2030-01-01.json')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {'date': '2030-01-01', 'epg_data': []})
        code, _headers, _body = self.request('/epg/..%2F/2026-12-20.json')
        self.assertIn(code, (400, 404))

    def test_subscriptions_api(self):
        code, data = self.get_json('/api/subscriptions')
        self.assertEqual(code, 200)
        self.assertEqual(data['base'], 'http://192.168.1.10:18123')
        ids = [s['id'] for s in data['by_scheme']]
        self.assertEqual(ids[:3], ['default', 'smart', 'mine'])
        smart = next(s for s in data['by_scheme'] if s['id'] == 'smart')
        smart_file = next(f for f in smart['files'] if f['name'] == 'Smart.m3u')
        self.assertTrue(smart_file['exists'])
        player_ids = [p['id'] for p in data['by_player']]
        self.assertIn('fongmi', player_ids)
        self.assertIn('tvbox', player_ids)

    def test_layout_preview_and_save_requires_token(self):
        draft = json.loads(json.dumps(self.layout))
        draft['groups'][0]['title'] = '央视（改）'
        code, data = self.get_json('/api/layout')
        self.assertEqual(code, 200)
        self.assertEqual(data['groups'][0]['title'], '央视')

        code, _data = self.post_json('/api/layout?preview=1', {'layout': draft})
        self.assertEqual(code, 403)

        headers = {'X-Admin-Token': KEY}
        code, data = self.post_json('/api/layout?preview=1', {'layout': draft}, headers)
        self.assertEqual(code, 200, data)
        self.assertEqual(data['groups'][0]['title'], '央视（改）')
        self.assertEqual(data['stats']['total'], 3)

        bad = json.loads(json.dumps(draft))
        bad['groups'][0]['id'] = 'bad id!'
        code, data = self.post_json('/api/layout', bad, headers)
        self.assertEqual(code, 400)
        self.assertIn('分组 id', data['error'])

        draft['groups'].append({'id': 'g2', 'title': '我的体育', 'rules': [
            {'type': 'match', 'field': 'name', 'op': 'contains', 'value': '体育'}]})
        draft['placements'] = {'30': []}
        draft['groups'][0]['order'] = ['5', '1']
        code, data = self.post_json('/api/layout', {'layout': draft}, headers)
        self.assertEqual(code, 200, data)
        self.assertTrue(data['ok'])
        self.assertTrue(os.path.isfile(os.path.join(_CONFIG, 'layout.json')))
        with open(os.path.join(_WEB, 'Mine.m3u'), encoding='utf-8') as f:
            mine = f.read()
        self.assertIn('group-title="央视（改）"', mine)
        self.assertNotIn('河北卫视', mine)
        self.assertIn('CCTV-5 体育', mine)
        # 恢复测试前的布局，避免影响其他用例
        code, _data = self.post_json('/api/layout', {'layout': self.layout}, headers)
        self.assertEqual(code, 200)

    def test_config_form_and_update(self):
        code, data = self.get_json('/api/config')
        self.assertEqual(code, 200)
        self.assertTrue(data['fields'])
        self.assertEqual(data['values']['LAN_SERVER'], '192.168.1.10')
        self.assertEqual(data['values']['USER_TOKEN'], '')
        self.assertFalse(data['secret_set']['USER_TOKEN'])
        self.assertEqual(data['config']['ADMIN_TOKEN'], '已设置')

        code, data = self.post_json('/api/config', {'config': {'LAN_SERVER': '192.168.1.99'}})
        self.assertEqual(code, 403)

        headers = {'X-Admin-Token': KEY}
        code, data = self.post_json('/api/config', {'config': {'LIVE_PORT': '99999'}}, headers)
        self.assertEqual(code, 400)
        code, data = self.post_json('/api/config', {'config': {'UNKNOWN_KEY': 'x'}}, headers)
        self.assertEqual(code, 400)
        code, data = self.post_json('/api/config', {'config': {'UPDATE_TIMES': '25:00'}}, headers)
        self.assertEqual(code, 400)

        updates = {
            'LAN_SERVER': '192.168.1.11',
            'BOFANG_SERVER': '192.168.1.21',
            'LIVE_PORT': '5141',
            'FCC_ENABLED': '0',
            'UPDATE_TIMES': '2:15, 14:30',
            'USER_TOKEN': 'secret-value',
            'ADMIN_TOKEN': '',
        }
        code, data = self.post_json('/api/config', {'config': updates}, headers)
        self.assertEqual(code, 200, data)
        self.assertTrue(data['ok'])
        self.assertEqual(data['values']['LAN_SERVER'], '192.168.1.11')
        self.assertEqual(data['values']['LIVE_PORT'], '5141')
        self.assertEqual(data['values']['FCC_ENABLED'], '0')
        self.assertEqual(data['values']['UPDATE_TIMES'], '02:15,14:30')
        self.assertEqual(data['values']['USER_TOKEN'], '')
        self.assertTrue(data['secret_set']['USER_TOKEN'])
        # 敏感值不回显
        self.assertNotIn('secret-value', json.dumps(data, ensure_ascii=False))
        with open(os.path.join(_CONFIG, '.env'), encoding='utf-8') as f:
            env_text = f.read()
        self.assertIn('LAN_SERVER=192.168.1.11', env_text)
        self.assertIn('UPDATE_TIMES=02:15,14:30', env_text)
        self.assertIn('USER_TOKEN=secret-value', env_text)
        # 立即热生效：订阅地址使用新的 LAN_SERVER，FCC 关闭，调度时间更新
        code, subs = self.get_json('/api/subscriptions')
        self.assertEqual(subs['base'], 'http://192.168.1.11:18123')
        code, chans = self.get_json('/api/channels?scheme=smart')
        ch = next(c for g in chans['groups'] for c in g['channels'] if c['id'] == '1')
        self.assertNotIn('fcc=', ch['live_url'])
        code, status = self.get_json('/api/status')
        self.assertEqual(status['schedule']['iptv'], '02:15 / 14:30')
        self.assertEqual(status['schedule']['logo'], '02:16 / 14:31')

        # 敏感项留空保持原值
        code, data = self.post_json('/api/config', {'config': {'USER_TOKEN': ''}}, headers)
        self.assertEqual(code, 200, data)
        self.assertTrue(data['secret_set']['USER_TOKEN'])
        # 恢复，避免影响其他用例
        restore = {
            'LAN_SERVER': '192.168.1.10', 'BOFANG_SERVER': '192.168.1.20',
            'LIVE_PORT': '5140', 'FCC_ENABLED': '1',
            'UPDATE_TIMES': '01:00,13:00',
        }
        code, data = self.post_json('/api/config', {'config': restore}, headers)
        self.assertEqual(code, 200, data)
        self.assertEqual(data['values']['FCC_ENABLED'], '1')
        self.assertEqual(data['values']['UPDATE_TIMES'], '01:00,13:00')

    def test_config_bootstrap_without_token(self):
        old_token = os.environ.get('ADMIN_TOKEN', '')
        os.environ['ADMIN_TOKEN'] = ''
        try:
            code, data = self.post_json('/api/config', {'config': {'NET_SERVER': ''}})
            self.assertEqual(code, 403)
            self.assertIn('首次保存', data['error'])
            code, data = self.post_json('/api/config', {'config': {'ADMIN_TOKEN': 'boot-key'}})
            self.assertEqual(code, 200, data)
            self.assertTrue(data['admin_token_set'])
            code, data = self.post_json('/api/config', {'config': {'LAN_SERVER': '192.168.1.12'}}, {'X-Admin-Token': 'boot-key'})
            self.assertEqual(code, 200, data)
            self.assertEqual(data['values']['LAN_SERVER'], '192.168.1.12')
        finally:
            os.environ['ADMIN_TOKEN'] = old_token
            if old_token:
                code, data = self.post_json(
                    '/api/config',
                    {'config': {'LAN_SERVER': '192.168.1.10', 'ADMIN_TOKEN': old_token}},
                    {'X-Admin-Token': old_token})
                self.assertEqual(code, 200, data)

    def test_auth_protected_endpoints(self):
        code, _data = self.get_json('/api/logs')
        self.assertEqual(code, 403)
        code, _data = self.get_json('/api/logs', headers={'X-Admin-Token': 'wrong'})
        self.assertEqual(code, 403)
        code, _data = self.get_json('/api/logs', headers={'X-Admin-Token': KEY})
        self.assertEqual(code, 200)
        bearer = ' '.join(('Bea' + 'rer', KEY))
        code, _data = self.get_json('/api/logs', headers={'Authorization': bearer})
        self.assertEqual(code, 200)

        code, _data = self.post_json('/api/refresh', {})
        self.assertEqual(code, 403)
        # 鉴权通过后不真正触发后台刷新任务
        with mock.patch.object(server, 'start_refresh', return_value=(False, '已有刷新任务正在运行')):
            code, data = self.post_json('/api/refresh', {}, {'X-Admin-Token': KEY})
        self.assertEqual(code, 409)
        self.assertIn('已有刷新任务', data.get('error', ''))
        with mock.patch.object(server, 'start_refresh', return_value=(True, '')):
            code, data = self.post_json('/api/refresh', {}, {'Authorization': bearer})
        self.assertEqual(code, 202)
        self.assertTrue(data.get('started'))


if __name__ == '__main__':
    unittest.main()
