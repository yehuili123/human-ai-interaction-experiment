import csv, io, json, os, secrets, sqlite3, time, re, hmac
from pathlib import Path
from contextlib import contextmanager
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import FileResponse, JSONResponse, Response, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field
import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
MODE = os.getenv('MODE', 'demo').lower()
KEY = os.getenv('DEEPSEEK_API_KEY', '')
MODEL = os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')
ADMIN = os.getenv('ADMIN_PASSWORD', 'demo-admin-change-me')
ACCESS = os.getenv('STUDY_ACCESS_CODE', 'demo')
SECURE = os.getenv('SECURE_COOKIE', '0') == '1'
MIN_SECONDS = int(os.getenv('MIN_SECONDS', '240'))
MIN_TURNS = int(os.getenv('MIN_TURNS', '4'))
MAX_TURNS = int(os.getenv('MAX_TURNS', '12'))
MAX_SESSIONS = int(os.getenv('MAX_SESSIONS', '400'))
MAX_CHARS = 500
TEMPERATURE = 0.7
MAX_TOKENS = 200
DB = Path(os.getenv('DB_PATH', str(ROOT / 'data' / 'study.sqlite3')))
DB.parent.mkdir(parents=True, exist_ok=True)
PROMPT = (ROOT / 'system_prompt.txt').read_text(encoding='utf-8').strip()
CONSENT = (ROOT / 'consent.txt').read_text(encoding='utf-8').strip()
GREETING = '你好！我们一起讨论一下这款保温杯的营销方案吧。你有什么初步想法吗？'
if MODE not in ('demo', 'live') or not 0 <= MIN_SECONDS <= 3600 or not 1 <= MIN_TURNS <= MAX_TURNS <= 30 or MAX_SESSIONS < 1:
    raise RuntimeError('Invalid experiment settings')
if MODE == 'live' and ('预测试模板' in CONSENT or not KEY or len(ADMIN) < 16 or ADMIN == 'demo-admin-change-me' or len(ACCESS) < 12 or not SECURE or os.getenv('ETHICS_APPROVED') != 'YES'):
    raise RuntimeError('Live mode requires API key, HTTPS secure cookies, strong passwords and ETHICS_APPROVED=YES after actual approval.')

@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

with db() as c:
    c.executescript('''PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS sessions (
      sid TEXT PRIMARY KEY, pid TEXT UNIQUE NOT NULL, external_id TEXT UNIQUE,
      condition TEXT NOT NULL, started REAL NOT NULL, ended REAL,
      status TEXT NOT NULL DEFAULT 'active', code TEXT UNIQUE,
      pending REAL, mode TEXT NOT NULL, model TEXT NOT NULL, prompt TEXT NOT NULL,
      consent TEXT NOT NULL, min_seconds INTEGER NOT NULL, min_turns INTEGER NOT NULL,
      max_turns INTEGER NOT NULL, output TEXT, temperature REAL NOT NULL, max_tokens INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS turns (
      pid TEXT NOT NULL, n INTEGER NOT NULL, request_id TEXT NOT NULL,
      user_text TEXT NOT NULL, assistant_text TEXT, sent REAL NOT NULL, received REAL,
      status TEXT NOT NULL, error TEXT, api_model TEXT, usage TEXT,
      PRIMARY KEY(pid,n), UNIQUE(pid,request_id));
    ''')

