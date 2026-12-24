import os
import sqlite3
import tempfile
from pathlib import Path

os.environ.update(
    MODE='demo',
    MIN_SECONDS='0',
    MIN_TURNS='2',
    DB_PATH=str(Path(tempfile.mkdtemp()) / 'test.sqlite3'),
    ADMIN_USERNAME='15872392182',
    ADMIN_PASSWORD='test-admin-password-12345',
    STUDY_ACCESS_CODE='demo',
    SECURE_COOKIE='0',
    HUMAN_TYPING_ENABLED='0',
)

from fastapi.testclient import TestClient
import app as app_module
from app import app


def start_participant(client, external_id, group_token=''):
    payload = {
        'access_code': 'demo',
        'external_id': external_id,
        'consent': True,
    }
    if group_token:
        payload['group_token'] = group_token
    return client.post('/api/start', json=payload)


def test_flow_admin_login_filter_and_exports():
    client = TestClient(app)
    assert client.get('/health').status_code == 200
    assert client.get('/').status_code == 200
    page = client.get('/').text
    assert '营销方案讨论' in page
    assert '演示模式' not in page
    assert client.get('/static/app.js').status_code == 200
    assert 'javascript' in client.get('/static/app.js').headers['content-type']
    assert client.get('/static/style.css').status_code == 200
    assert 'text/css' in client.get('/static/style.css').headers['content-type']
    for name in ('app.py', 'system_prompt_ai.txt', 'system_prompt_human.txt', '.env', 'consent.txt', 'data/study.sqlite3', 'README.md'):
        assert client.get('/static/' + name).status_code == 404
        assert client.get('/' + name).status_code == 404

    assert client.get('/api/state').status_code == 401
    assert client.post('/api/start', json={'access_code': 'wrong', 'consent': True}).status_code == 403

    started = start_participant(client, 'pilot1', group_token='a')
    assert started.status_code == 200
    state = started.json()
    assert state['turns'] == 0
    assert state['partner']['name'] == 'AI Assistant'
    assert state['partner']['avatar'] == 'bot'
    assert client.get('/api/state').json()['partner'] == state['partner']
    assert client.post('/api/finish', json={'output': 'test'}).status_code == 409

    for i in range(2):
        response = client.post('/api/chat', json={'message': '讨论卖点', 'request_id': 'request-' + str(i)})
        assert response.status_code == 200, response.text
    assert client.post('/api/chat', json={'message': '重复请求', 'request_id': 'request-1'}).json()['turns'] == 2

    completed = client.post('/api/finish', json={'output': '轻便防漏；轻装出行；办公室试用和社媒推广'}).json()
    assert completed['code'].startswith('EXP-') and completed['status'] == 'completed'
    assert client.post('/api/finish', json={'output': 'again'}).json()['code'] == completed['code']

    # Unauthenticated admin access is rejected/redirected
    assert client.get('/admin/export.json').status_code == 401
    assert client.get('/admin', follow_redirects=False).status_code == 302

    # Form-based admin login
    admin_client = TestClient(app)
    bad_login = admin_client.post('/admin/login', data={'username': '15872392182', 'password': 'wrong-password'})
    assert bad_login.status_code == 200
    assert '不正确' in bad_login.text

    good_login = admin_client.post(
        '/admin/login',
        data={'username': '15872392182', 'password': 'test-admin-password-12345'},
        follow_redirects=False,
    )
    assert good_login.status_code == 302
    assert 'admin_session' in good_login.cookies

    dashboard = admin_client.get('/admin')
    assert dashboard.status_code == 200
    assert 'AI 同事组' in dashboard.text
    assert state['pid'] in dashboard.text

    # Filtered dashboard & export
    filtered = admin_client.get('/admin/export.json?condition=ai&status=completed&q=' + completed['code']).json()
    assert len(filtered['sessions']) == 1
    assert filtered['sessions'][0]['code'] == completed['code']
    assert len(filtered['messages']) >= 5  # 1 opening + 2 user + 2 assistant
    assert filtered['turns'][0]['user_text'] == '讨论卖点'

    empty_filtered = admin_client.get('/admin/export.json?condition=human').json()
    assert len(empty_filtered['sessions']) == 0

    assert admin_client.get('/admin/sessions.csv').status_code == 200
    assert admin_client.get('/admin/messages.csv').status_code == 200
    assert admin_client.get('/admin/turns.csv').status_code == 200
    assert admin_client.get('/admin/export.xlsx').status_code == 200

    detail = admin_client.get('/admin/session/' + state['pid'])
    assert detail.status_code == 200
    assert '讨论卖点' in detail.text

    # Logout invalidates session cookie
    admin_client.post('/admin/logout', follow_redirects=False)
    assert admin_client.get('/admin/export.json').status_code == 401

    # Withdraw flow
    other = TestClient(app)
    assert start_participant(other, 'pilot1').status_code == 409
    other_state = start_participant(other, 'pilot2').json()
    other.post('/api/chat', json={'message': 'test', 'request_id': 'request-w'}).raise_for_status()
    assert other.post('/api/withdraw', json={}).status_code == 200
    auth = ('15872392182', 'test-admin-password-12345')
    data = client.get('/admin/export.json', auth=auth).json()
    assert not any(turn['pid'] == other_state['pid'] for turn in data['turns'])


