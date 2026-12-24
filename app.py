import asyncio
import csv
import hashlib
import hmac
import html
import io
import json
import logging
import os
import random
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


MODE = os.getenv('MODE', 'demo').lower()
PILOT_CONDITION = os.getenv('PILOT_CONDITION', 'random').lower()
ASSIGNMENT_METHOD = os.getenv('ASSIGNMENT_METHOD', 'permuted_block').lower()
AI_RATIO = float(os.getenv('AI_RATIO', '0.5'))
ALLOW_GROUP_LINK = env_bool('ALLOW_GROUP_LINK', True)
AI_GROUP_TOKEN = os.getenv('AI_GROUP_TOKEN', 'a').strip() or 'a'
HUMAN_GROUP_TOKEN = os.getenv('HUMAN_GROUP_TOKEN', 'b').strip() or 'b'

KEY = os.getenv('DEEPSEEK_API_KEY', '').strip()
MODEL = os.getenv('DEEPSEEK_MODEL', 'deepseek-flash').strip()
API_BASE = os.getenv('DEEPSEEK_BASE_URL', 'https://api.deepseek.com').rstrip('/')
THINKING_MODE = os.getenv('DEEPSEEK_THINKING', 'disabled').strip().lower()

ADMIN_USERNAME = os.getenv('ADMIN_USERNAME', '15872392182')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'demo-admin-change-me')
ADMIN_PASSWORD_HASH = os.getenv('ADMIN_PASSWORD_HASH', '').strip()
ADMIN_MAX_LOGIN_ATTEMPTS = int(os.getenv('ADMIN_MAX_LOGIN_ATTEMPTS', '5'))
ADMIN_LOCKOUT_SECONDS = int(os.getenv('ADMIN_LOCKOUT_SECONDS', '300'))
ADMIN_SESSION_TTL = int(os.getenv('ADMIN_SESSION_TTL', str(12 * 3600)))

ACCESS = os.getenv('STUDY_ACCESS_CODE', 'demo')
SECURE = env_bool('SECURE_COOKIE', False)
MIN_SECONDS = int(os.getenv('MIN_SECONDS', '240'))
MIN_TURNS = int(os.getenv('MIN_TURNS', '4'))
MAX_TURNS = int(os.getenv('MAX_TURNS', '12'))
MAX_SESSIONS = int(os.getenv('MAX_SESSIONS', '400'))
MAX_CHARS = 500
TEMPERATURE = float(os.getenv('DEEPSEEK_TEMPERATURE', '0.7'))
MAX_TOKENS = int(os.getenv('DEEPSEEK_MAX_TOKENS', '320'))
PROMPT_VERSION = os.getenv('PROMPT_VERSION', 'v1.4')
CONSENT_VERSION = os.getenv('CONSENT_VERSION', 'ethics-approved-consent-v1')
DEBRIEF_VERSION = os.getenv('DEBRIEF_VERSION', 'ethics-approved-debrief-v1')
ETHICS_REFERENCE = os.getenv('ETHICS_PROTOCOL_REFERENCE', '')
SURVEY_URL = os.getenv('POST_EXPERIMENT_SURVEY_URL', '').strip()

# Dynamic reply-speed simulation (based on reply length)
HUMAN_TYPING_ENABLED = env_bool('HUMAN_TYPING_ENABLED', True)
HUMAN_TYPING_BASE_SEC = float(os.getenv('HUMAN_TYPING_BASE_SEC', '1.4'))
HUMAN_TYPING_CHARS_PER_SEC = float(os.getenv('HUMAN_TYPING_CHARS_PER_SEC', '7.5'))
HUMAN_TYPING_MIN_SEC = float(os.getenv('HUMAN_TYPING_MIN_SEC', '1.8'))
HUMAN_TYPING_MAX_SEC = float(os.getenv('HUMAN_TYPING_MAX_SEC', '12.0'))
HUMAN_TYPING_JITTER = float(os.getenv('HUMAN_TYPING_JITTER', '0.15'))

AI_TYPING_ENABLED = env_bool('AI_TYPING_ENABLED', False)
AI_TYPING_BASE_SEC = float(os.getenv('AI_TYPING_BASE_SEC', '0.3'))
AI_TYPING_CHARS_PER_SEC = float(os.getenv('AI_TYPING_CHARS_PER_SEC', '40.0'))
AI_TYPING_MIN_SEC = float(os.getenv('AI_TYPING_MIN_SEC', '0.0'))
AI_TYPING_MAX_SEC = float(os.getenv('AI_TYPING_MAX_SEC', '2.5'))
AI_TYPING_JITTER = float(os.getenv('AI_TYPING_JITTER', '0.05'))

DEFAULT_DB_NAME = {'demo': 'demo.sqlite3', 'pilot': 'pilot.sqlite3', 'live': 'study.sqlite3'}.get(MODE, 'demo.sqlite3')
DB = Path(os.getenv('DB_PATH', str(ROOT / 'data' / DEFAULT_DB_NAME)))
DB.parent.mkdir(parents=True, exist_ok=True)

PROMPT_AI_RAW = (ROOT / 'system_prompt_ai.txt').read_text(encoding='utf-8').strip()
PROMPT_HUMAN_RAW = (ROOT / 'system_prompt_human.txt').read_text(encoding='utf-8').strip()
CONSENT = (ROOT / 'consent.txt').read_text(encoding='utf-8').strip()

AI_PARTNER = {
    'name': os.getenv('AI_PARTNER_NAME', 'AI Assistant').strip() or 'AI Assistant',
    'role': os.getenv('AI_PARTNER_ROLE', 'AI 营销协作伙伴').strip() or 'AI 营销协作伙伴',
    'avatar': 'bot',
    'intro': os.getenv(
        'AI_PARTNER_INTRO',
        '你的 AI 营销协作伙伴，与你一起分析消费者需求、讨论产品定位，并制定营销推广方案。',
    ).strip(),
    'opening': os.getenv(
        'AI_PARTNER_OPENING',
        '你好！我是你的 AI 营销协作伙伴。我们可以一起讨论这款保温杯的核心卖点、广告语和推广策略。你有什么初步想法？',
    ).strip(),
}

_human_name = os.getenv('HUMAN_PARTNER_NAME', 'Alex').strip() or 'Alex'
_human_role = os.getenv('HUMAN_PARTNER_ROLE', '营销团队同事').strip() or '营销团队同事'
HUMAN_PARTNER = {
    'name': _human_name,
    'role': _human_role,
    'avatar': 'person',
    'intro': os.getenv(
        'HUMAN_PARTNER_INTRO',
        f'你的{_human_role} {_human_name}，与你共同讨论产品定位、广告语和推广策略。',
    ).strip(),
    'opening': os.getenv(
        'HUMAN_PARTNER_OPENING',
        f'你好，我是 {_human_name}，和你一起参与这次营销讨论的同事。我们先从产品定位和目标消费者需求入手吧，你有什么初步想法？',
    ).strip(),
}

PROMPT_AI = PROMPT_AI_RAW.replace('AI Assistant', AI_PARTNER['name'])
PROMPT_HUMAN = PROMPT_HUMAN_RAW.replace('Alex', HUMAN_PARTNER['name'])

DEMO_REPLIES = [
    '针对年轻职场人士，我觉得通勤场景值得重点考虑。你刚才提到的方向里，哪一点最能解决他们的实际需求？',
    '这个思路可以继续展开。我们可以把产品特点转化成消费者能直接感受到的利益点，比如轻便好带或者放包里不漏水。你更想突出哪一项？',
    '嗯，我理解你的考虑。除了产品卖点，广告语也得够顺口、好记，让人看一眼就能想到办公或通勤场景。你觉得怎么说更有感觉？',
    '推广上可以把线上种草和真实办公场景结合起来，重点看年轻上班族平时在哪容易刷到。你有没有倾向的渠道？',
]

logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO').upper())
logger = logging.getLogger('research-chat')

if (
    MODE not in ('demo', 'pilot', 'live')
    or PILOT_CONDITION not in ('ai', 'human', 'random')
    or ASSIGNMENT_METHOD not in ('permuted_block', 'simple_random')
    or not 0 <= AI_RATIO <= 1
    or not 0 <= MIN_SECONDS <= 3600
    or not 1 <= MIN_TURNS <= MAX_TURNS <= 30
    or MAX_SESSIONS < 1
):
    raise RuntimeError('Invalid experiment settings')
if not 0 <= TEMPERATURE <= 2 or not 64 <= MAX_TOKENS <= 2000:
    raise RuntimeError('Invalid model generation settings')