app = FastAPI(title='Research Chat', docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic()

@app.middleware('http')
async def headers(req, call_next):
    # Same-origin requests only for state-changing endpoints. No cross-origin CORS enabled.
    if req.method == 'POST' and req.headers.get('sec-fetch-site') == 'cross-site':
        return JSONResponse({'detail':'跨站请求已拒绝'}, 403)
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
    sid = request.cookies.get('study_session','')
    row = c.execute('SELECT * FROM sessions WHERE sid=?',(sid,)).fetchone()
    if row is None: raise HTTPException(401,'请先进入实验')
    return row

def state(c, s):
    rows = c.execute("SELECT * FROM turns WHERE pid=? AND status='ok' ORDER BY n",(s['pid'],)).fetchall()
    elapsed = max(0, int((s['ended'] or time.time())-s['started']))
    history = [{'role':'assistant','text':GREETING}]
    for t in rows: history.extend([{'role':'user','text':t['user_text']},{'role':'assistant','text':t['assistant_text']}])
    return {'status':s['status'], 'label':'AI互动伙伴' if s['condition']=='ai' else '参与者 A', 'mode':s['mode'],
            'history':history if s['status']!='withdrawn' else [], 'turns':len(rows), 'elapsed':elapsed,
            'min_seconds':s['min_seconds'],'min_turns':s['min_turns'],'max_turns':s['max_turns'],
            'can_finish':s['status']=='active' and elapsed>=s['min_seconds'] and len(rows)>=s['min_turns'] and not s['pending'],
            'code':s['code'] if s['status']=='completed' else None, 'pid':s['pid']}

@app.get('/')
def index(): return FileResponse(ROOT/'index.html', media_type='text/html')

# Keep the existing browser URLs, but serve only the two public assets.
# Never mount the repository root: it contains private research files.
@app.get('/static/app.js')
def javascript(): return FileResponse(ROOT/'app.js', media_type='application/javascript')

@app.get('/static/style.css')
def stylesheet(): return FileResponse(ROOT/'style.css', media_type='text/css')
@app.get('/api/config')
def config(): return {'demo':MODE=='demo','min_seconds':MIN_SECONDS,'min_turns':MIN_TURNS,'max_turns':MAX_TURNS,'consent':CONSENT}
@app.get('/api/state')
def get_state(request: Request):
    with db() as c: return state(c,current(c,request))

@app.post('/api/start')
def start(body: Start, request: Request):
    if not hmac.compare_digest(body.access_code.encode(),ACCESS.encode()): raise HTTPException(403,'进入码不正确')
    if not body.consent: raise HTTPException(400,'请先阅读并确认同意')
    external=body.external_id.strip() or None
    if external and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', external): raise HTTPException(400,'匿名编号格式无效')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        s=c.execute('SELECT * FROM sessions WHERE sid=?',(request.cookies.get('study_session',''),)).fetchone()
        if s is not None: return state(c,s)
        if external and c.execute('SELECT 1 FROM sessions WHERE external_id=?',(external,)).fetchone(): raise HTTPException(409,'该编号已有实验记录，请使用原浏览器或联系研究者')
        if c.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]>=MAX_SESSIONS: raise HTTPException(409,'实验名额已满，请联系研究者')
        sid=secrets.token_urlsafe(32); pid='P-'+secrets.token_hex(8).upper()
        c.execute('''INSERT INTO sessions (sid,pid,external_id,condition,started,mode,model,prompt,consent,min_seconds,min_turns,max_turns,temperature,max_tokens)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (sid,pid,external,secrets.choice(['ai','human']),time.time(),MODE,MODEL,PROMPT,CONSENT,MIN_SECONDS,MIN_TURNS,MAX_TURNS,TEMPERATURE,MAX_TOKENS))
        result=state(c,c.execute('SELECT * FROM sessions WHERE sid=?',(sid,)).fetchone())
    response=JSONResponse(result)
    response.set_cookie('study_session',sid,httponly=True,secure=SECURE,samesite='strict',max_age=86400*7)
    return response

@app.post('/api/chat')
def chat(body: Chat, request: Request):
    msg=body.message.strip()
    if not msg: raise HTTPException(400,'请输入消息')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); s=current(c,request)
        if s['status']!='active' or s['mode']!=MODE: raise HTTPException(409,'实验已结束或环境发生变更')
        pid=s['pid']; now=time.time()
        existing=c.execute('SELECT * FROM turns WHERE pid=? AND request_id=?',(pid,body.request_id)).fetchone()
        if existing and existing['status']=='ok': return state(c,s)
        if s['pending'] and now-s['pending']<90: raise HTTPException(409,'上一条消息正在处理，请稍候')
        if s['pending']:
            c.execute("UPDATE turns SET status='failed',error='expired' WHERE pid=? AND status='pending'",(pid,))
            c.execute('UPDATE sessions SET pending=NULL WHERE pid=?',(pid,))
        rows=c.execute("SELECT * FROM turns WHERE pid=? AND status='ok' ORDER BY n",(pid,)).fetchall()
        if len(rows)>=s['max_turns']: raise HTTPException(409,'已达到互动轮数上限')
        if c.execute('SELECT COUNT(*) FROM turns WHERE pid=?',(pid,)).fetchone()[0]>=s['max_turns']*3: raise HTTPException(409,'请求次数达到上限，请联系研究者')
        if existing: raise HTTPException(409,'该请求已失败，请重新发送')
        n=c.execute('SELECT COALESCE(MAX(n),0)+1 FROM turns WHERE pid=?',(pid,)).fetchone()[0]
        c.execute('INSERT INTO turns(pid,n,request_id,user_text,sent,status) VALUES(?,?,?,?,?,?)',(pid,n,body.request_id,msg,now,'pending'))
        c.execute('UPDATE sessions SET pending=? WHERE pid=?',(now,pid))
        messages=[{'role':'system','content':s['prompt']},{'role':'assistant','content':GREETING}]
        for t in rows: messages.extend([{'role':'user','content':t['user_text']},{'role':'assistant','content':t['assistant_text']}])
        messages.append({'role':'user','content':msg})
    try:
        if MODE=='demo':
            reply=['我们可以先考虑年轻职场人士的通勤需求。你觉得最重要的卖点是什么？','轻便、防漏和保温都值得讨论。你更倾向强调哪一点？','广告语可以简洁一些，例如“轻装通勤，温暖随行”。你有什么建议？','推广方面可以考虑办公室试用和社交平台。你觉得怎样？'][len(rows)%4]
            api_model='demo-canned'; usage={}
        else:
            r=httpx.post('https://api.deepseek.com/chat/completions',headers={'Authorization':'Bearer '+KEY},json={'model':s['model'],'messages':messages,'thinking':{'type':'disabled'},'temperature':s['temperature'],'max_tokens':s['max_tokens'],'stream':False},timeout=httpx.Timeout(45,connect=10))
            r.raise_for_status(); data=r.json(); reply=(data['choices'][0]['message']['content'] or '').strip(); api_model=data.get('model',s['model']); usage=data.get('usage',{})
            if not reply: raise ValueError('empty response')
    except Exception as exc:
        with db() as c:
            c.execute("UPDATE turns SET status='failed',error=? WHERE pid=? AND n=? AND status='pending'",(type(exc).__name__,pid,n))
            c.execute('UPDATE sessions SET pending=NULL WHERE pid=? AND pending=?',(pid,now))
        raise HTTPException(503,'回复暂时失败，本轮未计入有效互动，请重新发送。')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); fresh=current(c,request)
        if fresh['status']!='active' or fresh['pending']!=now: raise HTTPException(409,'实验状态已变更')
        c.execute("UPDATE turns SET assistant_text=?,received=?,status='ok',api_model=?,usage=? WHERE pid=? AND n=?",(reply,time.time(),api_model,json.dumps(usage),pid,n))
        c.execute('UPDATE sessions SET pending=NULL WHERE pid=?',(pid,))
        return state(c,current(c,request))

@app.post('/api/finish')
def finish(body: Finish,request: Request):
    if not body.output.strip(): raise HTTPException(400,'请填写最终方案')
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); s=current(c,request); result=state(c,s)
        if s['status']=='completed': return result
        if not result['can_finish']: raise HTTPException(409,'尚未达到互动要求或仍有消息处理中')
        code='EXP-'+secrets.token_hex(8).upper()
        c.execute("UPDATE sessions SET status='completed',ended=?,code=?,output=? WHERE pid=?",(time.time(),code,body.output.strip(),s['pid']))
        return state(c,current(c,request))

@app.post('/api/withdraw')
def withdraw(request: Request):
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); s=current(c,request)
        if s['status']=='completed': raise HTTPException(409,'已完成，请按知情同意说明联系研究者申请撤回')
        c.execute('DELETE FROM turns WHERE pid=?',(s['pid'],))
        c.execute("UPDATE sessions SET status='withdrawn',ended=?,pending=NULL,output=NULL,external_id=NULL WHERE pid=?",(time.time(),s['pid']))
        return {'status':'withdrawn'}

def admin(credentials: HTTPBasicCredentials=Depends(security)):
    if not (hmac.compare_digest(credentials.username.encode(),b'researcher') and hmac.compare_digest(credentials.password.encode(),ADMIN.encode())):
        raise HTTPException(401,'Unauthorized',headers={'WWW-Authenticate':'Basic'})

@app.get('/admin',dependencies=[Depends(admin)])
def dashboard():
    with db() as c:
        counts=c.execute('SELECT condition,status,COUNT(*) AS n FROM sessions GROUP BY condition,status').fetchall()
    rows=''.join(f'<tr><td>{r["condition"]}</td><td>{r["status"]}</td><td>{r["n"]}</td></tr>' for r in counts)
    return HTMLResponse('<!doctype html><html lang="zh"><meta charset="utf-8"><link rel="stylesheet" href="/static/style.css"><title>研究后台</title><main><h1>研究后台</h1><p>仅研究者访问。导出包含聊天记录，请安全保存。</p><p><a href="/admin/api-check">测试 DeepSeek API 连通性</a></p><table><tr><th>条件</th><th>状态</th><th>人数</th></tr>'+rows+'</table><p><a href="/admin/sessions.csv">下载被试记录 CSV</a></p><p><a href="/admin/turns.csv">下载逐轮记录 CSV</a></p><p><a href="/admin/export.json">下载完整 JSON</a></p></main></html>')

@app.get('/admin/api-check',dependencies=[Depends(admin)])
def deepseek_api_check():
    # One small, researcher-authenticated API request; no participant session is created.
    if not KEY:
        raise HTTPException(503,'未配置 DEEPSEEK_API_KEY。请在 Railway Variables 中检查。')
    try:
        r=httpx.post(
            'https://api.deepseek.com/chat/completions',
            headers={'Authorization':'Bearer '+KEY,'Content-Type':'application/json'},
            json={
                'model':MODEL,
                'messages':[{'role':'user','content':'请只回复：DeepSeek API 连接测试成功。'}],
                'thinking':{'type':'disabled'},
                'max_tokens':32,
                'stream':False,
            },
            timeout=httpx.Timeout(30,connect=10),
        )
        r.raise_for_status()
        data=r.json()
        reply=(data.get('choices') or [{}])[0].get('message',{}).get('content','')
        if not isinstance(reply,str) or not reply.strip():
            raise ValueError('empty response')
        return {
            'ok':True,
            'configured_model':MODEL,
            'returned_model':data.get('model',MODEL),
            'reply':reply.strip()[:300],
            'usage':data.get('usage',{}),
            'note':'仅完成 API 连通性测试；参与者实验仍保持当前 MODE 设置。',
        }
    except httpx.HTTPStatusError as exc:
        status=exc.response.status_code
        if status==401:
            detail='DeepSeek 拒绝了 API Key（HTTP 401）。请检查 Railway 中的 DEEPSEEK_API_KEY。'
        elif status==402:
            detail='DeepSeek 账户余额或付款状态异常（HTTP 402）。请检查 API 账户。'
        elif status==429:
            detail='DeepSeek 请求频率受限（HTTP 429）。请稍后重试。'
        else:
            detail=f'DeepSeek 返回 HTTP {status}。请检查模型名称、账户状态及 API 配置。'
        raise HTTPException(502,detail)
    except httpx.TimeoutException:
        raise HTTPException(504,'DeepSeek API 请求超时，请稍后重试。')
    except (ValueError,KeyError,IndexError,TypeError):
        raise HTTPException(502,'DeepSeek 返回内容为空或格式异常。')
    except httpx.HTTPError:
        raise HTTPException(502,'无法连接 DeepSeek API，请检查服务器网络。')

def export_data():
    with db() as c:
        sessions=[dict(r) for r in c.execute('SELECT pid,external_id,condition,started,ended,status,code,mode,model,prompt,consent,min_seconds,min_turns,max_turns,output,temperature,max_tokens FROM sessions ORDER BY started')]
        turns=[dict(r) for r in c.execute('SELECT * FROM turns ORDER BY pid,n')]
    for s in sessions:
        s['duration_seconds']=round(s['ended']-s['started'],2) if s['ended'] else None
        s['successful_turns']=sum(t['pid']==s['pid'] and t['status']=='ok' for t in turns)
    return sessions,turns

@app.get('/admin/export.json',dependencies=[Depends(admin)])
def export_json():
    a,b=export_data(); return JSONResponse({'sessions':a,'turns':b},headers={'Content-Disposition':'attachment; filename="study.json"'})

def csv_response(data,name,fields):
    buf=io.StringIO(); w=csv.DictWriter(buf,fieldnames=fields); w.writeheader()
    for row in data:
        # prevent spreadsheet formula injection in text fields
        w.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()})
    return Response('\ufeff'+buf.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="{name}.csv"'})
@app.get('/admin/sessions.csv',dependencies=[Depends(admin)])
def session_csv():
    a,_=export_data(); return csv_response(a,'sessions',list(a[0]) if a else ['pid','external_id','condition','started','ended','status','code','mode','model','prompt','consent','min_seconds','min_turns','max_turns','output','temperature','max_tokens','duration_seconds','successful_turns'])
@app.get('/admin/turns.csv',dependencies=[Depends(admin)])
def turn_csv():
    _,b=export_data(); return csv_response(b,'turns',list(b[0]) if b else ['pid','n','request_id','user_text','assistant_text','sent','received','status','error','api_model','usage'])
