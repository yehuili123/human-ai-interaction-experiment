# Credamo × DeepSeek | 协作沟通实验 V1.2（GitHub / Railway 平铺版）


## GitHub / Railway 快速部署（演示模式）

1. 解压 ZIP。将其中所有文件直接上传到 GitHub 私有仓库根目录（与 Dockerfile 同级），不要上传 ZIP 本身，也不要套一层文件夹。如果已经上传过 V1.0 的平铺文件，直接上传同名文件并提交覆盖即可。Mac 可按 Command + Shift + . 显示隐藏文件，再全选上传。三个隐藏文件是安全配置模板，不含真实密钥；即使浏览器未上传它们，演示构建也不依赖它们，但后续应补齐。绝不上传实际 .env、数据库或聊天记录。
2. Railway 使用现有服务，Settings 的 Root Directory 留空或设为 /，确保使用仓库根目录的 Dockerfile。若之前手动设置了其他 Start Command，请清除，使用 Dockerfile 的默认命令。容器会监听 Railway 注入的 PORT（未设置则 8000）。
3. 在 Variables 中设置 MODE=demo、MIN_SECONDS=0（快速测试）、MIN_TURNS=4、MAX_TURNS=12、SECURE_COOKIE=1，并设置独立强 ADMIN_PASSWORD 和 STUDY_ACCESS_CODE。不要填真实 API Key。确认后 Redeploy。测试完成后把 MIN_SECONDS 恢复为 240 或获批的实验参数。
4. 部署成功后再通过 Settings / Networking 生成 HTTPS 域名（若需手动填写目标端口，使用实际 PORT，未设置时为 8000）。先由研究者测试，不向被试发放。
5. 演示数据库默认位于容器 /app/data/study.sqlite3，重部署可能丢失。正式采集前必须配置 Railway 持久化卷（例如挂载 /app/data），检查容器用户写入权限及重部署后数据仍可读取，或改用团队批准的持久化方案。正式实验须使用独立数据库。

V1.2 保留 V1.1 的实验流程，并新增受研究者 HTTP Basic 保护的 DeepSeek API 连通性测试入口 `/admin/api-check`；该测试不创建参与者会话、不改变 MODE。网页只公开指定的 JS/CSS 文件，不公开仓库目录。真实 API 连通性仍需由部署者使用自己的 API 账户验证。

## 先在自己电脑试运行（不花 API 费用）

需要 Python 3.10+。解压，在终端进入本目录：

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell（替代上一行）
# .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env  # Windows: copy .env.example .env
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000`。演示进入码 `demo`。默认最低4分钟、4轮、最多12轮。为了快速测试，可在 `.env` 把 MIN_SECONDS 改成 0 后重启（使用新匿名编号及浏览器新会话）。后台 `http://127.0.0.1:8000/admin`，用户名 `researcher`，默认密码 `demo-admin-change-me`。演示仅使用预设回复，不是真实AI。正式采集使用新数据库，绝不混用演示数据。

## 正式预测试前的部署

1. 在研究团队控制的服务器上部署本程序，配置持久化私有数据库目录、HTTPS 和访问权限。若收集中国大陆样本，先确认服务商、域名及数据传输合规和手机访问稳定性。可用下方 Dockerfile，但仍需单独配置 HTTPS 反向代理。不要将数据库目录暴露给 Web 服务。
2. 复制 `.env.example` 为 `.env`，仅在服务器私下写入 DeepSeek API Key；不要将密钥发给被试或提交 Git。将 `MODE=live`，`SECURE_COOKIE=1`，设置至少16字符的随机管理密码及至少12字符的随机研究进入码。`DEEPSEEK_MODEL=deepseek-flash`，非思考模式，无联网工具。两组相同提示词、模型、生成参数。设置合适的样本上限和 API 账户消费上限（服务端上限不是账户绝对消费限制）。
3. 真人身份条件涉及研究欺骗。只有伦理审批允许该具体身份操纵、第三方 API 数据处理、退出和事后说明后，才替换 consent.txt 为获批文本，并设置 `ETHICS_APPROVED=YES`。完成 Credamo 末尾 debriefing，告知两组均由模型生成回复、解释必要性、提供退出/撤回及研究者联系渠道。不能用此原型绕过审批。
4. 固定实验配置和提示词，重启服务。使用专门预测试数据库，核验两组标签、聊天质量、延迟、身份可信度、任务难度、量表与完成码匹配。DeepSeek 模型别名可能更新；导出记录实际 API 返回的 model，正式收集期间避免改配置。
5. 建议增加服务器防火墙、反向代理请求限速及 HTTPS 管理端限制（例如研究组 VPN/IP 白名单）。V1 适于小规模预测试，SQLite 单机持久化；并发正式采集前需压测、备份、检查恢复流程。禁止共享管理密码。研究进入码并非逐人访问令牌，若需严格防重复，使用平台匿名编号或后续增加一次性令牌。