if THINKING_MODE not in ('disabled', 'enabled'):
    raise RuntimeError('DEEPSEEK_THINKING must be disabled or enabled')
if SURVEY_URL and urlparse(SURVEY_URL).scheme != 'https':
    raise RuntimeError('POST_EXPERIMENT_SURVEY_URL must use HTTPS')
if HUMAN_TYPING_CHARS_PER_SEC <= 0 or AI_TYPING_CHARS_PER_SEC <= 0:
    raise RuntimeError('Typing speed must be positive')
if HUMAN_TYPING_MIN_SEC < 0 or HUMAN_TYPING_MAX_SEC < HUMAN_TYPING_MIN_SEC:
    raise RuntimeError('Invalid human typing delay bounds')
if AI_TYPING_MIN_SEC < 0 or AI_TYPING_MAX_SEC < AI_TYPING_MIN_SEC:
    raise RuntimeError('Invalid AI typing delay bounds')


def has_strong_admin_secret() -> bool:
    if ADMIN_PASSWORD_HASH:
        return ADMIN_PASSWORD_HASH.startswith('pbkdf2_sha256$')
    return len(ADMIN_PASSWORD) >= 16 and ADMIN_PASSWORD != 'demo-admin-change-me'


if MODE in ('pilot', 'live') and not KEY:
    raise RuntimeError('Missing DEEPSEEK_API_KEY in environment variables.')

if MODE in ('pilot', 'live') and not SECURE:
    logger.warning('SECURE_COOKIE is not enabled; set SECURE_COOKIE=1 in HTTPS production.')
if MODE in ('pilot', 'live') and not has_strong_admin_secret():
    logger.warning('ADMIN_PASSWORD is weak or default; consider setting a stronger password.')


def hash_password(password: str, salt: str | None = None, iterations: int = 200_000) -> str:
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt_hex.encode('utf-8'), iterations).hex()
    return f'pbkdf2_sha256${iterations}${salt_hex}${digest}'


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, iter_str, salt_hex, expected_hex = encoded.split('$', 3)
        if scheme != 'pbkdf2_sha256':
            return False
        iterations = int(iter_str)
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt_hex.encode('utf-8'), iterations).hex()
    return hmac.compare_digest(computed, expected_hex)


_ACTIVE_ADMIN_HASH = ADMIN_PASSWORD_HASH if ADMIN_PASSWORD_HASH else hash_password(ADMIN_PASSWORD)
_ACTIVE_ADMIN_SOURCE = ADMIN_PASSWORD_HASH or ADMIN_PASSWORD


def verify_admin_credentials(username: str, password: str) -> bool:
    global _ACTIVE_ADMIN_HASH, _ACTIVE_ADMIN_SOURCE
    current_source = ADMIN_PASSWORD_HASH or ADMIN_PASSWORD
    if current_source != _ACTIVE_ADMIN_SOURCE:
        _ACTIVE_ADMIN_HASH = ADMIN_PASSWORD_HASH if ADMIN_PASSWORD_HASH else hash_password(ADMIN_PASSWORD)
        _ACTIVE_ADMIN_SOURCE = current_source
    username_ok = hmac.compare_digest(username.encode('utf-8'), ADMIN_USERNAME.encode('utf-8'))
    password_ok = verify_password(password, _ACTIVE_ADMIN_HASH)
    return username_ok and password_ok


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


def add_column_if_missing(con, table: str, column: str, definition: str):
    names = {r['name'] for r in con.execute(f'PRAGMA table_info({table})').fetchall()}
    if column not in names:
        con.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')


