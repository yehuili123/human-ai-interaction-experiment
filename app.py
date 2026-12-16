import csv
import html
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import time
import hmac
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')

MODE = os.getenv('MODE', 'demo').lower()
PILOT_CONDITION = os.getenv('PILOT_CONDITION', 'ai').lower()
KEY = os.getenv('DEEPSEEK_API_KEY', '')
MODEL = os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')
API_BASE = os.getenv('DEEPSEEK_BASE_URL', 'https://api.deepseek.com').rstrip('/')
ADMIN_USERNAME = os.getenv('ADMIN_USERNAME', 'researcher')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'demo-admin-change-me')
ACCESS = os.getenv('STUDY_ACCESS_CODE', 'demo')
SECURE = os.getenv('SECURE_COOKIE', '0') == '1'
MIN_SECONDS = int(os.getenv('MIN_SECONDS', '240'))
MIN_TURNS = int(os.getenv('MIN_TURNS', '4'))
MAX_TURNS = int(os.getenv('MAX_TURNS', '12'))
MAX_SESSIONS = int(os.getenv('MAX_SESSIONS', '400'))
MAX_CHARS = 500
TEMPERATURE = float(os.getenv('DEEPSEEK_TEMPERATURE', '0.7'))
MAX_TOKENS = int(os.getenv('DEEPSEEK_MAX_TOKENS', '320'))
PROMPT_VERSION = os.getenv('PROMPT_VERSION', 'v1.3')
CONSENT_VERSION = os.getenv('CONSENT_VERSION', 'ethics-approved-consent-v1')
DEBRIEF_VERSION = os.getenv('DEBRIEF_VERSION', 'ethics-approved-debrief-v1')
ETHICS_REFERENCE = os.getenv('ETHICS_PROTOCOL_REFERENCE', '')
SURVEY_URL = os.getenv('POST_EXPERIMENT_SURVEY_URL', '').strip()

DEFAULT_DB_NAME = {'demo': 'demo.sqlite3', 'pilot': 'pilot.sqlite3', 'live': 'study.sqlite3'}[MODE]
DB = Path(os.getenv('DB_PATH', str(ROOT / 'data' / DEFAULT_DB_NAME)))
DB.parent.mkdir(parents=True, exist_ok=True)

PROMPT_AI = (ROOT / 'system_prompt_ai.txt').read_text(encoding='utf-8').strip()
PROMPT_HUMAN = (ROOT / 'system_prompt_human.txt').read_text(encoding='utf-8').strip()
CONSENT = (ROOT / 'consent.txt').read_text(encoding='utf-8').strip()

AI_PARTNER = {
    'name': 'AI Assistant',
    'role': 'AI 营销协作伙伴',
    'avatar': 'bot',
    'intro': '你的 AI 营销协作伙伴，与你一起分析消费者需求、讨论产品定位，并制定营销推广方案。',
    'opening': '你好！我是你的 AI 营销协作伙伴。我们可以一起讨论这款保温杯的核心卖点、广告语和推广策略。你有什么初步想法？',
}
HUMAN_PARTNER = {
    'name': 'Alex',
    'role': '营销团队同事',
    'avatar': 'person',
    'intro': '你的营销团队同事 Alex，与你共同讨论产品定位、广告语和推广策略。',
    'opening': '你好，我是 Alex，和你一起参与这次营销讨论的同事。我们先从产品定位和目标消费者需求入手吧。你有什么初步想法？',
}
DEMO_REPLIES = [
    '针对年轻职场人士，我觉得通勤场景值得重点考虑。你刚才提到的方向里，哪一点最能解决他们的实际需求？',
    '这个思路可以继续展开。我们可以把产品特点转化成消费者能直接感受到的利益点，例如携带方便或使用安心。你更想突出哪一项？',
    '我理解你的考虑。除了产品卖点，我们也需要让广告语足够简洁、容易记住。你觉得怎样表达更有吸引力？',
    '推广上可以把线上内容和真实使用场景结合起来。我们还需要考虑目标消费者在哪里最容易接触到产品。你有什么建议？',
]

logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO').upper())
logger = logging.getLogger('research-chat')

if MODE not in ('demo', 'pilot', 'live') or PILOT_CONDITION not in ('ai', 'human') or not 0 <= MIN_SECONDS <= 3600 or not 1 <= MIN_TURNS <= MAX_TURNS <= 30 or MAX_SESSIONS < 1:
    raise RuntimeError('Invalid experiment settings')
