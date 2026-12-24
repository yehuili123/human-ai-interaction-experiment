const $ = id => document.getElementById(id);
let s = null, busy = false, baseTime = 0, baseAt = 0, configuration = null, groupToken = '';

async function api(path, body) {
  const response = await fetch('/api/' + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? {} : {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'same-origin'
  });
  let json;
  try { json = await response.json(); } catch { throw Error('网络响应异常，请重试'); }
  if (!response.ok) {
    let msg = `请求失败（HTTP ${response.status}），请稍后重试`;
    if (typeof json.detail === 'string') msg = json.detail;
    else if (response.status >= 500) msg = `服务正在启动或响应异常（HTTP ${response.status}），请稍候几秒再试`;
    else if (response.status === 422) msg = '提交内容格式有误，请检查输入框是否为空或超长';
    const error = Error(msg);
    error.status = response.status;
    throw error;
  }
  return json;
}

function showError(error) {
  $('error').textContent = error?.message || '';
  $('error').hidden = !error;
}

function page(id) {
  for (const section of ['start', 'chat', 'done', 'withdrawn']) $(section).hidden = section !== id;
}

function elapsed() { return baseTime + Math.floor((Date.now() - baseAt) / 1000); }

function controls() {
  if (!s || s.status !== 'active') return;
  const remain = Math.max(0, s.min_seconds - elapsed());
  $('timer').textContent = remain
    ? `最低互动时间剩余 ${Math.floor(remain / 60)}:${String(remain % 60).padStart(2, '0')}`
    : '已达到最低互动时间';
  $('turns').textContent = `有效互动 ${s.turns} / ${s.min_turns} 轮（最多 ${s.max_turns} 轮）`;
  $('send').disabled = busy || s.turns >= s.max_turns || !$('message').value.trim();
  $('finish').disabled = busy || remain > 0 || s.turns < s.min_turns || !$('output').value.trim();
  const partnerName = s.partner?.name || '互动伙伴';
  const busyText = s.condition === 'human' ? `${partnerName} 正在输入……` : `${partnerName} 正在生成回复……`;
  $('hint').textContent = busy
    ? busyText
    : s.turns >= s.max_turns
      ? '已达到互动上限，请在满足最低时间后提交。'
      : '请根据对话内容自然交流，无需发送无意义的消息。';
}

function render(next) {
  s = next;
  baseTime = s.elapsed;
  baseAt = Date.now();
  if (s.status === 'completed') {
    page('done');
    $('code').textContent = s.code;
    const surveyUrl = s.survey_url || configuration?.survey_url || '';
    if (surveyUrl) {
      $('surveyLink').href = surveyUrl;
      $('surveyLink').hidden = false;
    } else {
      $('surveyLink').hidden = true;
    }
    return;
  }
  if (s.status === 'withdrawn') { page('withdrawn'); return; }
  page('chat');
  const partner = s.partner || {};
  $('partner').textContent = partner.name || '互动伙伴';
  $('partnerRole').textContent = partner.role || '';
  $('partnerIntro').textContent = partner.intro || '';
  $('avatar').textContent = partner.avatar === 'bot' ? '🤖' : '👤';
  $('avatar').classList.toggle('human-avatar', partner.avatar === 'person');
  $('avatar').classList.toggle('ai-avatar', partner.avatar === 'bot');
  $('history').replaceChildren();
  for (const message of s.history) {
    const bubble = document.createElement('div');
    bubble.className = 'bubble ' + message.role;
    bubble.textContent = message.text;
    $('history').append(bubble);
  }
  $('history').scrollTop = $('history').scrollHeight;
  controls();
}

async function init() {
  try {
    configuration = await api('config');
    $('consent').textContent = configuration.consent;
    const params = new URLSearchParams(location.search);
    const externalId = params.get('pid');
    if (externalId) $('external').value = externalId;
    groupToken = (params.get('g') || '').trim();
    if (groupToken && history.replaceState) {
      params.delete('g');
      const cleanQuery = params.toString();
      history.replaceState(null, '', location.pathname + (cleanQuery ? '?' + cleanQuery : ''));
    }
    try { render(await api('state')); }
    catch (error) {
      if (error.status === 401) page('start');
      else throw error;
    }
  } catch (error) { showError(error); }
}

$('begin').onclick = async () => {
  showError();
  $('begin').disabled = true;
  try {
    render(await api('start', {
      access_code: $('access').value,
      external_id: $('external').value,
      consent: $('agree').checked,
      group_token: groupToken
    }));
  } catch (error) { showError(error); }
  finally { $('begin').disabled = false; }
};

function appendTypingIndicator(userText) {
  const history = $('history');
  const userBubble = document.createElement('div');
  userBubble.className = 'bubble user pending-user';
  userBubble.textContent = userText;
  history.append(userBubble);

  const typing = document.createElement('div');
  typing.className = 'bubble assistant typing-indicator';
  typing.id = 'typing-indicator';
  const label = document.createElement('span');
  const partnerName = s?.partner?.name || '互动伙伴';
  label.textContent = s?.condition === 'human' ? `${partnerName} 正在输入` : `${partnerName} 正在回复`;
  const dots = document.createElement('span');
  dots.className = 'typing-dots';
  dots.innerHTML = '<i></i><i></i><i></i>';
  typing.append(label, dots);
  history.append(typing);
  history.scrollTop = history.scrollHeight;
}

$('chat-form').onsubmit = async event => {
  event.preventDefault();
  if (busy || !s || s.turns >= s.max_turns) return;
  const message = $('message').value.trim();
  if (!message) return;
  busy = true;
  showError();
  $('message').value = '';
  appendTypingIndicator(message);
  controls();
  try {
    const requestId = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const result = await api('chat', {message, request_id: requestId});
    render(result);
  } catch (error) {
    $('message').value = message;
    showError(error);
    try { render(await api('state')); } catch (_) {}
  } finally {
    busy = false;
    controls();
    if ($('message') && !$('message').disabled) $('message').focus();
  }
};

$('message').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!$('send').disabled) $('chat-form').requestSubmit();
  }
});

$('message').addEventListener('input', controls);
$('output').addEventListener('input', controls);
$('finish').onclick = async () => {
  busy = true;
  controls();
  showError();
  try { render(await api('finish', {output: $('output').value})); }
  catch (error) { showError(error); }
  finally { busy = false; controls(); }
};

if ($('withdraw')) {
  $('withdraw').onclick = async () => {
    if (!confirm('确定退出并删除本环节的聊天记录？')) return;
    try { await api('withdraw', {}); page('withdrawn'); }
    catch (error) { showError(error); }
  };
}

$('copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(s.code);
    $('copyhint').textContent = '已复制。请继续填写后续问卷。';
  } catch {
    $('copyhint').textContent = '请手动选中完成码并复制。';
  }
};

setInterval(controls, 1000);
init();