def init_db():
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
        CREATE TABLE IF NOT EXISTS admin_sessions (
          token TEXT PRIMARY KEY, username TEXT NOT NULL,
          created REAL NOT NULL, expires REAL NOT NULL, ip TEXT
        );
        CREATE TABLE IF NOT EXISTS admin_login_attempts (
          ip TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0,
          locked_until REAL NOT NULL DEFAULT 0, updated REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS admin_audit_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts REAL NOT NULL, ip TEXT, username TEXT,
          action TEXT NOT NULL, status TEXT NOT NULL, detail TEXT
        );
        CREATE TABLE IF NOT EXISTS runtime_settings (
          key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL
        );
        ''')
        # Safe additive migrations for existing databases
        add_column_if_missing(c, 'sessions', 'partner_name', "TEXT NOT NULL DEFAULT ''")
        add_column_if_missing(c, 'sessions', 'partner_role', "TEXT NOT NULL DEFAULT ''")
        add_column_if_missing(c, 'sessions', 'partner_avatar', "TEXT NOT NULL DEFAULT 'person'")
        add_column_if_missing(c, 'sessions', 'partner_intro', "TEXT NOT NULL DEFAULT ''")
        add_column_if_missing(c, 'sessions', 'opening_message', "TEXT NOT NULL DEFAULT ''")
        add_column_if_missing(c, 'sessions', 'prompt_version', "TEXT NOT NULL DEFAULT 'v1.3'")
        add_column_if_missing(c, 'sessions', 'consent_version', "TEXT NOT NULL DEFAULT 'v1'")
        add_column_if_missing(c, 'sessions', 'debrief_version', "TEXT NOT NULL DEFAULT 'v1'")
        add_column_if_missing(c, 'sessions', 'ethics_reference', "TEXT NOT NULL DEFAULT ''")
        add_column_if_missing(c, 'sessions', 'assignment_method', "TEXT NOT NULL DEFAULT 'permuted_block'")
        add_column_if_missing(c, 'sessions', 'created_at', 'REAL')

        add_column_if_missing(c, 'turns', 'api_latency_ms', 'INTEGER')
        add_column_if_missing(c, 'turns', 'simulated_delay_ms', 'INTEGER')
        add_column_if_missing(c, 'turns', 'total_latency_ms', 'INTEGER')


init_db()

app = FastAPI(title='Research Chat', docs_url=None, redoc_url=None, openapi_url=None)
basic_security = HTTPBasic(auto_error=False)


@app.middleware('http')
async def security_headers(req: Request, call_next):
    if req.method == 'POST' and req.headers.get('sec-fetch-site') == 'cross-site':
        return JSONResponse({'detail': '跨站请求已拒绝'}, 403)
    res = await call_next(req)
    res.headers['Cache-Control'] = 'no-store'
    res.headers['X-Content-Type-Options'] = 'nosniff'
    res.headers['Referrer-Policy'] = 'no-referrer'
    res.headers['X-Frame-Options'] = 'DENY'
    res.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    return res


class Start(BaseModel):
    access_code: str = Field(max_length=100)
    external_id: str = Field(default='', max_length=80)
    consent: bool
    group_token: str = Field(default='', max_length=40)


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_CHARS)
    request_id: str = Field(min_length=8, max_length=80)


class Finish(BaseModel):
    output: str = Field(min_length=1, max_length=2000)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get('x-forwarded-for', '').strip()
    if forwarded:
        return forwarded.split(',')[0].strip()[:64]
    return (request.client.host if request.client else 'unknown')[:64]


def log_admin_event(c, ip: str, username: str, action: str, status: str, detail: str = ''):
    c.execute(
        'INSERT INTO admin_audit_logs(ts,ip,username,action,status,detail) VALUES(?,?,?,?,?,?)',
        (time.time(), ip, username, action, status, detail[:500]),
    )


def current(c, request: Request):
    sid = request.cookies.get('study_session', '')
    row = c.execute('SELECT * FROM sessions WHERE sid=?', (sid,)).fetchone()
    if row is None or row['mode'] != MODE or row['status'] == 'withdrawn':
        raise HTTPException(401, '当前会话已失效，请重新进入实验')
    return row


def get_runtime_overrides(c) -> dict[str, str]:
    try:
        rows = c.execute('SELECT key, value FROM runtime_settings').fetchall()
        return {r['key']: r['value'] for r in rows}
    except sqlite3.OperationalError:
        return {}


def mask_api_key(key: str) -> str:
    if not key:
        return '未配置（请在 Railway Variables 设置 DEEPSEEK_API_KEY）'
    if len(key) <= 8:
        return '已配置（****）'
    return f'已配置（{key[:3]}****{key[-4:]}）'


def partner_for(condition: str, overrides: dict[str, str] | None = None) -> dict:
    ov = overrides or {}
    base = dict(AI_PARTNER if condition == 'ai' else HUMAN_PARTNER)
    prefix = 'ai_partner_' if condition == 'ai' else 'human_partner_'
    for field in ('name', 'role', 'intro', 'opening'):
        val = ov.get(prefix + field, '').strip()
        if val:
            base[field] = val
    return base


def prompt_for(condition: str, partner: dict) -> str:
    if condition == 'ai':
        return PROMPT_AI_RAW.replace('AI Assistant', partner['name'])
    return PROMPT_HUMAN_RAW.replace('Alex', partner['name'])


def compute_typing_delay(
    condition: str,
    reply_text: str,
    api_elapsed_sec: float,
    overrides: dict[str, str] | None = None,
) -> float:
    """Compute additional delay (seconds) to simulate natural reply speed by reply length."""
    ov = overrides or {}
    if condition == 'human':
        enabled = (ov['human_typing_enabled'] == '1') if 'human_typing_enabled' in ov else HUMAN_TYPING_ENABLED
        if not enabled:
            return 0.0
        base = float(ov['human_typing_base_sec']) if 'human_typing_base_sec' in ov else HUMAN_TYPING_BASE_SEC
        cps = float(ov['human_typing_chars_per_sec']) if 'human_typing_chars_per_sec' in ov else HUMAN_TYPING_CHARS_PER_SEC
        min_s = float(ov['human_typing_min_sec']) if 'human_typing_min_sec' in ov else HUMAN_TYPING_MIN_SEC
        max_s = float(ov['human_typing_max_sec']) if 'human_typing_max_sec' in ov else HUMAN_TYPING_MAX_SEC
        jitter = HUMAN_TYPING_JITTER
    else:
        if not AI_TYPING_ENABLED:
            return 0.0
        base = AI_TYPING_BASE_SEC
        cps = AI_TYPING_CHARS_PER_SEC
        min_s = AI_TYPING_MIN_SEC
        max_s = AI_TYPING_MAX_SEC
        jitter = AI_TYPING_JITTER

    # Count non-whitespace characters so punctuation/spaces don't inflate typing time excessively
    effective_len = len(re.sub(r'\s+', '', reply_text))
    raw_target = base + (effective_len / max(0.5, cps))
    if jitter > 0:
        factor = 1.0 + random.uniform(-jitter, jitter)
        raw_target *= factor
    target_total = max(min_s, min(max_s, raw_target))
    extra = max(0.0, target_total - max(0.0, api_elapsed_sec))
    return round(extra, 3)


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
        'name': session['partner_name'] or ('AI Assistant' if session['condition'] == 'ai' else HUMAN_PARTNER['name']),
        'role': session['partner_role'] or ('AI 营销协作伙伴' if session['condition'] == 'ai' else HUMAN_PARTNER['role']),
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


def allocate_live_condition(c) -> str:
    """Permuted blocks of four (2 AI, 2 human) or simple random allocation."""
    if ASSIGNMENT_METHOD == 'simple_random':
        return 'ai' if secrets.SystemRandom().random() < AI_RATIO else 'human'
    block = c.execute('SELECT * FROM allocation_blocks WHERE used < 4 ORDER BY block_no DESC LIMIT 1').fetchone()
    if block is None:
        last = c.execute('SELECT COALESCE(MAX(block_no),0) FROM allocation_blocks').fetchone()[0]
        assignments = ['ai', 'ai', 'human', 'human']
        secrets.SystemRandom().shuffle(assignments)
        c.execute(
            'INSERT INTO allocation_blocks(block_no,assignments,used,created) VALUES(?,?,0,?)',
            (last + 1, json.dumps(assignments), time.time()),
        )
        block = c.execute('SELECT * FROM allocation_blocks WHERE block_no=?', (last + 1,)).fetchone()
    assignments = json.loads(block['assignments'])
    condition = assignments[block['used']]
    c.execute('UPDATE allocation_blocks SET used=used+1 WHERE block_no=?', (block['block_no'],))
    return condition


@app.get('/health')
def health():
    return {'status': 'ok', 'mode': MODE, 'model': MODEL, 'prompt_version': PROMPT_VERSION}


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
    if not hmac.compare_digest(body.access_code.encode('utf-8'), ACCESS.encode('utf-8')):
        raise HTTPException(403, '进入码不正确')
    if not body.consent:
        raise HTTPException(400, '请先阅读并确认同意')
    external = body.external_id.strip() or None
    if external and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', external):
        raise HTTPException(400, '匿名编号格式无效')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = c.execute('SELECT * FROM sessions WHERE sid=?', (request.cookies.get('study_session', ''),)).fetchone()
        if existing is not None and existing['mode'] == MODE and existing['status'] != 'withdrawn':
            return state(c, existing)
        if external and c.execute('SELECT 1 FROM sessions WHERE external_id=?', (external,)).fetchone():
            raise HTTPException(409, '该编号已有实验记录，请使用原浏览器或联系研究者')
        if c.execute("SELECT COUNT(*) FROM sessions WHERE mode=? AND status != 'withdrawn'", (MODE,)).fetchone()[0] >= MAX_SESSIONS:
            raise HTTPException(409, '实验名额已满，请联系研究者')

        token = body.group_token.strip()
        if ALLOW_GROUP_LINK and token:
            if hmac.compare_digest(token.encode('utf-8'), AI_GROUP_TOKEN.encode('utf-8')):
                condition = 'ai'
                assignment_method = f'{MODE}:link_fixed:ai'
            elif hmac.compare_digest(token.encode('utf-8'), HUMAN_GROUP_TOKEN.encode('utf-8')):
                condition = 'human'
                assignment_method = f'{MODE}:link_fixed:human'
            else:
                raise HTTPException(400, '实验分组链接无效，请核对研究者提供的链接')
        elif MODE == 'live':
            condition = allocate_live_condition(c)
            assignment_method = f'live:{ASSIGNMENT_METHOD}'
        elif MODE == 'pilot':
            if PILOT_CONDITION == 'random':
                condition = allocate_live_condition(c)
                assignment_method = f'pilot:{ASSIGNMENT_METHOD}'
            else:
                condition = PILOT_CONDITION
                assignment_method = f'pilot_fixed:{PILOT_CONDITION}'
        else:
            condition = allocate_live_condition(c)
            assignment_method = f'demo:{ASSIGNMENT_METHOD}'

        overrides = get_runtime_overrides(c)
        partner = partner_for(condition, overrides)
        prompt = prompt_for(condition, partner)
        sid = secrets.token_urlsafe(32)
        pid = 'P-' + secrets.token_hex(8).upper()
        now = time.time()
        c.execute(
            '''INSERT INTO sessions (
                sid,pid,external_id,condition,started,mode,model,prompt,consent,
                min_seconds,min_turns,max_turns,temperature,max_tokens,
                partner_name,partner_role,partner_avatar,partner_intro,opening_message,
                prompt_version,consent_version,debrief_version,ethics_reference,
                assignment_method,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                sid, pid, external, condition, now, MODE, MODEL, prompt, CONSENT,
                MIN_SECONDS, MIN_TURNS, MAX_TURNS, TEMPERATURE, MAX_TOKENS,
                partner['name'], partner['role'], partner['avatar'], partner['intro'], partner['opening'],
                PROMPT_VERSION, CONSENT_VERSION, DEBRIEF_VERSION, ETHICS_REFERENCE,
                assignment_method, now,
            ),
        )
        result = state(c, c.execute('SELECT * FROM sessions WHERE sid=?', (sid,)).fetchone())
    response = JSONResponse(result)
    response.set_cookie('study_session', sid, httponly=True, secure=SECURE, samesite='strict', max_age=86400 * 7)
    return response