def test_typing_delay_scales_with_reply_length(monkeypatch):
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_ENABLED', True)
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_BASE_SEC', 1.0)
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_CHARS_PER_SEC', 10.0)
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_MIN_SEC', 1.2)
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_MAX_SEC', 12.0)
    monkeypatch.setattr(app_module, 'HUMAN_TYPING_JITTER', 0.0)
    monkeypatch.setattr(app_module, 'AI_TYPING_ENABLED', False)

    short_reply = '好的，我觉得轻便挺重要。'  # 12 chars -> target 2.2s
    long_reply = '我觉得可以把通勤场景作为主轴，重点讲500毫升容量配280克重量放进通勤包几乎没负担，再配合防漏设计解决上班族怕弄湿电脑和文件的顾虑。'  # 66 chars -> target 7.6s

    short_delay = app_module.compute_typing_delay('human', short_reply, api_elapsed_sec=0.5)
    long_delay = app_module.compute_typing_delay('human', long_reply, api_elapsed_sec=0.5)
    ai_delay = app_module.compute_typing_delay('ai', long_reply, api_elapsed_sec=0.5)

    assert long_delay > short_delay
    assert 1.5 <= short_delay <= 2.0
    assert 6.5 <= long_delay <= 7.5
    assert ai_delay == 0.0

    # If API itself was already slow, no extra delay is added
    assert app_module.compute_typing_delay('human', short_reply, api_elapsed_sec=5.0) == 0.0


def test_pilot_calls_deepseek_async_and_uses_full_history(monkeypatch):
    class FakeResponse:
        def __init__(self, text, status_code=200):
            self.text = text
            self.status_code = status_code

        def raise_for_status(self):
            return None

        def json(self):
            return {
                'model': 'deepseek-flash',
                'choices': [{'message': {'content': self.text}}],
                'usage': {'prompt_tokens': 20, 'completion_tokens': 18, 'total_tokens': 38},
            }

    calls = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse('我理解你想突出轻便和防漏。我们可以进一步把它们转化为通勤场景的实际利益点。')

    monkeypatch.setattr(app_module, 'MODE', 'pilot')
    monkeypatch.setattr(app_module, 'PILOT_CONDITION', 'ai')
    monkeypatch.setattr(app_module, 'KEY', 'test-api-key')
    monkeypatch.setattr(app_module, 'MODEL', 'deepseek-flash')
    monkeypatch.setattr(app_module.httpx, 'AsyncClient', FakeAsyncClient)

    client = TestClient(app)
    started = start_participant(client, 'pilot-api-test')
    assert started.status_code == 200, started.text
    assert started.json()['partner']['name'] == 'AI Assistant'

    first = client.post('/api/chat', json={
        'message': '我认为轻便和防漏最重要。',
        'request_id': 'pilot-request-001',
    })
    assert first.status_code == 200, first.text
    assert '通勤场景' in first.json()['history'][-1]['text']
    assert len(calls) == 1
    assert calls[0][0] == 'https://api.deepseek.com/chat/completions'
    assert calls[0][1]['json']['model'] == 'deepseek-flash'
    assert 'thinking' not in calls[0][1]['json']
    assert calls[0][1]['json']['messages'][-1] == {'role': 'user', 'content': '我认为轻便和防漏最重要。'}

    second = client.post('/api/chat', json={
        'message': '那广告语可以怎么写？',
        'request_id': 'pilot-request-002',
    })
    assert second.status_code == 200, second.text
    messages = calls[1][1]['json']['messages']
    assert {'role': 'user', 'content': '我认为轻便和防漏最重要。'} in messages
    assert {'role': 'assistant', 'content': '我理解你想突出轻便和防漏。我们可以进一步把它们转化为通勤场景的实际利益点。'} in messages
    assert messages[-1] == {'role': 'user', 'content': '那广告语可以怎么写？'}


def test_human_condition_identity_and_balanced_live_allocation(monkeypatch):
    monkeypatch.setattr(app_module, 'MODE', 'live')
    monkeypatch.setattr(app_module, 'allocate_live_condition', lambda con: 'human')
    client = TestClient(app)
    started = start_participant(client, 'human-condition-test')
    assert started.status_code == 200, started.text
    state = started.json()
    assert state['condition'] == 'human'
    assert state['partner']['name'] == 'Alex'
    assert state['partner']['role'] == '营销团队同事'
    assert state['partner']['avatar'] == 'person'
    with app_module.db() as con:
        row = con.execute('SELECT prompt FROM sessions WHERE pid=?', (state['pid'],)).fetchone()
    assert '你是 Alex' in row['prompt']