if not 0 <= TEMPERATURE <= 2 or not 64 <= MAX_TOKENS <= 2000:
    raise RuntimeError('Invalid model generation settings')
if SURVEY_URL and urlparse(SURVEY_URL).scheme != 'https':
    raise RuntimeError('POST_EXPERIMENT_SURVEY_URL must use HTTPS')

if MODE == 'pilot' and (not KEY or len(ADMIN_PASSWORD) < 16 or ADMIN_PASSWORD == 'demo-admin-change-me' or len(ACCESS) < 12 or not SECURE):
    raise RuntimeError('Pilot mode requires a DeepSeek API key, HTTPS secure cookies, and strong admin/access passwords.')

# Live recruitment remains gated until the exact approved participant-facing
# consent and debriefing workflow is configured in the external questionnaire.
if MODE == 'live':
    if ('预测试模板' in CONSENT or '请替换' in CONSENT or not KEY or len(ADMIN_PASSWORD) < 16
            or ADMIN_PASSWORD == 'demo-admin-change-me' or len(ACCESS) < 12 or not SECURE
            or os.getenv('ETHICS_APPROVED') != 'YES' or not ETHICS_REFERENCE
            or not SURVEY_URL or os.getenv('DEBRIEFING_CONFIGURED') != 'YES'):
        raise RuntimeError('Live mode requires the approved consent text, DeepSeek key, strong passwords, HTTPS cookies, ethics reference, survey URL, configured post-survey debriefing, and ETHICS_APPROVED=YES.')


@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=20)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def add_column_if_missing(con, table, column, definition):
    names = {r['name'] for r in con.execute(f'PRAGMA table_info({table})').fetchall()}
    if column not in names:
        con.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')


with db() as c:
    c.executescript('''
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS sessions (
      sid TEXT PRIMARY KEY, pid TEXT UNIQUE NOT NULL, external_id TEXT UNIQUE,
      condition TEXT NOT NULL, started REAL NOT NULL, ended REAL,
      status TEXT NOT NULL DEFAULT 'active', code TEXT UNIQUE,
      pending REAL, mode TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL,
      consent TEXT NOT NULL, min_seconds INTEGER NOT NULL, min_turns INTEGER NOT NULL,
      max_turns INTEGER NOT NULL, output TEXT, temperature REAL NOT NULL, max_tokens INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS turns (
      pid TEXT NOT NULL, n INTEGER NOT NULL, request_id TEXT NOT NULL,
      user_text TEXT NOT NULL, assistant_text TEXT, sent REAL NOT NULL, received REAL,
      status TEXT NOT NULL, error TEXT, api_model TEXT, usage TEXT,
      PRIMARY KEY(pid,n), UNIQUE(pid,request_id)
    );
    CREATE TABLE IF NOT EXISTS allocation_blocks (
      block_no INTEGER PRIMARY KEY, assignments TEXT NOT NULL,
      used INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL
    );
    ''')
    # Safe additive migration for the existing V1.2 Railway database.
    add_column_if_missing(c, 'sessions', 'partner_name', "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, 'sessions', 'partner_role', "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, 'sessions', 'partner_avatar', "TEXT NOT NULL DEFAULT 'person'")
    add_column_if_missing(c, 'sessions', 'partner_intro', "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, 'sessions', 'opening_message', "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, 'sessions', 'prompt_version', "TEXT NOT NULL DEFAULT 'v1.2'")
    add_column_if_missing(c, 'sessions', 'consent_version', "TEXT NOT NULL DEFAULT 'v1'")
    add_column_if_missing(c, 'sessions', 'debrief_version', "TEXT NOT NULL DEFAULT 'v1'")
    add_column_if_missing(c, 'sessions', 'ethics_reference', "TEXT NOT NULL DEFAULT ''")

app = FastAPI(title='Research Chat', docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic()


@app.middleware('http')
async def security_headers(req, call_next):
    if req.method == 'POST' and req.headers.get('sec-fetch-site') == 'cross-site':
        return JSONResponse({'detail': '跨站请求已拒绝'}, 403)
    res = await call_next(req)
    res.headers['Cache-Control'] = 'no-store'
    res.headers['X-Content-Type-Options'] = 'nosniff'
    res.headers['Referrer-Policy'] = 'no-referrer'
    res.headers['X-Frame-Options'] = 'DENY'
    res.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return res


class Start(BaseModel):
    access_code: str = Field(max_length=100)
    external_id: str = Field(default='', max_length=80)
    consent: bool


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_CHARS)
    request_id: str = Field(min_length=8, max_length=80)