@app.post('/api/chat')
async def chat(body: Chat, request: Request):
    message = body.message.strip()
    if not message:
        raise HTTPException(400, '请输入消息')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        session = current(c, request)
        if session['status'] != 'active' or session['mode'] != MODE:
            raise HTTPException(409, '实验已结束或环境发生变更')
        pid = session['pid']
        condition = session['condition']
        session_model = session['model']
        session_temp = session['temperature']
        session_max_tokens = session['max_tokens']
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
        c.execute(
            'INSERT INTO turns(pid,n,request_id,user_text,sent,status) VALUES(?,?,?,?,?,?)',
            (pid, n, body.request_id, message, now, 'pending'),
        )
        c.execute('UPDATE sessions SET pending=? WHERE pid=?', (now, pid))
        messages = [
            {'role': 'system', 'content': session['prompt']},
            {'role': 'assistant', 'content': session['opening_message']},
        ]
        for turn in rows:
            messages.extend([
                {'role': 'user', 'content': turn['user_text']},
                {'role': 'assistant', 'content': turn['assistant_text']},
            ])
        messages.append({'role': 'user', 'content': message})

    t_start = time.monotonic()
    try:
        if MODE == 'demo':
            reply = DEMO_REPLIES[len(rows) % len(DEMO_REPLIES)]
            api_model = 'demo-canned'
            usage = {}
        else:
            payload = {
                'model': session_model,
                'messages': messages,
                'temperature': session_temp,
                'max_tokens': session_max_tokens,
                'stream': False,
            }
            if THINKING_MODE == 'enabled':
                payload['thinking'] = {'type': 'enabled'}
            async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
                response = await client.post(
                    f'{API_BASE}/chat/completions',
                    headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
                    json=payload,
                )
                if response.status_code == 400 and session_model != 'deepseek-chat' and 'model' in response.text.lower():
                    logger.warning('Model %s rejected with HTTP 400; retrying with deepseek-chat', session_model)
                    payload['model'] = 'deepseek-chat'
                    response = await client.post(
                        f'{API_BASE}/chat/completions',
                        headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
                        json=payload,
                    )
            response.raise_for_status()
            data = response.json()
            reply = (data['choices'][0]['message']['content'] or '').strip()
            api_model = data.get('model', session_model)
            usage = data.get('usage', {})
            if not reply:
                raise ValueError('empty response')
    except Exception as exc:
        api_latency_ms = int((time.monotonic() - t_start) * 1000)
        if isinstance(exc, httpx.HTTPStatusError):
            body_snippet = re.sub(r'\s+', ' ', (exc.response.text or ''))[:180]
            err_label = f'HTTP_{exc.response.status_code}: {body_snippet}' if body_snippet else f'HTTP_{exc.response.status_code}'
            logger.warning('DeepSeek API returned HTTP %s: %s', exc.response.status_code, body_snippet)
        else:
            err_label = type(exc).__name__
            logger.warning('DeepSeek API request failed (%s)', err_label)
        with db() as c:
            c.execute(
                "UPDATE turns SET status='failed',error=?,api_latency_ms=?,total_latency_ms=? WHERE pid=? AND n=? AND status='pending'",
                (err_label, api_latency_ms, api_latency_ms, pid, n),
            )
            c.execute('UPDATE sessions SET pending=NULL WHERE pid=? AND pending=?', (pid, now))
        raise HTTPException(503, '回复暂时失败，本轮未计入有效互动，请重新发送。')

    api_elapsed_sec = time.monotonic() - t_start
    api_latency_ms = int(api_elapsed_sec * 1000)

    with db() as c:
        typing_overrides = get_runtime_overrides(c)
    extra_delay_sec = compute_typing_delay(condition, reply, api_elapsed_sec, typing_overrides)
    if extra_delay_sec > 0:
        await asyncio.sleep(extra_delay_sec)

    total_latency_ms = int((time.monotonic() - t_start) * 1000)
    simulated_delay_ms = max(0, total_latency_ms - api_latency_ms)

    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        fresh = current(c, request)
        if fresh['status'] != 'active' or fresh['pending'] != now:
            raise HTTPException(409, '实验状态已变更')
        c.execute(
            '''UPDATE turns
               SET assistant_text=?,received=?,status='ok',api_model=?,usage=?,
                   api_latency_ms=?,simulated_delay_ms=?,total_latency_ms=?
               WHERE pid=? AND n=?''',
            (
                reply, time.time(), api_model, json.dumps(usage, ensure_ascii=False),
                api_latency_ms, simulated_delay_ms, total_latency_ms, pid, n,
            ),
        )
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
        c.execute(
            "UPDATE sessions SET status='completed',ended=?,code=?,output=? WHERE pid=?",
            (time.time(), code, body.output.strip(), session['pid']),
        )
        return state(c, current(c, request))


@app.post('/api/withdraw')
def withdraw(request: Request):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        session = current(c, request)
        if session['status'] == 'completed':
            raise HTTPException(409, '已完成，请按知情同意说明联系研究者申请撤回')
        c.execute('DELETE FROM turns WHERE pid=?', (session['pid'],))
        c.execute(
            "UPDATE sessions SET status='withdrawn',ended=?,pending=NULL,output=NULL,external_id=NULL WHERE pid=?",
            (time.time(), session['pid']),
        )
        response = JSONResponse({'status': 'withdrawn'})
        response.delete_cookie('study_session')
        return response


# ---------------------------------------------------------------------------
# Researcher authentication, brute-force protection, and audit logging
# ---------------------------------------------------------------------------


def check_admin_lockout(c, ip: str) -> int:
    row = c.execute('SELECT failures, locked_until FROM admin_login_attempts WHERE ip=?', (ip,)).fetchone()
    if row and row['locked_until'] > time.time():
        return int(row['locked_until'] - time.time()) + 1
    return 0


def record_admin_failure(c, ip: str) -> int:
    now = time.time()
    row = c.execute('SELECT failures, locked_until FROM admin_login_attempts WHERE ip=?', (ip,)).fetchone()
    failures = (row['failures'] + 1) if (row and row['locked_until'] <= now) else 1
    locked_until = (now + ADMIN_LOCKOUT_SECONDS) if failures >= ADMIN_MAX_LOGIN_ATTEMPTS else 0.0
    c.execute(
        '''INSERT INTO admin_login_attempts(ip,failures,locked_until,updated)
           VALUES(?,?,?,?)
           ON CONFLICT(ip) DO UPDATE SET failures=excluded.failures,
           locked_until=excluded.locked_until, updated=excluded.updated''',
        (ip, failures, locked_until, now),
    )
    return int(locked_until - now) if locked_until > now else 0


def clear_admin_failures(c, ip: str):
    c.execute('DELETE FROM admin_login_attempts WHERE ip=?', (ip,))


def authenticate_admin(request: Request, credentials: HTTPBasicCredentials | None = None) -> str | None:
    """Return admin username if authenticated via session cookie or HTTP Basic, else None."""
    now = time.time()
    token = request.cookies.get('admin_session', '')
    if token:
        with db() as c:
            row = c.execute('SELECT username, expires FROM admin_sessions WHERE token=?', (token,)).fetchone()
            if row and row['expires'] > now:
                return row['username']
            if row:
                c.execute('DELETE FROM admin_sessions WHERE token=?', (token,))
    if credentials is not None:
        ip = client_ip(request)
        with db() as c:
            if check_admin_lockout(c, ip) > 0:
                log_admin_event(c, ip, credentials.username, 'basic_auth', 'locked', 'IP locked out')
                raise HTTPException(429, '登录失败次数过多，请稍后再试')
            if verify_admin_credentials(credentials.username, credentials.password):
                clear_admin_failures(c, ip)
                return credentials.username
            record_admin_failure(c, ip)
            log_admin_event(c, ip, credentials.username, 'basic_auth', 'failed', 'Invalid credentials')
    return None


def require_admin_api(
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(basic_security),
) -> str:
    username = authenticate_admin(request, credentials)
    if not username:
        with db() as c:
            log_admin_event(c, client_ip(request), '', 'access', 'unauthorized', request.url.path)
        raise HTTPException(
            401,
            '研究者未登录或账号密码不正确',
            headers={'WWW-Authenticate': 'Basic realm="Researcher Dashboard"'},
        )
    return username


