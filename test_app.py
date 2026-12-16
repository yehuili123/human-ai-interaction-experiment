import os, tempfile
from pathlib import Path
os.environ.update(MODE='demo',MIN_SECONDS='0',MIN_TURNS='2',DB_PATH=str(Path(tempfile.mkdtemp())/'test.sqlite3'),ADMIN_PASSWORD='test-admin',STUDY_ACCESS_CODE='demo',SECURE_COOKIE='0')
from fastapi.testclient import TestClient
import app as app_module
from app import app

def test_flow():
    c=TestClient(app)
    assert c.get('/').status_code==200
    assert '营销方案讨论' in c.get('/').text
    assert c.get('/static/app.js').status_code==200
    assert 'javascript' in c.get('/static/app.js').headers['content-type']
    assert c.get('/static/style.css').status_code==200
    assert 'text/css' in c.get('/static/style.css').headers['content-type']
    for name in ('app.py','system_prompt.txt','.env','consent.txt','data/study.sqlite3','README.md'):
        assert c.get('/static/'+name).status_code==404
        assert c.get('/'+name).status_code==404
    assert c.get('/api/state').status_code==401
    assert c.post('/api/start',json={'access_code':'wrong','consent':True}).status_code==403
    x=c.post('/api/start',json={'access_code':'demo','external_id':'pilot1','consent':True}).json()
    assert x['mode']=='demo' and x['turns']==0
    assert c.get('/api/state').json()['label']==x['label']
    assert c.post('/api/finish',json={'output':'test'}).status_code==409
    for i in range(2):
        response=c.post('/api/chat',json={'message':'讨论卖点','request_id':'request-'+str(i)})
        assert response.status_code==200,response.text
    assert c.post('/api/chat',json={'message':'重复请求','request_id':'request-1'}).json()['turns']==2
    y=c.post('/api/finish',json={'output':'轻便防漏；轻装出行；办公室试用和社媒推广'}).json()
    assert y['code'].startswith('EXP-') and y['status']=='completed'
    assert c.post('/api/finish',json={'output':'again'}).json()['code']==y['code']
    assert c.get('/admin/export.json').status_code==401
    a=c.get('/admin/export.json',auth=('researcher','test-admin')).json()
    assert a['sessions'][0]['code']==y['code'] and len(a['turns'])==2
    assert c.get('/admin/sessions.csv',auth=('researcher','test-admin')).status_code==200
    d=TestClient(app)
    assert d.post('/api/start',json={'access_code':'demo','external_id':'pilot1','consent':True}).status_code==409
    p=d.post('/api/start',json={'access_code':'demo','external_id':'pilot2','consent':True}).json()
    d.post('/api/chat',json={'message':'test','request_id':'request-w'})
    assert d.post('/api/withdraw',json={}).status_code==200
    data=c.get('/admin/export.json',auth=('researcher','test-admin')).json()
    assert not any(t['pid']==p['pid'] for t in data['turns'])


def test_deepseek_api_check_is_protected_and_uses_server_key(monkeypatch):
    app_module.KEY = 'test-server-key'
    app_module.MODEL = 'deepseek-flash'

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {
                'model': 'deepseek-flash',
                'choices': [{'message': {'content': 'DeepSeek API 连接测试成功。'}}],
                'usage': {'prompt_tokens': 12, 'completion_tokens': 6},
            }

    def fake_post(url, **kwargs):
        assert url == 'https://api.deepseek.com/chat/completions'
        assert kwargs['headers']['Authorization'] == 'Bearer test-server-key'
        assert kwargs['json']['model'] == 'deepseek-flash'
        assert kwargs['json']['thinking'] == {'type': 'disabled'}
        return FakeResponse()

    monkeypatch.setattr(app_module.httpx, 'post', fake_post)
    c = TestClient(app)
    assert c.get('/admin/api-check').status_code == 401
    response = c.get('/admin/api-check', auth=('researcher', 'test-admin'))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['ok'] is True
    assert data['returned_model'] == 'deepseek-flash'
    assert 'test-server-key' not in response.text