class Finish(BaseModel):
    output: str = Field(min_length=1, max_length=2000)


def current(c, request):
    sid = request.cookies.get('study_session', '')
    row = c.execute('SELECT * FROM sessions WHERE sid=?', (sid,)).fetchone()
    if row is None or row['mode'] != MODE:
        raise HTTPException(401, '当前会话已失效，请重新进入实验')
    return row


def partner_for(condition):
    return AI_PARTNER if condition == 'ai' else HUMAN_PARTNER


def state(c, session):
    rows = c.execute("SELECT * FROM turns WHERE pid=? AND status='ok' ORDER BY n", (session['pid'],)).fetchall()
    elapsed = max(0, int((session['ended'] or time.time()) - session['started']))
    history = [{'role': 'assistant', 'text': session['opening_message'] or '你好！我们一起讨论一下这款保温杯的营销方案吧。'}]
    for turn in rows:
        history.extend([
            {'role': 'user', 'text': turn['user_text']},
            {'role': 'assistant', 'text': turn['assistant_text']},
        ])
    partner = {
        'name': session['partner_name'] or ('AI Assistant' if session['condition'] == 'ai' else 'Alex'),
        'role': session['partner_role'] or ('AI 营销协作伙伴' if session['condition'] == 'ai' else '营销团队同事'),
        'avatar': session['partner_avatar'] or ('bot' if session['condition'] == 'ai' else 'person'),
        'intro': session['partner_intro'] or '',
    }
    return {
        'status': session['status'],
        'partner': partner,
        'condition': session['condition'],
        'history': history if session['status'] != 'withdrawn' else [],
        'turns': len(rows),
        'elapsed': elapsed,
        'min_seconds': session['min_seconds'],
        'min_turns': session['min_turns'],
        'max_turns': session['max_turns'],
        'can_finish': session['status'] == 'active' and elapsed >= session['min_seconds'] and len(rows) >= session['min_turns'] and not session['pending'],
        'code': session['code'] if session['status'] == 'completed' else None,
        'pid': session['pid'],
        'survey_url': SURVEY_URL,
    }


def allocate_live_condition(c):
    """Permuted blocks of four, with two AI and two human identity framings."""
    block = c.execute('SELECT * FROM allocation_blocks WHERE used < 4 ORDER BY block_no DESC LIMIT 1').fetchone()
    if block is None:
        last = c.execute('SELECT COALESCE(MAX(block_no),0) FROM allocation_blocks').fetchone()[0]
        assignments = ['ai', 'ai', 'human', 'human']
        secrets.SystemRandom().shuffle(assignments)
        c.execute('INSERT INTO allocation_blocks(block_no,assignments,used,created) VALUES(?,?,0,?)',
                  (last + 1, json.dumps(assignments), time.time()))
        block = c.execute('SELECT * FROM allocation_blocks WHERE block_no=?', (last + 1,)).fetchone()
    assignments = json.loads(block['assignments'])
    condition = assignments[block['used']]
    c.execute('UPDATE allocation_blocks SET used=used+1 WHERE block_no=?', (block['block_no'],))
    return condition


@app.get('/')
def index():
    return FileResponse(ROOT / 'index.html', media_type='text/html')


@app.get('/static/app.js')
def javascript():
    return FileResponse(ROOT / 'app.js', media_type='application/javascript')


@app.get('/static/style.css')
def stylesheet():
    return FileResponse(ROOT / 'style.css', media_type='text/css')


@app.get('/api/config')
def config():
    return {
        'min_seconds': MIN_SECONDS,
        'min_turns': MIN_TURNS,
        'max_turns': MAX_TURNS,
        'consent': CONSENT,
        'survey_url': SURVEY_URL,
    }


@app.get('/api/state')
def get_state(request: Request):
    with db() as c:
        return state(c, current(c, request))