def render_login_page(error_msg: str = '', next_url: str = '/admin') -> HTMLResponse:
    err_html = f'<p id="error" role="alert">{html.escape(error_msg)}</p>' if error_msg else ''
    safe_next = next_url if next_url.startswith('/admin') else '/admin'
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"><title>研究者后台登录</title>
    <main class="login-main">
      <header><div><small>人机协作实验平台</small><h1>研究者后台登录</h1></div></header>
      {err_html}
      <form class="login-form" method="post" action="/admin/login">
        <input type="hidden" name="next_url" value="{html.escape(safe_next)}">
        <label>研究者账号<input name="username" autocomplete="username" required></label>
        <label>密码<input name="password" type="password" autocomplete="current-password" required></label>
        <button type="submit">登录后台</button>
      </form>
      <p class="muted">仅授权研究团队成员可登录查看和导出实验数据。连续登录失败将触发临时锁定。</p>
    </main></html>'''
    return HTMLResponse(page)


@app.get('/admin/login')
def admin_login_get(request: Request, next: str = '/admin'):
    if authenticate_admin(request):
        return RedirectResponse(next if next.startswith('/admin') else '/admin', status_code=302)
    return render_login_page(next_url=next)


@app.post('/admin/login')
def admin_login_post(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next_url: str = Form('/admin'),
):
    ip = client_ip(request)
    safe_next = next_url if next_url.startswith('/admin') else '/admin'
    with db() as c:
        wait_sec = check_admin_lockout(c, ip)
        if wait_sec > 0:
            log_admin_event(c, ip, username, 'login', 'locked', f'wait {wait_sec}s')
            return render_login_page(f'登录失败次数过多，请 {wait_sec} 秒后再试。', safe_next)
        if not verify_admin_credentials(username.strip(), password):
            locked = record_admin_failure(c, ip)
            log_admin_event(c, ip, username.strip(), 'login', 'failed', 'wrong username or password')
            if locked > 0:
                return render_login_page(f'账号或密码错误，已触发安全锁定，请 {locked} 秒后再试。', safe_next)
            return render_login_page('研究者账号或密码不正确，请重试。', safe_next)
        clear_admin_failures(c, ip)
        token = secrets.token_urlsafe(32)
        now = time.time()
        c.execute('DELETE FROM admin_sessions WHERE expires <= ?', (now,))
        c.execute(
            'INSERT INTO admin_sessions(token,username,created,expires,ip) VALUES(?,?,?,?,?)',
            (token, username.strip(), now, now + ADMIN_SESSION_TTL, ip),
        )
        log_admin_event(c, ip, username.strip(), 'login', 'ok', 'session created')
    response = RedirectResponse(safe_next, status_code=302)
    response.set_cookie(
        'admin_session',
        token,
        httponly=True,
        secure=SECURE,
        samesite='lax',
        max_age=ADMIN_SESSION_TTL,
    )
    return response


@app.post('/admin/logout')
def admin_logout(request: Request):
    token = request.cookies.get('admin_session', '')
    with db() as c:
        if token:
            row = c.execute('SELECT username FROM admin_sessions WHERE token=?', (token,)).fetchone()
            c.execute('DELETE FROM admin_sessions WHERE token=?', (token,))
            log_admin_event(c, client_ip(request), row['username'] if row else '', 'logout', 'ok', '')
    response = RedirectResponse('/admin/login', status_code=302)
    response.delete_cookie('admin_session')
    return response


# ---------------------------------------------------------------------------
# Filtering, message flattening, and export helpers
# ---------------------------------------------------------------------------


def parse_date_bounds(date_from: str, date_to: str) -> tuple[float | None, float | None]:
    ts_from = None
    ts_to = None
    if date_from:
        try:
            dt = datetime.strptime(date_from.strip(), '%Y-%m-%d').replace(tzinfo=timezone.utc)
            ts_from = dt.timestamp()
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to.strip(), '%Y-%m-%d').replace(tzinfo=timezone.utc)
            ts_to = dt.timestamp() + 86400
        except ValueError:
            pass
    return ts_from, ts_to


def export_data(
    condition: str = '',
    status: str = '',
    date_from: str = '',
    date_to: str = '',
    q: str = '',
):
    where = ['mode = ?']
    params: list = [MODE]

    if condition in ('ai', 'human'):
        where.append('condition = ?')
        params.append(condition)
    if status in ('active', 'completed', 'withdrawn'):
        where.append('status = ?')
        params.append(status)

    ts_from, ts_to = parse_date_bounds(date_from, date_to)
    if ts_from is not None:
        where.append('started >= ?')
        params.append(ts_from)
    if ts_to is not None:
        where.append('started < ?')
        params.append(ts_to)

    keyword = q.strip()
    if keyword:
        like = f'%{keyword}%'
        where.append('(pid LIKE ? OR COALESCE(external_id, \'\') LIKE ? OR COALESCE(code, \'\') LIKE ?)')
        params.extend([like, like, like])

    where_sql = ' AND '.join(where)
    with db() as c:
        sessions = [
            dict(r)
            for r in c.execute(
                f'''SELECT
                    pid,external_id,condition,assignment_method,
                    partner_name,partner_role,partner_avatar,partner_intro,opening_message,
                    started,ended,created_at,status,code,mode,model,prompt,prompt_version,
                    consent,consent_version,debrief_version,ethics_reference,
                    min_seconds,min_turns,max_turns,output,temperature,max_tokens
                    FROM sessions WHERE {where_sql} ORDER BY started DESC''',
                params,
            )
        ]
        pids = [row['pid'] for row in sessions]
        if pids:
            placeholders = ','.join('?' for _ in pids)
            turns = [
                dict(r)
                for r in c.execute(
                    f'''SELECT pid,n,request_id,user_text,assistant_text,sent,received,
                        status,error,api_model,usage,api_latency_ms,simulated_delay_ms,total_latency_ms
                        FROM turns WHERE pid IN ({placeholders}) ORDER BY pid,n''',
                    pids,
                )
            ]
        else:
            turns = []

    turns_by_pid: dict[str, list[dict]] = {}
    ok_count_by_pid: dict[str, int] = {}
    for turn in turns:
        turns_by_pid.setdefault(turn['pid'], []).append(turn)
        if turn['status'] == 'ok':
            ok_count_by_pid[turn['pid']] = ok_count_by_pid.get(turn['pid'], 0) + 1

    messages: list[dict] = []
    for session in sessions:
        pid = session['pid']
        session['session_id'] = pid
        session['anonymous_id'] = session['external_id']
        session['completion_code'] = session['code']
        session['duration_seconds'] = round(session['ended'] - session['started'], 2) if session['ended'] else None
        session['successful_turns'] = ok_count_by_pid.get(pid, 0)
        session['turn_count'] = session['successful_turns']
        session['started_utc'] = datetime.fromtimestamp(session['started'], timezone.utc).isoformat()
        session['ended_utc'] = datetime.fromtimestamp(session['ended'], timezone.utc).isoformat() if session['ended'] else None
        created_ts = session['created_at'] or session['started']
        session['created_utc'] = datetime.fromtimestamp(created_ts, timezone.utc).isoformat()

        displayed_partner = f"{session['partner_name']} ({session['partner_role']})" if session['partner_role'] else session['partner_name']
        msg_idx = 0
        if session['opening_message']:
            messages.append({
                'session_id': pid,
                'anonymous_id': session['external_id'],
                'condition': session['condition'],
                'message_index': msg_idx,
                'turn_n': 0,
                'speaker_role': 'assistant',
                'displayed_role': displayed_partner,
                'message_text': session['opening_message'],
                'timestamp': session['started'],
                'timestamp_utc': session['started_utc'],
                'latency_ms': 0,
                'api_latency_ms': 0,
                'simulated_delay_ms': 0,
                'error_status': 'opening',
                'api_model': '',
            })
            msg_idx += 1

        for turn in turns_by_pid.get(pid, []):
            messages.append({
                'session_id': pid,
                'anonymous_id': session['external_id'],
                'condition': session['condition'],
                'message_index': msg_idx,
                'turn_n': turn['n'],
                'speaker_role': 'participant',
                'displayed_role': '参与者',
                'message_text': turn['user_text'],
                'timestamp': turn['sent'],
                'timestamp_utc': datetime.fromtimestamp(turn['sent'], timezone.utc).isoformat(),
                'latency_ms': None,
                'api_latency_ms': None,
                'simulated_delay_ms': None,
                'error_status': 'ok',
                'api_model': '',
            })
            msg_idx += 1

            total_ms = turn['total_latency_ms']
            if total_ms is None and turn['received'] and turn['sent']:
                total_ms = int((turn['received'] - turn['sent']) * 1000)
            messages.append({
                'session_id': pid,
                'anonymous_id': session['external_id'],
                'condition': session['condition'],
                'message_index': msg_idx,
                'turn_n': turn['n'],
                'speaker_role': 'assistant',
                'displayed_role': displayed_partner,
                'message_text': turn['assistant_text'] or '',
                'timestamp': turn['received'] or turn['sent'],
                'timestamp_utc': datetime.fromtimestamp(turn['received'] or turn['sent'], timezone.utc).isoformat(),
                'latency_ms': total_ms,
                'api_latency_ms': turn['api_latency_ms'],
                'simulated_delay_ms': turn['simulated_delay_ms'],
                'error_status': turn['error'] if turn['status'] != 'ok' else 'ok',
                'api_model': turn['api_model'] or '',
            })
            msg_idx += 1

    return sessions, turns, messages


def csv_response(data: list[dict], name: str, fields: list[str]) -> Response:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for row in data:
        safe = {}
        for key in fields:
            value = row.get(key)
            if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
                safe[key] = "'" + value
            else:
                safe[key] = value
        writer.writerow(safe)
    return Response(
        '\ufeff' + buf.getvalue(),
        media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{name}.csv"'},
    )


def format_ts(ts: float | None) -> str:
    if not ts:
        return '—'
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


@app.get('/admin')
def dashboard(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    notice: str = Query(default=''),
    api_test: str = Query(default=''),
    credentials: HTTPBasicCredentials | None = Depends(basic_security),
):
    username = authenticate_admin(request, credentials)
    if not username:
        qs = f'?{request.url.query}' if request.url.query else ''
        return RedirectResponse(f'/admin/login?next=/admin{qs}', status_code=302)

    all_sessions, _, _ = export_data()
    sessions, _, _ = export_data(condition=condition, status=status, date_from=date_from, date_to=date_to, q=q)

    ai_count = sum(1 for x in all_sessions if x['condition'] == 'ai' and x['status'] != 'withdrawn')
    human_count = sum(1 for x in all_sessions if x['condition'] == 'human' and x['status'] != 'withdrawn')
    completed = sum(1 for x in all_sessions if x['status'] == 'completed')
    withdrawn = sum(1 for x in all_sessions if x['status'] == 'withdrawn')

    filter_params = {k: v for k, v in {
        'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q.strip()
    }.items() if v}
    filter_qs = ('?' + urlencode(filter_params)) if filter_params else ''

    rows = []
    for item in sessions:
        condition_label = 'AI 同事' if item['condition'] == 'ai' else '人类同事'
        rows.append(
            '<tr>'
            f'<td><a href="/admin/session/{html.escape(item["pid"])}">{html.escape(item["pid"])}</a></td>'
            f'<td>{html.escape(item["external_id"] or "—")}</td>'
            f'<td>{condition_label}</td>'
            f'<td>{html.escape(item["partner_name"])}</td>'
            f'<td>{html.escape(item["status"])}</td>'
            f'<td>{item["successful_turns"]}</td>'
            f'<td>{format_ts(item["started"])}</td>'
            f'<td>{html.escape(item["code"] or "—")}</td>'
            '</tr>'
        )
    body_rows = ''.join(rows) or '<tr><td colspan="8">暂无符合条件的参与者记录</td></tr>'

    with db() as c:
        logs = c.execute('SELECT ts, ip, username, action, status, detail FROM admin_audit_logs ORDER BY id DESC LIMIT 10').fetchall()
        ov = get_runtime_overrides(c)
    cur_ai = partner_for('ai', ov)
    cur_human = partner_for('human', ov)
    cur_typing_on = (ov['human_typing_enabled'] == '1') if 'human_typing_enabled' in ov else HUMAN_TYPING_ENABLED
    cur_base_sec = ov.get('human_typing_base_sec', str(HUMAN_TYPING_BASE_SEC))
    cur_cps = ov.get('human_typing_chars_per_sec', str(HUMAN_TYPING_CHARS_PER_SEC))
    cur_min_sec = ov.get('human_typing_min_sec', str(HUMAN_TYPING_MIN_SEC))
    cur_max_sec = ov.get('human_typing_max_sec', str(HUMAN_TYPING_MAX_SEC))

    banner_html = ''
    if notice == 'settings_saved':
        banner_html += '<p class="notice-ok">角色资料与打字速度配置已保存，将立即对新会话生效。</p>'
    if api_test:
        cls = 'notice-ok' if api_test.startswith('OK') else 'notice-err'
        banner_html += f'<p class="{cls}">DeepSeek 连通性检测：{html.escape(api_test)}</p>'

    log_rows = ''.join(
        f'<tr><td>{format_ts(r["ts"])}</td><td>{html.escape(r["ip"] or "")}</td><td>{html.escape(r["username"] or "—")}</td>'
        f'<td>{html.escape(r["action"])}</td><td>{html.escape(r["status"])}</td><td>{html.escape(r["detail"] or "")}</td></tr>'
        for r in logs
    ) or '<tr><td colspan="6">暂无审计日志</td></tr>'

    def opt(val: str, label: str, cur: str) -> str:
        sel = ' selected' if val == cur else ''
        return f'<option value="{html.escape(val)}"{sel}>{html.escape(label)}</option>'

    base_origin = str(request.base_url).rstrip('/')
    random_link = f'{base_origin}/'
    ai_link = f'{base_origin}/?g={AI_GROUP_TOKEN}'
    human_link = f'{base_origin}/?g={HUMAN_GROUP_TOKEN}'

    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"><title>研究者后台</title><main class="admin-main">
    <header>
      <div><small>当前模式：{html.escape(MODE.upper())} · 模型：{html.escape(MODEL)} · 提示词：{html.escape(PROMPT_VERSION)}</small><h1>研究者后台</h1></div>
      <form class="inline-form" method="post" action="/admin/logout"><span class="muted">当前账号：{html.escape(username)}</span><button type="submit" class="plain">退出登录</button></form>
    </header>
    {banner_html}
    <p>仅授权研究团队可访问。导出文件包含参与者原始文本，请妥善保存在受控位置。</p>
    <div class="admin-stats">
      <div><strong>{len(all_sessions)}</strong><span>全部记录</span></div>
      <div><strong>{completed}</strong><span>已完成</span></div>
      <div><strong>{withdrawn}</strong><span>已退出</span></div>
      <div><strong>{ai_count}</strong><span>AI 同事组</span></div>
      <div><strong>{human_count}</strong><span>人类同事组</span></div>
    </div>

    <h2>实验投放链接（单链接随机 / 双链接分组）</h2>
    <div class="status-box">
      <div><strong>单链接（自动随机分配）：</strong><code>{html.escape(random_link)}</code></div>
      <div><strong>AI 同事专属链接：</strong><code>{html.escape(ai_link)}</code></div>
      <div><strong>人类同事专属链接：</strong><code>{html.escape(human_link)}</code></div>
      <div class="muted">说明：可在链接后附加 <code>&amp;pid=问卷编号</code>（单链接用 <code>?pid=问卷编号</code>）。分组代号可通过环境变量 <code>AI_GROUP_TOKEN</code> / <code>HUMAN_GROUP_TOKEN</code> 自定义，被试端会自动隐藏地址栏分组参数。</div>
    </div>

    <h2>系统状态与模型连通性</h2>
    <div class="status-box">
      <div><strong>DeepSeek API Key：</strong>{html.escape(mask_api_key(KEY))}（仅通过 Railway Variables 配置，不存入数据库）</div>
      <div><strong>接口与模型：</strong>{html.escape(API_BASE)} / {html.escape(MODEL)}（thinking={html.escape(THINKING_MODE)}）</div>
      <form class="inline-form" method="post" action="/admin/test-api"><button type="submit">一键测试 DeepSeek 连通性</button></form>
    </div>

    <h2>角色资料与拟人打字速度热配置（实时生效，无需重部署）</h2>
    <form class="settings-form" method="post" action="/admin/settings">
      <div class="settings-grid">
        <label>人类同事姓名<input name="human_partner_name" value="{html.escape(cur_human['name'])}" maxlength="40" required></label>
        <label>人类同事岗位<input name="human_partner_role" value="{html.escape(cur_human['role'])}" maxlength="60" required></label>
        <label>AI 同事名称<input name="ai_partner_name" value="{html.escape(cur_ai['name'])}" maxlength="40" required></label>
        <label>AI 同事岗位<input name="ai_partner_role" value="{html.escape(cur_ai['role'])}" maxlength="60" required></label>
      </div>
      <label>人类同事角色简介<input name="human_partner_intro" value="{html.escape(cur_human['intro'])}" maxlength="300"></label>
      <label>人类同事开场白<textarea name="human_partner_opening" rows="2" maxlength="400">{html.escape(cur_human['opening'])}</textarea></label>
      <label>AI 同事角色简介<input name="ai_partner_intro" value="{html.escape(cur_ai['intro'])}" maxlength="300"></label>
      <label>AI 同事开场白<textarea name="ai_partner_opening" rows="2" maxlength="400">{html.escape(cur_ai['opening'])}</textarea></label>
      <div class="settings-grid">
        <label>人类同事动态打字延迟<select name="human_typing_enabled">{opt("1", "开启（按字数调速）", "1" if cur_typing_on else "0")}{opt("0", "关闭", "1" if cur_typing_on else "0")}</select></label>
        <label>基础思考秒数<input type="number" step="0.1" min="0" max="15" name="human_typing_base_sec" value="{html.escape(cur_base_sec)}"></label>
        <label>打字速率（字/秒）<input type="number" step="0.5" min="1" max="50" name="human_typing_chars_per_sec" value="{html.escape(cur_cps)}"></label>
        <label>最短 / 最长等待秒数<div class="pair-inputs"><input type="number" step="0.1" min="0" max="30" name="human_typing_min_sec" value="{html.escape(cur_min_sec)}"><input type="number" step="0.5" min="0.5" max="45" name="human_typing_max_sec" value="{html.escape(cur_max_sec)}"></div></label>
      </div>
      <button type="submit">保存热配置</button>
    </form>

    <h2>筛选记录（当前匹配 {len(sessions)} 条）</h2>
    <form class="filter-bar" method="get" action="/admin">
      <label>实验条件<select name="condition">{opt("", "全部", condition)}{opt("ai", "AI 同事", condition)}{opt("human", "人类同事", condition)}</select></label>
      <label>完成状态<select name="status">{opt("", "全部", status)}{opt("completed", "已完成", status)}{opt("active", "进行中", status)}{opt("withdrawn", "已退出", status)}</select></label>
      <label>起始日期 (UTC)<input type="date" name="date_from" value="{html.escape(date_from)}"></label>
      <label>截止日期 (UTC)<input type="date" name="date_to" value="{html.escape(date_to)}"></label>
      <label>编号/完成码搜索<input type="text" name="q" placeholder="P-... / 问卷编号 / EXP-..." value="{html.escape(q)}"></label>
      <div class="filter-actions"><button type="submit">应用筛选</button><a class="button-link secondary" href="/admin">重置</a></div>
    </form>

    <h2>参与者记录</h2>
    <div class="table-wrap"><table><thead><tr><th>会话编号</th><th>匿名问卷编号</th><th>实验条件</th><th>展示身份</th><th>状态</th><th>有效轮数</th><th>开始时间</th><th>完成码</th></tr></thead><tbody>{body_rows}</tbody></table></div>

    <h2>数据导出与数据库备份</h2>
    <div class="export-grid">
      <div>
        <h3>导出当前筛选结果（{len(sessions)} 条会话）</h3>
        <ul>
          <li><a href="/admin/export.xlsx{filter_qs}">下载 Excel (.xlsx：Sessions + Messages + Turns + Meta)</a></li>
          <li><a href="/admin/sessions.csv{filter_qs}">下载会话 CSV (UTF-8 BOM)</a></li>
          <li><a href="/admin/messages.csv{filter_qs}">下载逐条消息 CSV (UTF-8 BOM)</a></li>
          <li><a href="/admin/turns.csv{filter_qs}">下载逐轮对话 CSV (UTF-8 BOM)</a></li>
          <li><a href="/admin/export.json{filter_qs}">下载完整结构化 JSON</a></li>
        </ul>
      </div>
      <div>
        <h3>全量导出与安全备份（{len(all_sessions)} 条会话）</h3>
        <ul>
          <li><a href="/admin/export.xlsx">下载全部 Excel (.xlsx)</a></li>
          <li><a href="/admin/sessions.csv">下载全部会话 CSV</a></li>
          <li><a href="/admin/messages.csv">下载全部逐条消息 CSV</a></li>
          <li><a href="/admin/export.json">下载全部 JSON</a></li>
          <li><a href="/admin/backup.sqlite3">下载 SQLite 数据库完整快照备份 (.sqlite3)</a></li>
        </ul>
      </div>
    </div>

    <h2>最近安全审计日志</h2>
    <div class="table-wrap"><table><thead><tr><th>时间</th><th>IP</th><th>账号</th><th>操作</th><th>状态</th><th>说明</th></tr></thead><tbody>{log_rows}</tbody></table></div>
    <p class="muted">数据库路径：{html.escape(str(DB))}；Railway 上请确保挂载持久化 Volume 至 /app/data。</p>
    </main></html>'''
    return HTMLResponse(page)