### 配置示例（不是实际公网链接）

```ini
MODE=live
DEEPSEEK_API_KEY=在服务器私下填写
DEEPSEEK_MODEL=deepseek-flash
ADMIN_PASSWORD=自行生成随机密码
STUDY_ACCESS_CODE=自行生成随机进入码
SECURE_COOKIE=1
ETHICS_APPROVED=YES
MIN_SECONDS=240
MIN_TURNS=4
MAX_TURNS=12
MAX_SESSIONS=400
DB_PATH=/private/data/study.sqlite3
```

官方 API 文档：https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/ 。本程序用 HTTP POST 调用 `/chat/completions`，完整多轮上下文、`thinking: {type: disabled}`，temperature=0.7，max_tokens=200，不在浏览器调用 API。实际连通性需用你的账号与服务器验证。

## DeepSeek API 连通性测试（不切换正式实验模式）

V1.2 增加研究者专用的 `/admin/api-check`。在 Railway Variables 中配置 `DEEPSEEK_API_KEY` 与 `DEEPSEEK_MODEL=deepseek-flash` 并部署后，保持 `MODE=demo`，访问 `https://你的实验域名/admin/api-check`，使用 HTTP Basic 用户名 `researcher` 和 `ADMIN_PASSWORD` 登录。该入口仅发起一条简短测试请求，不创建参与者会话、不改变随机分组，也不会将 API Key 返回给浏览器。该请求会产生少量 API 用量费用。

当前官方模型 ID 为 `deepseek-flash`；DeepSeek 2026-12-14 更新说明该 ID 指向 V4.1 Flash-1214。正式实验仍须在伦理审批、获批知情同意文本、身份操纵及事后说明完成后，才可将 `MODE` 改为 `live` 并设置 `ETHICS_APPROVED=YES`。不要为了测试 API 而绕过该启动保护。

## Credamo 设置（不依赖特殊嵌入功能）

在知情同意及筛选后新建一页，放外链和进入码（在新标签打开），例如 `https://你的实验域名/`。如平台支持匿名动态变量，将 URL 拼接 `?pid=匿名编号`；不要传真实姓名、手机号等。具体 Credamo 动态变量语法因项目而异，此处未假定。若没有动态参数，不影响完成码匹配。不要在 Credamo 再随机分组，网页后台已等概率随机分配。提示：不要刷新或关闭网页来换组；实验结束复制完成码返回原问卷。设置必答文本题收集 `EXP-` 开头的完成码，随后测量 State Sense of Social Power，呈现新同事情境，测量 Coworker Objectification、Coworker-directed Exploitation，再做操纵检验、人口统计和事后说明。

匿名编号（若可用）应与问卷同源，每位参与者唯一。浏览器 cookie 固定分组，跨浏览器及无编号情形不能完全防止重复。原网页不自动关闭或跳转，避免丢失 Credamo 会话。完成码只在达到服务器端最低时长、有效对话轮数并提交最终方案后生成；未完成者按伦理批准规则处理，不能简单认定为无效或剥夺报酬。

## 研究者后台和数据

`/admin` 需 HTTP Basic 登录，用户名 researcher。正式使用 HTTPS。导出 `sessions.csv`（每人一行）、`turns.csv`（每次请求一行）、`export.json`（原始结构）。用 sessions 的 `code` 与 Credamo 完成码精确匹配；核查重复、缺失和条件样本数；保留流失与失败记录以报告随机化后的样本流程。`condition=ai/human`；成功轮数不含欢迎语；时间为 Unix 秒；`received-sent` 为服务端往返耗时；`mode=demo/live`；`api_model` 记录服务返回模型名，usage 保存 token 统计。CSV 对可能被电子表格执行为公式的字符串加引号前缀，原始文本以 JSON 为准。导出含潜在敏感自由文本，访问权限、保留期限、加密备份和撤回流程由研究者实施。退出功能删除数据库中本环节聊天，但不代表第三方 API 已删除其自身记录。

## 方法学说明

- 两组共用固定欢迎语、相同界面和系统提示词，唯一有意操纵的是互动对象身份说明。随机为 1:1 概率而非强制人数完全相等。没有诱导命令、辱骂或支配。识别的是**被告知与 AI 或真人互动的相对效应**，不是实际人类与 AI 的所有差异。真人可信度需预测试。两组均有真实多轮生成时方可称 live。
- 4分钟与4轮是初步参数，不是既有研究标准。总时长包含等待、离开页面及方案填写，不能解释为纯互动时长；需视研究目的调整。失败请求记录为 failed，不计有效轮数。预注册操纵检验与排除标准，不根据显著性挑选。
- V1 不收集权力感或 DV；这些在 Credamo 实现。任务设计、操纵检验、伦理审批、正式样本量及统计策略尚未确定。
