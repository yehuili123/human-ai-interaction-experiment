import os
import tempfile
from pathlib import Path

os.environ.update(
    MODE='demo',
    MIN_SECONDS='0',
    MIN_TURNS='2',
    DB_PATH=str(Path(tempfile.mkdtemp()) / 'test.sqlite3'),
    ADMIN_USERNAME='researcher',
    ADMIN_PASSWORD='test-admin-password-12345',
    STUDY_ACCESS_CODE='demo',
    SECURE_COOKIE='0',
)

from fastapi.testclient import TestClient
import app as app_module
from app import app


def start_participant(client, external_id):
    return client.post('/api/start', json={
        'access_code': 'demo',
        'external_id': external_id,
        'consent': True,
    })


def test_flow_and_exports():
    client = TestClient(app)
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

    started = start_participant(client, 'pilot1')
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

    assert client.get('/admin/export.json').status_code == 401
    auth = ('researcher', 'test-admin-password-12345')
    export = client.get('/admin/export.json', auth=auth).json()
    assert export['sessions'][0]['code'] == completed['code']
    assert len(export['turns']) == 2
    assert export['turns'][0]['user_text'] == '讨论卖点'
    assert client.get('/admin/sessions.csv', auth=auth).status_code == 200
    assert client.get('/admin/turns.csv', auth=auth).status_code == 200
    assert client.get('/admin/export.xlsx', auth=auth).status_code == 200
    dashboard = client.get('/admin', auth=auth)
    assert dashboard.status_code == 200
    assert 'AI 条件' in dashboard.text
    detail = client.get('/admin/session/' + state['pid'], auth=auth)
    assert detail.status_code == 200
    assert '讨论卖点' in detail.text

    other = TestClient(app)
    assert start_participant(other, 'pilot1').status_code == 409
    other_state = start_participant(other, 'pilot2').json()
    other.post('/api/chat', json={'message': 'test', 'request_id': 'request-w'}).raise_for_status()
    assert other.post('/api/withdraw', json={}).status_code == 200
    data = client.get('/admin/export.json', auth=auth).json()
    assert not any(turn['pid'] == other_state['pid'] for turn in data['turns'])


def test_pilot_calls_deepseek_and_uses_full_history(monkeypatch):
    class FakeResponse:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return {
                'model': 'deepseek-flash',
                'choices': [{'message': {'content': self.text}}],
                'usage': {'prompt_tokens': 20, 'completion_tokens': 18, 'total_tokens': 38},
            }

    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse('我理解你想突出轻便和防漏。我们可以进一步把它们转化为通勤场景的实际利益点。')

    monkeypatch.setattr(app_module, 'MODE', 'pilot')
    monkeypatch.setattr(app_module, 'KEY', 'test-api-key')
    monkeypatch.setattr(app_module, 'MODEL', 'deepseek-flash')
    monkeypatch.setattr(app_module.httpx, 'post', fake_post)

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
    assert calls[0][1]['json']['thinking'] == {'type': 'disabled'}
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
    assert '扮演参与者的团队同事 Alex' in row['prompt']


def test_permuted_block_has_two_each(monkeypatch):
    # Directly test the allocator on a fresh in-memory database.
    import sqlite3
    con = sqlite3.connect(':memory:')
    con.row_factory = __import__('sqlite3').Row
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