@app.post('/admin/settings')
def admin_save_settings(
    request: Request,
    human_partner_name: str = Form(...),
    human_partner_role: str = Form(...),
    human_partner_intro: str = Form(''),
    human_partner_opening: str = Form(''),
    ai_partner_name: str = Form(...),
    ai_partner_role: str = Form(...),
    ai_partner_intro: str = Form(''),
    ai_partner_opening: str = Form(''),
    human_typing_enabled: str = Form('1'),
    human_typing_base_sec: float = Form(1.4),
    human_typing_chars_per_sec: float = Form(7.5),
    human_typing_min_sec: float = Form(1.8),
    human_typing_max_sec: float = Form(12.0),
    username: str = Depends(require_admin_api),
):
    min_s = max(0.0, min(30.0, human_typing_min_sec))
    max_s = max(min_s, min(45.0, human_typing_max_sec))
    updates = {
        'human_partner_name': human_partner_name.strip()[:40],
        'human_partner_role': human_partner_role.strip()[:60],
        'human_partner_intro': human_partner_intro.strip()[:300],
        'human_partner_opening': human_partner_opening.strip()[:400],
        'ai_partner_name': ai_partner_name.strip()[:40],
        'ai_partner_role': ai_partner_role.strip()[:60],
        'ai_partner_intro': ai_partner_intro.strip()[:300],
        'ai_partner_opening': ai_partner_opening.strip()[:400],
        'human_typing_enabled': '1' if human_typing_enabled == '1' else '0',
        'human_typing_base_sec': str(max(0.0, min(15.0, human_typing_base_sec))),
        'human_typing_chars_per_sec': str(max(1.0, min(50.0, human_typing_chars_per_sec))),
        'human_typing_min_sec': str(min_s),
        'human_typing_max_sec': str(max_s),
    }
    now = time.time()
    with db() as c:
        for k, v in updates.items():
            c.execute(
                '''INSERT INTO runtime_settings(key,value,updated) VALUES(?,?,?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated''',
                (k, v, now),
            )
        log_admin_event(c, client_ip(request), username, 'update_settings', 'ok', f"human={updates['human_partner_name']} typing={updates['human_typing_enabled']}")
    return RedirectResponse('/admin?notice=settings_saved', status_code=302)