def test_permuted_block_has_two_each():
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.execute('CREATE TABLE allocation_blocks(block_no INTEGER PRIMARY KEY, assignments TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)')
    assigned = [app_module.allocate_live_condition(con) for _ in range(4)]
    assert assigned.count('ai') == 2
    assert assigned.count('human') == 2


def test_pilot_can_preview_human_identity(monkeypatch):
    monkeypatch.setattr(app_module, 'MODE', 'pilot')
    monkeypatch.setattr(app_module, 'PILOT_CONDITION', 'human')
    client = TestClient(app)
    started = start_participant(client, 'pilot-human-preview')
    assert started.status_code == 200, started.text
    partner = started.json()['partner']
    assert partner['name'] == 'Alex'
    assert partner['role'] == '营销团队同事'
    assert partner['avatar'] == 'person'


def test_admin_brute_force_lockout(monkeypatch):
    monkeypatch.setattr(app_module, 'ADMIN_MAX_LOGIN_ATTEMPTS', 3)
    monkeypatch.setattr(app_module, 'ADMIN_LOCKOUT_SECONDS', 60)
    client = TestClient(app)
    for _ in range(3):
        resp = client.post(
            '/admin/login',
            data={'username': '15872392182', 'password': 'bad-password'},
            headers={'X-Forwarded-For': '203.0.113.99'},
        )
        assert resp.status_code == 200
    locked = client.post(
        '/admin/login',
        data={'username': '15872392182', 'password': 'test-admin-password-12345'},
        headers={'X-Forwarded-For': '203.0.113.99'},
    )
    assert '锁定' in locked.text or '失败次数过多' in locked.text


def test_admin_runtime_settings_backup_and_api_test(monkeypatch):
    admin_client = TestClient(app)
    login = admin_client.post(
        '/admin/login',
        data={'username': '15872392182', 'password': 'test-admin-password-12345'},
        follow_redirects=False,
    )
    assert login.status_code == 302

    # Save runtime overrides
    saved = admin_client.post(
        '/admin/settings',
        data={
            'human_partner_name': '林宇',
            'human_partner_role': '品牌营销同事',
            'human_partner_intro': '品牌营销同事林宇',
            'human_partner_opening': '你好，我是林宇，一起聊聊保温杯方案吧。',
            'ai_partner_name': 'AI Assistant',
            'ai_partner_role': 'AI 营销协作伙伴',
            'ai_partner_intro': '你的 AI 营销协作伙伴',
            'ai_partner_opening': '你好！我是你的 AI 营销协作伙伴。',
            'human_typing_enabled': '1',
            'human_typing_base_sec': '1.2',
            'human_typing_chars_per_sec': '8.0',
            'human_typing_min_sec': '1.5',
            'human_typing_max_sec': '10.0',
        },
        follow_redirects=False,
    )
    assert saved.status_code == 302
    assert 'settings_saved' in saved.headers['location']

    # Verify new human session picks up updated name and prompt
    monkeypatch.setattr(app_module, 'MODE', 'pilot')
    monkeypatch.setattr(app_module, 'PILOT_CONDITION', 'human')
    p_client = TestClient(app)
    started = start_participant(p_client, 'runtime-override-check')
    assert started.status_code == 200
    assert started.json()['partner']['name'] == '林宇'

    # Database snapshot backup returns valid SQLite header
    backup = admin_client.get('/admin/backup.sqlite3')
    assert backup.status_code == 200
    assert backup.content.startswith(b'SQLite format 3\x00')

    # API connectivity test reports missing key cleanly without leaking secrets
    monkeypatch.setattr(app_module, 'KEY', '')
    test_res = admin_client.post('/admin/test-api', follow_redirects=False)
    assert test_res.status_code == 302
    assert 'FAILED' in test_res.headers['location']


def test_dual_group_links_and_default_random():
    c_ai = TestClient(app)
    r_ai = start_participant(c_ai, 'grp-ai-1', group_token='a')
    assert r_ai.status_code == 200
    assert r_ai.json()['condition'] == 'ai'

    c_human = TestClient(app)
    r_human = start_participant(c_human, 'grp-human-1', group_token='b')
    assert r_human.status_code == 200
    assert r_human.json()['condition'] == 'human'

    c_bad = TestClient(app)
    r_bad = start_participant(c_bad, 'grp-bad-1', group_token='invalid')
    assert r_bad.status_code == 400

    # Fresh block: four default (no group_token) participants must split 2 AI + 2 human
    with app_module.db() as con:
        con.execute('DELETE FROM allocation_blocks')
    assigned = []
    for idx in range(4):
        c_rand = TestClient(app)
        res = start_participant(c_rand, f'grp-rand-{idx}')
        assert res.status_code == 200
        assigned.append(res.json()['condition'])
    assert assigned.count('ai') == 2
    assert assigned.count('human') == 2