@app.post('/api/start')
def start(body: Start, request: Request):
    if not hmac.compare_digest(body.access_code.encode(), ACCESS.encode()):
        raise HTTPException(403, '进入码不正确')
    if not body.consent:
        raise HTTPException(400, '请先阅读并确认同意')
    external = body.external_id.strip() or None
    if external and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', external):
        raise HTTPException(400, '匿名编号格式无效')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = c.execute('SELECT * FROM sessions WHERE sid=?', (request.cookies.get('study_session', ''),)).fetchone()
        if existing is not None and existing['mode'] == MODE:
            return state(c, existing)
        if external and c.execute('SELECT 1 FROM sessions WHERE external_id=?', (external,)).fetchone():
            raise HTTPException(409, '该编号已有实验记录，请使用原浏览器或联系研究者')
        if c.execute('SELECT COUNT(*) FROM sessions WHERE mode=? AND status != \'withdrawn\'', (MODE,)).fetchone()[0] >= MAX_SESSIONS:
            raise HTTPException(409, '实验名额已满，请联系研究者')

        if MODE == 'live':
            condition = allocate_live_condition(c)
        elif MODE == 'pilot':
            # Researcher-only pilot can preview either assigned identity, one at a time.
            condition = PILOT_CONDITION
        else:
            condition = 'ai'
        partner = partner_for(condition)
        prompt = PROMPT_AI if condition == 'ai' else PROMPT_HUMAN
        sid = secrets.token_urlsafe(32)
        pid = 'P-' + secrets.token_hex(8).upper()
        now = time.time()
        c.execute('''INSERT INTO sessions (
            sid,pid,external_id,condition,started,mode,model,prompt,consent,
            min_seconds,min_turns,max_turns,temperature,max_tokens,
            partner_name,partner_role,partner_avatar,partner_intro,opening_message,
            prompt_version,consent_version,debrief_version,ethics_reference
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
            sid, pid, external, condition, now, MODE, MODEL, prompt, CONSENT,
            MIN_SECONDS, MIN_TURNS, MAX_TURNS, TEMPERATURE, MAX_TOKENS,
            partner['name'], partner['role'], partner['avatar'], partner['intro'], partner['opening'],
            PROMPT_VERSION, CONSENT_VERSION, DEBRIEF_VERSION, ETHICS_REFERENCE,
        ))
        result = state(c, c.execute('SELECT * FROM sessions WHERE sid=?', (sid,)).fetchone())
    response = JSONResponse(result)
    response.set_cookie('study_session', sid, httponly=True, secure=SECURE, samesite='strict', max_age=86400 * 7)
    return response


@app.post('/api/chat')
def chat(body: Chat, request: Request):
    message = body.message.strip()
    if not message:
        raise HTTPException(400, '请输入消息')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        session = current(c, request)
        if session['status'] != 'active' or session['mode'] != MODE:
            raise HTTPException(409, '实验已结束或环境发生变更')
        pid = session['pid']
        now = time.time()
        existing = c.execute('SELECT * FROM turns WHERE pid=? AND request_id=?', (pid, body.request_id)).fetchone()
        if existing and existing['status'] == 'ok':
            return state(c, session)
        if session['pending'] and now - session['pending'] < 90:
            raise HTTPException(409, '上一条消息正在处理，请稍候')
        if session['pending']:
            c.execute("UPDATE turns SET status='failed',error='expired' WHERE pid=? AND status='pending'", (pid,))
            c.execute('UPDATE sessions SET pending=NULL WHERE pid=?', (pid,))
        rows = c.execute("SELECT * FROM turns WHERE pid=? AND status='ok' ORDER BY n", (pid,)).fetchall()
        if len(rows) >= session['max_turns']:
            raise HTTPException(409, '已达到互动轮数上限')
        if c.execute('SELECT COUNT(*) FROM turns WHERE pid=?', (pid,)).fetchone()[0] >= session['max_turns'] * 3:
            raise HTTPException(409, '请求次数达到上限，请联系研究者')
        if existing:
            raise HTTPException(409, '该请求已失败，请重新发送')
        n = c.execute('SELECT COALESCE(MAX(n),0)+1 FROM turns WHERE pid=?', (pid,)).fetchone()[0]
        c.execute('INSERT INTO turns(pid,n,request_id,user_text,sent,status) VALUES(?,?,?,?,?,?)',
                  (pid, n, body.request_id, message, now, 'pending'))
        c.execute('UPDATE sessions SET pending=? WHERE pid=?', (now, pid))
        messages = [{'role': 'system', 'content': session['prompt']},
                    {'role': 'assistant', 'content': session['opening_message']}]
        for turn in rows:
            messages.extend([
                {'role': 'user', 'content': turn['user_text']},
                {'role': 'assistant', 'content': turn['assistant_text']},
            ])
        messages.append({'role': 'user', 'content': message})

    try:
        if MODE == 'demo':
            reply = DEMO_REPLIES[len(rows) % len(DEMO_REPLIES)]
            api_model = 'demo-canned'
            usage = {}
        else:
            response = httpx.post(
                f'{API_BASE}/chat/completions',
                headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
                json={
                    'model': session['model'],
                    'messages': messages,
                    'thinking': {'type': 'disabled'},
                    'temperature': session['temperature'],
                    'max_tokens': session['max_tokens'],
                    'stream': False,
                },
                timeout=httpx.Timeout(60, connect=10),
            )
            response.raise_for_status()
            data = response.json()
            reply = (data['choices'][0]['message']['content'] or '').strip()
            api_model = data.get('model', session['model'])
            usage = data.get('usage', {})
            if not reply:
                raise ValueError('empty response')
    except Exception as exc:
        if isinstance(exc, httpx.HTTPStatusError):
            logger.warning('DeepSeek API returned HTTP %s', exc.response.status_code)
        else:
            logger.warning('DeepSeek API request failed (%s)', type(exc).__name__)
        with db() as c:
            c.execute("UPDATE turns SET status='failed',error=? WHERE pid=? AND n=? AND status='pending'",
                      (type(exc).__name__, pid, n))
            c.execute('UPDATE sessions SET pending=NULL WHERE pid=? AND pending=?', (pid, now))
        raise HTTPException(503, '回复暂时失败，本轮未计入有效互动，请重新发送。')

    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        fresh = current(c, request)
        if fresh['status'] != 'active' or fresh['pending'] != now:
            raise HTTPException(409, '实验状态已变更')
        c.execute("UPDATE turns SET assistant_text=?,received=?,status='ok',api_model=?,usage=? WHERE pid=? AND n=?",
                  (reply, time.time(), api_model, json.dumps(usage, ensure_ascii=False), pid, n))
        c.execute('UPDATE sessions SET pending=NULL WHERE pid=?', (pid,))
        return state(c, current(c, request))


@app.post('/api/finish')
def finish(body: Finish, request: Request):
    if not body.output.strip():
        raise HTTPException(400, '请填写最终方案')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        session = current(c, request)
        result = state(c, session)
        if session['status'] == 'completed':
            return result
        if not result['can_finish']:
            raise HTTPException(409, '尚未达到互动要求或仍有消息处理中')
        code = 'EXP-' + secrets.token_hex(8).upper()
        c.execute("UPDATE sessions SET status='completed',ended=?,code=?,output=? WHERE pid=?",
                  (time.time(), code, body.output.strip(), session['pid']))
        return state(c, current(c, request))


@app.post('/api/withdraw')
def withdraw(request: Request):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        session = current(c, request)
        if session['status'] == 'completed':
            raise HTTPException(409, '已完成，请按知情同意说明联系研究者申请撤回')
        c.execute('DELETE FROM turns WHERE pid=?', (session['pid'],))
        c.execute("UPDATE sessions SET status='withdrawn',ended=?,pending=NULL,output=NULL,external_id=NULL WHERE pid=?",
                  (time.time(), session['pid']))
        return {'status': 'withdrawn'}


def admin(credentials: HTTPBasicCredentials = Depends(security)):
    username_ok = hmac.compare_digest(credentials.username.encode(), ADMIN_USERNAME.encode())
    password_ok = hmac.compare_digest(credentials.password.encode(), ADMIN_PASSWORD.encode())
    if not (username_ok and password_ok):
        raise HTTPException(401, '研究者账号或密码不正确', headers={'WWW-Authenticate': 'Basic realm="Researcher Dashboard"'})


def require_admin(request: Request):
    # Apply HTTP Basic to every private research endpoint, including detail and exports.
    return admin


def export_data():
    with db() as c:
        sessions = [dict(r) for r in c.execute('''SELECT
            pid,external_id,condition,partner_name,partner_role,partner_avatar,partner_intro,
            started,ended,status,code,mode,model,prompt,prompt_version,consent,consent_version,
            debrief_version,ethics_reference,min_seconds,min_turns,max_turns,output,temperature,max_tokens
            FROM sessions WHERE mode=? ORDER BY started''', (MODE,))]
        pids = [row['pid'] for row in sessions]
        if pids:
            placeholders = ','.join('?' for _ in pids)
            turns = [dict(r) for r in c.execute(f'''SELECT pid,n,request_id,user_text,assistant_text,sent,received,
                status,error,api_model,usage FROM turns WHERE pid IN ({placeholders}) ORDER BY pid,n''', pids)]
        else:
            turns = []
    by_pid = {}
    for turn in turns:
        by_pid.setdefault(turn['pid'], 0)
        if turn['status'] == 'ok':
            by_pid[turn['pid']] += 1
    for session in sessions:
        session['duration_seconds'] = round(session['ended'] - session['started'], 2) if session['ended'] else None
        session['successful_turns'] = by_pid.get(session['pid'], 0)
        session['started_utc'] = datetime.fromtimestamp(session['started'], timezone.utc).isoformat()
        session['ended_utc'] = datetime.fromtimestamp(session['ended'], timezone.utc).isoformat() if session['ended'] else None
    return sessions, turns


def csv_response(data, name, fields):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for row in data:
        safe = {}
        for key, value in row.items():
            if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
                safe[key] = "'" + value
            else:
                safe[key] = value
        writer.writerow(safe)
    return Response('\ufeff' + buf.getvalue(), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{name}.csv"'})


@app.get('/admin', dependencies=[Depends(admin)])
def dashboard():
    sessions, _ = export_data()
    ai_count = sum(1 for x in sessions if x['condition'] == 'ai' and x['status'] != 'withdrawn')
    human_count = sum(1 for x in sessions if x['condition'] == 'human' and x['status'] != 'withdrawn')
    completed = sum(1 for x in sessions if x['status'] == 'completed')
    rows = []
    for item in sessions:
        condition_label = 'AI' if item['condition'] == 'ai' else 'Human coworker'
        rows.append(
            '<tr>'
            f'<td><a href="/admin/session/{html.escape(item["pid"])}">{html.escape(item["pid"])}</a></td>'
            f'<td>{html.escape(item["external_id"] or "—")}</td>'
            f'<td>{condition_label}</td>'
            f'<td>{html.escape(item["partner_name"])}</td>'
            f'<td>{html.escape(item["status"])}</td>'
            f'<td>{item["successful_turns"]}</td>'
            f'<td>{html.escape(item["code"] or "—")}</td>'
            '</tr>'
        )
    body_rows = ''.join(rows) or '<tr><td colspan="7">暂无参与者记录</td></tr>'
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"><title>研究者后台</title><main class="admin-main">
    <h1>研究者后台</h1><p>仅授权研究团队可访问。导出文件包含参与者文本，应存放在受控、安全的位置。</p>
    <div class="admin-stats"><div><strong>{len(sessions)}</strong><span>全部记录</span></div><div><strong>{completed}</strong><span>已完成</span></div><div><strong>{ai_count}</strong><span>AI 条件</span></div><div><strong>{human_count}</strong><span>Human coworker 条件</span></div></div>
    <h2>参与者记录</h2><div class="table-wrap"><table><thead><tr><th>匿名编号</th><th>问卷编号</th><th>条件</th><th>展示身份</th><th>状态</th><th>有效轮数</th><th>完成码</th></tr></thead><tbody>{body_rows}</tbody></table></div>
    <h2>数据导出</h2><ul><li><a href="/admin/export.xlsx">下载 Excel 工作簿（参与者 + 逐轮对话）</a></li><li><a href="/admin/sessions.csv">下载参与者记录 CSV</a></li><li><a href="/admin/turns.csv">下载逐轮对话 CSV（含双方全部文本）</a></li><li><a href="/admin/export.json">下载完整 JSON</a></li></ul>
    <p class="muted">数据库位置由 DB_PATH 决定；Railway 上应挂载持久化 Volume 至 /app/data。</p></main></html>'''
    return HTMLResponse(page)


@app.get('/admin/session/{pid}', dependencies=[Depends(admin)])
def session_detail(pid: str):
    with db() as c:
        session = c.execute('SELECT * FROM sessions WHERE pid=?', (pid,)).fetchone()
        if session is None or session['mode'] != MODE:
            raise HTTPException(404, '未找到该参与者记录')
        turns = c.execute('SELECT * FROM turns WHERE pid=? ORDER BY n', (pid,)).fetchall()
    condition_label = 'AI' if session['condition'] == 'ai' else 'Human coworker'
    rows = []
    for turn in turns:
        rows.append(
            '<tr>'
            f'<td>{turn["n"]}</td>'
            f'<td>{html.escape(turn["status"] or "")}</td>'
            f'<td>{html.escape(turn["user_text"] or "")}</td>'
            f'<td>{html.escape(turn["assistant_text"] or "")}</td>'
            f'<td>{turn["sent"]}</td><td>{turn["received"] or ""}</td>'
            '</tr>'
        )
    turn_rows = ''.join(rows) or '<tr><td colspan="6">暂无对话记录</td></tr>'
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"><title>参与者 {html.escape(pid)}</title><main class="admin-main">
    <p><a href="/admin">← 返回研究者后台</a></p><h1>参与者 {html.escape(pid)}</h1>
    <table><tbody>
    <tr><th>问卷编号</th><td>{html.escape(session['external_id'] or '—')}</td><th>条件</th><td>{condition_label}</td></tr>
    <tr><th>展示身份</th><td>{html.escape(session['partner_name'] or '')}</td><th>状态</th><td>{html.escape(session['status'])}</td></tr>
    <tr><th>开始时间</th><td>{session['started']}</td><th>结束时间</th><td>{session['ended'] or '—'}</td></tr>
    <tr><th>完成码</th><td>{html.escape(session['code'] or '—')}</td><th>模型</th><td>{html.escape(session['model'])}</td></tr>
    <tr><th>最终方案</th><td colspan="3">{html.escape(session['output'] or '—')}</td></tr>
    <tr><th>角色介绍</th><td colspan="3">{html.escape(session['partner_intro'] or '')}</td></tr>
    </tbody></table><h2>完整对话记录</h2><div class="table-wrap"><table><thead><tr><th>轮次</th><th>状态</th><th>参与者输入</th><th>合作伙伴回复</th><th>发送时间</th><th>回复时间</th></tr></thead><tbody>{turn_rows}</tbody></table></div>
    </main></html>'''
    return HTMLResponse(page)


@app.get('/admin/export.json', dependencies=[Depends(admin)])
def export_json():
    sessions, turns = export_data()
    return JSONResponse({'sessions': sessions, 'turns': turns}, headers={'Content-Disposition': 'attachment; filename="study.json"'})


@app.get('/admin/sessions.csv', dependencies=[Depends(admin)])
def session_csv():
    sessions, _ = export_data()
    fields = list(sessions[0]) if sessions else [
        'pid', 'external_id', 'condition', 'partner_name', 'partner_role', 'partner_avatar', 'partner_intro',
        'started', 'ended', 'status', 'code', 'mode', 'model', 'prompt', 'prompt_version', 'consent',
        'consent_version', 'debrief_version', 'ethics_reference', 'min_seconds', 'min_turns', 'max_turns',
        'output', 'temperature', 'max_tokens', 'duration_seconds', 'successful_turns', 'started_utc', 'ended_utc'
    ]
    return csv_response(sessions, 'sessions', fields)


@app.get('/admin/turns.csv', dependencies=[Depends(admin)])
def turn_csv():
    _, turns = export_data()
    fields = list(turns[0]) if turns else ['pid', 'n', 'request_id', 'user_text', 'assistant_text', 'sent', 'received', 'status', 'error', 'api_model', 'usage']
    return csv_response(turns, 'turns', fields)


@app.get('/admin/export.xlsx', dependencies=[Depends(admin)])
def export_xlsx():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise HTTPException(503, 'Excel 导出组件未安装，请使用 CSV 或联系研究者')
    sessions, turns = export_data()
    workbook = Workbook()
    sheet_sessions = workbook.active
    sheet_sessions.title = 'Participants'
    sheet_turns = workbook.create_sheet('Conversation turns')
    for sheet, data in ((sheet_sessions, sessions), (sheet_turns, turns)):
        fields = list(data[0]) if data else (['pid'] if sheet is sheet_sessions else ['pid', 'n', 'user_text', 'assistant_text'])
        sheet.append(fields)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='284D6C')
        for row in data:
            values = []
            for field in fields:
                value = row.get(field)
                if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
                    value = "'" + value
                values.append(value)
            sheet.append(values)
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for col in sheet.columns:
            max_len = min(max((len(str(cell.value or '')) for cell in col), default=10), 55)
            sheet.column_dimensions[get_column_letter(col[0].column)].width = max(12, max_len + 2)
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return Response(output.getvalue(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': 'attachment; filename="research-data.xlsx"'})