@app.post('/admin/test-api')
async def admin_test_api(
    request: Request,
    username: str = Depends(require_admin_api),
):
    if not KEY:
        msg = 'FAILED: 未配置 DEEPSEEK_API_KEY（请在 Railway Variables 中添加）'
        with db() as c:
            log_admin_event(c, client_ip(request), username, 'test_api', 'failed', 'missing key')
        return RedirectResponse('/admin?' + urlencode({'api_test': msg}), status_code=302)

    t0 = time.monotonic()
    try:
        test_payload = {
            'model': MODEL,
            'messages': [{'role': 'user', 'content': '请仅回复：连接正常'}],
            'max_tokens': 16,
            'stream': False,
        }
        if THINKING_MODE == 'enabled':
            test_payload['thinking'] = {'type': 'enabled'}
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=8)) as client:
            resp = await client.post(
                f'{API_BASE}/chat/completions',
                headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
                json=test_payload,
            )
            if resp.status_code == 400 and MODEL != 'deepseek-chat' and 'model' in resp.text.lower():
                test_payload['model'] = 'deepseek-chat'
                resp = await client.post(
                    f'{API_BASE}/chat/completions',
                    headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
                    json=test_payload,
                )
        resp.raise_for_status()
        data = resp.json()
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        returned_model = data.get('model', test_payload['model'])
        msg = f'OK（模型：{returned_model}，耗时 {elapsed_ms}ms）'
        status_str = 'ok'
    except httpx.HTTPStatusError as exc:
        body_snippet = re.sub(r'\s+', ' ', (exc.response.text or ''))[:140]
        msg = f'FAILED: HTTP {exc.response.status_code}（{body_snippet or "请检查 API Key、余额或模型名称"}）'
        status_str = 'failed'
    except Exception as exc:
        msg = f'FAILED: {type(exc).__name__}'
        status_str = 'failed'

    with db() as c:
        log_admin_event(c, client_ip(request), username, 'test_api', status_str, msg)
    return RedirectResponse('/admin?' + urlencode({'api_test': msg}), status_code=302)


@app.get('/admin/backup.sqlite3')
def admin_backup_db(
    request: Request,
    username: str = Depends(require_admin_api),
):
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.sqlite3', delete=False) as tmp:
            tmp_path = tmp.name
        src = sqlite3.connect(DB, timeout=20)
        dst = sqlite3.connect(tmp_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        raw = Path(tmp_path).read_bytes()
    finally:
        if tmp_path and Path(tmp_path).exists():
            Path(tmp_path).unlink(missing_ok=True)
    with db() as c:
        log_admin_event(c, client_ip(request), username, 'backup_db', 'ok', f'{len(raw)} bytes')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    return Response(
        raw,
        media_type='application/x-sqlite3',
        headers={'Content-Disposition': f'attachment; filename="study-backup-{stamp}.sqlite3"'},
    )


@app.get('/admin/session/{pid}')
def session_detail(
    pid: str,
    request: Request,
    credentials: HTTPBasicCredentials | None = Depends(basic_security),
):
    username = authenticate_admin(request, credentials)
    if not username:
        return RedirectResponse(f'/admin/login?next=/admin/session/{pid}', status_code=302)
    with db() as c:
        session = c.execute('SELECT * FROM sessions WHERE pid=?', (pid,)).fetchone()
        if session is None or session['mode'] != MODE:
            raise HTTPException(404, '未找到该参与者记录')
        turns = c.execute('SELECT * FROM turns WHERE pid=? ORDER BY n', (pid,)).fetchall()
    condition_label = 'AI 同事' if session['condition'] == 'ai' else '人类同事'
    rows = []
    for turn in turns:
        api_ms = turn['api_latency_ms'] if turn['api_latency_ms'] is not None else '—'
        sim_ms = turn['simulated_delay_ms'] if turn['simulated_delay_ms'] is not None else '—'
        tot_ms = turn['total_latency_ms'] if turn['total_latency_ms'] is not None else '—'
        rows.append(
            '<tr>'
            f'<td>{turn["n"]}</td>'
            f'<td>{html.escape(turn["status"] or "")}</td>'
            f'<td>{html.escape(turn["user_text"] or "")}</td>'
            f'<td>{html.escape(turn["assistant_text"] or "")}</td>'
            f'<td>{format_ts(turn["sent"])}</td>'
            f'<td>{format_ts(turn["received"])}</td>'
            f'<td>总 {tot_ms}ms<br><small>API {api_ms}ms / 模拟 {sim_ms}ms</small></td>'
            '</tr>'
        )
    turn_rows = ''.join(rows) or '<tr><td colspan="7">暂无对话记录</td></tr>'
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <link rel="stylesheet" href="/static/style.css"><title>参与者 {html.escape(pid)}</title><main class="admin-main">
    <p><a href="/admin">← 返回研究者后台</a></p><h1>参与者 {html.escape(pid)}</h1>
    <table><tbody>
    <tr><th>匿名问卷编号</th><td>{html.escape(session['external_id'] or '—')}</td><th>实验条件</th><td>{condition_label} ({html.escape(session['assignment_method'] or '')})</td></tr>
    <tr><th>展示身份</th><td>{html.escape(session['partner_name'] or '')} · {html.escape(session['partner_role'] or '')}</td><th>状态</th><td>{html.escape(session['status'])}</td></tr>
    <tr><th>开始时间</th><td>{format_ts(session['started'])}</td><th>结束时间</th><td>{format_ts(session['ended'])}</td></tr>
    <tr><th>完成码</th><td>{html.escape(session['code'] or '—')}</td><th>模型 / 提示词</th><td>{html.escape(session['model'])} / {html.escape(session['prompt_version'])}</td></tr>
    <tr><th>开场白</th><td colspan="3">{html.escape(session['opening_message'] or '—')}</td></tr>
    <tr><th>最终方案</th><td colspan="3">{html.escape(session['output'] or '—')}</td></tr>
    <tr><th>角色介绍</th><td colspan="3">{html.escape(session['partner_intro'] or '')}</td></tr>
    </tbody></table><h2>完整对话记录</h2><div class="table-wrap"><table><thead><tr><th>轮次</th><th>状态</th><th>参与者输入</th><th>合作伙伴回复</th><th>发送时间</th><th>回复时间</th><th>耗时</th></tr></thead><tbody>{turn_rows}</tbody></table></div>
    </main></html>'''
    return HTMLResponse(page)


SESSION_EXPORT_FIELDS = [
    'session_id', 'pid', 'completion_code', 'code', 'anonymous_id', 'external_id',
    'condition', 'assignment_method', 'partner_name', 'partner_role', 'partner_avatar', 'partner_intro',
    'started', 'started_utc', 'ended', 'ended_utc', 'duration_seconds', 'created_utc',
    'turn_count', 'successful_turns', 'status', 'mode', 'model', 'prompt_version',
    'consent_version', 'debrief_version', 'ethics_reference',
    'min_seconds', 'min_turns', 'max_turns', 'temperature', 'max_tokens', 'output',
]

MESSAGE_EXPORT_FIELDS = [
    'session_id', 'anonymous_id', 'condition', 'message_index', 'turn_n',
    'speaker_role', 'displayed_role', 'message_text', 'timestamp', 'timestamp_utc',
    'latency_ms', 'api_latency_ms', 'simulated_delay_ms', 'error_status', 'api_model',
]

TURN_EXPORT_FIELDS = [
    'pid', 'n', 'request_id', 'user_text', 'assistant_text', 'sent', 'received',
    'status', 'error', 'api_model', 'usage', 'api_latency_ms', 'simulated_delay_ms', 'total_latency_ms',
]


def record_export_audit(request: Request, username: str, fmt: str, filters: dict, count: int):
    with db() as c:
        log_admin_event(
            c,
            client_ip(request),
            username,
            f'export_{fmt}',
            'ok',
            f'sessions={count} filters={json.dumps(filters, ensure_ascii=False)}',
        )


@app.get('/admin/export.json')
def export_json(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    username: str = Depends(require_admin_api),
):
    filters = {'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q}
    sessions, turns, messages = export_data(**filters)
    record_export_audit(request, username, 'json', filters, len(sessions))
    payload = {
        'meta': {
            'exported_at_utc': datetime.now(timezone.utc).isoformat(),
            'mode': MODE,
            'model': MODEL,
            'prompt_version': PROMPT_VERSION,
            'filters': filters,
            'session_count': len(sessions),
            'message_count': len(messages),
        },
        'sessions': sessions,
        'messages': messages,
        'turns': turns,
    }
    return JSONResponse(payload, headers={'Content-Disposition': 'attachment; filename="study.json"'})


@app.get('/admin/sessions.csv')
def session_csv(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    username: str = Depends(require_admin_api),
):
    filters = {'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q}
    sessions, _, _ = export_data(**filters)
    record_export_audit(request, username, 'sessions_csv', filters, len(sessions))
    return csv_response(sessions, 'sessions', SESSION_EXPORT_FIELDS)


@app.get('/admin/messages.csv')
def message_csv(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    username: str = Depends(require_admin_api),
):
    filters = {'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q}
    sessions, _, messages = export_data(**filters)
    record_export_audit(request, username, 'messages_csv', filters, len(sessions))
    return csv_response(messages, 'messages', MESSAGE_EXPORT_FIELDS)


@app.get('/admin/turns.csv')
def turn_csv(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    username: str = Depends(require_admin_api),
):
    filters = {'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q}
    sessions, turns, _ = export_data(**filters)
    record_export_audit(request, username, 'turns_csv', filters, len(sessions))
    return csv_response(turns, 'turns', TURN_EXPORT_FIELDS)


@app.get('/admin/export.xlsx')
def export_xlsx(
    request: Request,
    condition: str = Query(default=''),
    status: str = Query(default=''),
    date_from: str = Query(default=''),
    date_to: str = Query(default=''),
    q: str = Query(default=''),
    username: str = Depends(require_admin_api),
):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise HTTPException(503, 'Excel 导出组件未安装，请使用 CSV 或联系研究者')
    filters = {'condition': condition, 'status': status, 'date_from': date_from, 'date_to': date_to, 'q': q}
    sessions, turns, messages = export_data(**filters)
    record_export_audit(request, username, 'xlsx', filters, len(sessions))

    workbook = Workbook()
    sheet_sessions = workbook.active
    sheet_sessions.title = 'Sessions'
    sheet_messages = workbook.create_sheet('Messages')
    sheet_turns = workbook.create_sheet('Turns')
    sheet_meta = workbook.create_sheet('Export_Info')

    sheets_spec = (
        (sheet_sessions, sessions, SESSION_EXPORT_FIELDS),
        (sheet_messages, messages, MESSAGE_EXPORT_FIELDS),
        (sheet_turns, turns, TURN_EXPORT_FIELDS),
    )
    for sheet, data, fields in sheets_spec:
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

    meta_rows = [
        ('exported_at_utc', datetime.now(timezone.utc).isoformat()),
        ('mode', MODE),
        ('model', MODEL),
        ('prompt_version', PROMPT_VERSION),
        ('filter_condition', condition or 'all'),
        ('filter_status', status or 'all'),
        ('filter_date_from', date_from or 'all'),
        ('filter_date_to', date_to or 'all'),
        ('filter_keyword', q or 'none'),
        ('session_count', len(sessions)),
        ('message_count', len(messages)),
        ('turn_definition', 'One successful participant-message + partner-reply exchange'),
    ]
    sheet_meta.append(['field', 'value'])
    for cell in sheet_meta[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='284D6C')
    for k, v in meta_rows:
        sheet_meta.append([k, v])
    sheet_meta.column_dimensions['A'].width = 24
    sheet_meta.column_dimensions['B'].width = 60

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return Response(
        output.getvalue(),
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename="research-data.xlsx"'},
    )
