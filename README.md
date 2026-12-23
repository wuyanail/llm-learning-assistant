# LLM 学习助手（基于大语言模型的个性化学习规划与知识问答系统）

面向个人学习场景的智能学习辅助系统：提供不依赖上传资料的通用 AI 多轮对话，并可将上传的课程资料（PDF / DOCX / PPTX / TXT / Markdown）经文本抽取、分段、向量化后作为可选参考资料增强回答（RAG），同时从资料中抽取知识点与关系生成可浏览、可编辑、可搜索、按自定义分类目录独立管理的知识图谱；每个知识点卡片附带 AI 生成的简约小窗图文讲解（讲解内容硬上限 1000 字）；「题库」页支持上传「题目册 PDF + 对应解析册 PDF」，自动识别章节与题号并一一配对整理为结构化题库（本地规则优先，AI 仅批量整理异常题并缓存，尽量减少调用）；「考试」页支持按课程知识点与难度生成限时模拟卷（半小时/1小时/2小时/3小时，选择题:主观题 = 6:4），自动判分并给出逐题解析；后续逐步扩展个性化学习计划、学习分析看板。

## 技术栈

| 层次 | 选型 |
| --- | --- |
| 后端 | Python 3.12 + FastAPI + Uvicorn |
| 前端 | Vue 3 + Vite + Axios |
| 数据库 | SQLite（关系型，后续可切换） |
| 向量库 | SQLite + numpy（轻量持久化 + 余弦相似度；可替换 Chroma/FAISS） |
| 大模型 | 可配置 OpenAI 兼容接口，未配置时自动回退模拟回答 |
| 向量化 | 可配置 OpenAI 兼容接口，未配置时自动回退确定性模拟向量 |
| 文档解析 | pypdf / python-docx / 纯文本 |
| 知识图谱 | SQLite 存储目录/节点/关系；大模型抽取（OpenAI 兼容接口）或离线规则抽取；SVG 力导向图浏览与编辑 |
| AI 图文讲解 | 大模型按「简约版模型技能规范」生成结构化图文卡（硬上限 1000 字）；离线智能模板回退；SQLite 缓存与签名失效 |
| 模拟考试 | 大模型分批命题（选择+主观）+ 离线模板回退；服务端倒计时；选择题精确判分 + 主观题 AI/关键词评阅；SQLite 持久化试卷、进度与解析 |
| 题目仓库 | pypdf 文本抽取 + 本地规则按部分/章节/题号一一配对；AI 仅批量整理异常题并按内容缓存；SQLite 存来源、题目、选项、答案、解析 |
| 账号与权限 | SQLite 用户/会话（PBKDF2 密码哈希、30 天登录会话、HttpOnly Cookie + Bearer Token）；管理员/普通用户；系统 / 私有 / 共享审核图谱；题目提交审核 |

## 目录结构

```
llm-learning-assistant/
├── backend/                 # FastAPI 后端
│   ├── app/
│   │   ├── main.py          # 应用入口
│   │   ├── config.py        # 配置（.env）
│   │   ├── loader.py        # PDF/DOCX/PPTX/TXT/MD 文本抽取
│   │   ├── graph_merge.py   # 图谱抽取结果目录内去重合并（别名/标点/全半角归一化）
│   │   ├── chunker.py       # 文本分段
│   │   ├── embedding.py     # 向量化（接口 / 模拟）
│   │   ├── llm.py           # 问答生成（接口 / 模拟）
│   │   ├── store.py         # SQLite+numpy 轻量向量库
│   │   ├── graph_store.py   # 知识图谱存储（分类目录/节点/关系 CRUD）
│   │   ├── graph_extract.py # 知识点与关系抽取（LLM / 规则回退）
│   │   ├── auth_store.py    # 账号存储（用户/角色/密码哈希/登录会话）
│   │   ├── auth.py          # 登录认证中间件与 current_user / require_admin
│   │   ├── chat_store.py    # 多聊天会话持久化（按用户保存聊天标题、消息与引用来源）
│   │   ├── usage_store.py   # 平台调用量与成本统计（usage.sqlite3：场景/用户/token/耗时/估算成本）
│   │   ├── redis_cache.py   # 可选 Redis L2 缓存（标准库 RESP 客户端；自动探测/熔断冷却/不可用回退）
│   │   ├── qa_cache_store.py # AI 回答缓存（相似提问复用；SQLite + 可选 Redis L2；历史/资料指纹隔离）
│   │   ├── job_store.py     # 后台任务中心（SQLite 任务状态、线程池执行、中断恢复）
│   │   ├── job_handlers.py  # 后台任务处理器（文档/图谱/题库耗时解析、向量化、AI 整理）
│   │   ├── explainer.py     # AI 简约图文讲解生成（模型技能规范 + 1000 字硬上限）
│   │   ├── explain_store.py # 图文讲解缓存（签名失效判定）
│   │   ├── exam_generator.py# 模拟考试组卷（时长题量规则、AI 分批命题、模板回退）
│   │   ├── exam_grader.py   # 自动判分（选择题精确判分、主观题 AI/关键词评阅）
│   │   ├── exam_store.py    # 考试持久化（试卷/限时/答题进度/成绩解析）
│   │   ├── question_parser.py   # 题目/解析 PDF 本地规则解析（部分/章节/题号/选项/答案/解析）
│   │   ├── question_importer.py # 题库导入管线（配对、统计、AI 仅补异常）
│   │   ├── question_ai.py       # 异常题 AI 批量整理（按题内容缓存）
│   │   ├── question_bank_store.py # 题库 SQLite 存储（来源/题目/AI 缓存/统计）
│   │   └── routes/          # auth / chats / profile / health / documents / qa / graph / explain / exams / question_bank
│   ├── requirements.txt
│   ├── .env.example
│   ├── graph_smoke_test.py  # 图谱/目录/搜索后端测试
│   ├── graph_upload_smoke_test.py # 图谱文件上传（PDF/DOCX/PPTX/TXT/MD）、AI识别、当前目录去重测试
│   ├── explain_smoke_test.py# AI 图文讲解后端测试
│   ├── exam_smoke_test.py   # 模拟考试后端测试（组卷规则/判分/限时）
│   ├── question_bank_smoke_test.py # 题库后端测试（规则解析/上传/缓存/去重/检索）
│   ├── question_images_smoke_test.py # 题库图片附件/手动编辑/带图组卷测试
│   ├── bank_exam_smoke_test.py     # 题库接入模拟考试测试（随机/分类抽题/判分）
│   ├── auth_permission_smoke_test.py # 账号登录/角色权限/共享审核/题目提交审核测试
│   ├── chat_smoke_test.py   # 多聊天会话保存/切换/用户隔离/删除后端测试
│   ├── profile_activity_smoke_test.py # 个人信息热力图：刷题量/打卡天数/连续打卡统计测试
│   ├── qa_general_chat_smoke_test.py # 通用 AI 对话/流式/多轮历史/资料可选增强/引用筛选测试
│   ├── monitoring_smoke_test.py # 平台监控与成本统计：超级管理员权限/聚合/真实调用层记录测试
│   ├── redis_cache_smoke_test.py # Redis 缓存：不可用回退/热启动/题库与 AI 讲解缓存/自动失效测试
│   ├── qa_response_cache_smoke_test.py # AI 回答缓存：跨用户复用/相似问题/历史隔离/流式缓存测试
│   ├── async_upload_jobs_smoke_test.py # 异步上传/解析后台任务：立即返回、并发排队、用户隔离、失败与恢复测试
│   └── run.py               # 启动入口（自动检测端口占用，支持 --restart）
├── frontend/                # Vue 3 + Vite 前端
│   ├── src/App.vue          # ChatGPT 风格左侧导航栏（新对话 / 最近对话列表 / 个人信息 / 账号菜单）+ 全宽内容区 + 聊天界面
│   ├── src/components/GraphView.vue  # 知识图谱画布、搜索、分类目录与 AI 图文讲解小窗
│   ├── src/components/AuthView.vue   # 登录页面（账号由管理员统一创建）
│   ├── src/components/PersonalView.vue # 个人信息：刷题量/打卡天数热力图（近一年日历、统计卡片、着色切换）
│   ├── src/components/AccountView.vue  # 账户管理：账号信息、修改密码、普通管理员注销账号入口
│   ├── src/components/MonitoringView.vue # 超级管理员专属：平台监控与成本统计仪表盘
│   ├── src/components/AdminView.vue  # 管理员：用户管理、题目提交审核、共享图谱审核
│   ├── src/components/QuestionBankView.vue # 题目仓库：管理员上传/编辑、普通用户浏览/答案展开/提交题目
│   ├── src/components/ExamView.vue   # 模拟考试：组卷设置、限时答题、成绩与逐题解析
│   ├── src/api.js
│   ├── vite.config.js
│   └── package.json
├── docs/
│   ├── ai-explainer-skill.md # AI 知识讲解图文生成规范（简约版模型技能要求）
│   └── question-bank-import.md # 题库 PDF 识别与省 AI 策略说明
├── 启动后端.cmd / 重启后端.cmd / 启动前端.cmd / bootstrap_backend.cmd  # Windows 可移植启动脚本（首次运行自动装依赖）
├── start-backend.sh / start-frontend.sh  # Linux / macOS 可移植启动脚本
```

## 环境要求

- Python 3.10+（推荐 3.12；仅首次准备环境时需要联网安装依赖）
- Node.js 20+（含 npm；已验证 Node 22）
- Git（仅拉取/更新仓库时需要）

## 首次搭建

**无需手动搭建**：项目下载/复制到任意目录或主机后，直接运行启动脚本即可，脚本会按脚本自身所在目录（`%~dp0` / `dirname $0`）定位项目，不依赖固定盘符、用户名或当前终端目录。

- 首次运行 `启动后端.cmd`（Windows）或 `bash start-backend.sh`（Linux/macOS 需 `bash start-backend.sh`）：
  1. 若项目内没有 `.venv`，自动用 `py -3` / `python3` / `python` 创建项目内虚拟环境；
  2. 若缺少依赖，自动执行 `.venv\...\python -m pip install -r backend\requirements.txt`；
  3. 若没有 `backend/.env`，自动从 `backend/.env.example` 复制一份（默认模拟模式；要真实 AI 再填写 `LLM_API_KEY` 并设置 `LLM_MOCK=false`）。
- 首次运行 `启动前端.cmd` / `bash start-frontend.sh`：若 `frontend/node_modules` 不存在，自动执行 `npm ci`（没有 lock 文件则 `npm install`）安装依赖；需要 Node.js/npm 在 PATH 中。
- 首次安装依赖需要联网（pip/npm）。之后运行不再重复安装；所有环境（`.venv`、`node_modules`、`backend/.env`、`backend/data`）都保存在项目自己的目录内，整个项目文件夹可直接拷贝到另一台机器使用。
- 如果机器没有安装 Python 或 Node.js，脚本会给出明确错误提示而不是莫名其妙的路径报错；请先安装对应运行时后重新双击/运行脚本。
- 如果 Python 已安装但不在 PATH 中（例如绿色版/自带的 `python.exe`），可先设置环境变量 `PYTHON` 指向解释器完整路径再运行脚本：Windows `set PYTHON=C:\path\to\python.exe`，Linux/macOS `PYTHON=/path/to/python3 bash start-backend.sh`。脚本也会自动尝试 `py -3`、`python`、`%LOCALAPPDATA%\Programs\Python\Python3*` 及本机 DSH 自带 Python 运行时。

## 运行（推荐：双击启动脚本）

项目根目录提供可移植的启动脚本，**双击 / 在项目根目录执行即可**：

- `启动后端.cmd` → 启动后端（端口 8000）；若 8000 上是本项目旧后端，会自动结束旧实例并启动新实例
- `重启后端.cmd` → 重启后端（加载最新代码，等价于 `run.py --restart`）
- `启动前端.cmd` → 启动前端（固定绑定 `127.0.0.1:5173`，已代理 `/api`、`/health` 到后端）
- Linux / macOS：`bash start-backend.sh`、`bash start-frontend.sh`（在任意目录用脚本路径调用均可，如 `bash /path/to/项目/start-backend.sh`）

> 以上脚本均以**脚本所在目录**为项目根目录，不使用本机绝对路径；项目文件夹可放在含空格/中文的任意路径，或整体下载到另一台 Windows/Linux/macOS 主机后通过脚本启动。

先启动「启动后端」，再启动「启动前端」，然后浏览器打开 http://localhost:5173 ，即可登录使用（初始超级管理员 `admin / admin123456`，请登录后修改密码）。首次启动会自动准备环境与依赖，需要联网等待安装完成。

### 或手动在终端运行

**启动后端**（端口 8000）：

```powershell
# 在项目根目录（Windows）
cd backend
..\.venv\Scripts\python.exe run.py
# 若已有本项目旧后端占用 8000，想自动替换重启：
..\.venv\Scripts\python.exe run.py --restart
```

**启动前端**（端口 5173）：

```powershell
# 在项目根目录（Windows）
cd frontend
npm.cmd run dev
```

> `backend/run.py` 会自动定位并切换到自身的 `backend` 目录，因此也可以从任意工作目录运行（例如 `python backend/run.py --port 8001`）。

> 注意：
> - 推荐直接使用上面的启动脚本，它会自动使用项目内的 `.venv` 并避免系统 Python 环境差异；若手动执行，Windows 使用 `.venv\Scripts\python.exe`，Linux/macOS 使用 `.venv/bin/python`。
> - 在 Windows PowerShell 里若 `npm` 被解析为 `npm.ps1` 并因「禁止运行脚本」报错，请改用 `npm.cmd`，或直接用 `.cmd` 启动脚本 / cmd.exe 终端。

### 8000 端口占用处理（已内置）

以前重复双击启动脚本，旧后端仍在运行就会让新进程报「端口被占用 / WinError 10048」。现在后端启动器会自动处理：

- **重复启动**：运行 `run.py` 时若发现 8000 端口上已是本项目后端（通过 `/health` 返回的应用名确认），直接友好提示「已在运行，无需重复启动」并正常退出，不再报错；
- **自动重启**：`启动后端.cmd` / `重启后端.cmd` / `run.py --restart` 会先找到占用端口的本项目旧后端进程并安全结束它，等端口释放后再启动新实例（不会影响其它程序）；
- **被其它程序占用**：不会误杀，只打印占用进程 PID 与处理建议；也可临时指定端口 `python run.py --port 8001`；
- `run.py` 仍默认单进程启动（不启用 reload），避免多进程残留占用端口；需要热重载可设环境变量 `RELOAD=1`。

## 配置大模型与向量化接口

复制 `backend/.env.example` 为 `backend/.env`，按需填写：

```ini
LLM_API_BASE=https://api.openai.com/v1
LLM_API_KEY=sk-xxx
LLM_MODEL=gpt-4o-mini
LLM_MOCK=false

EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL=text-embedding-3-small
EMBEDDING_MOCK=false

# 监控与成本估算（每百万 token 的单价，按服务商价格自行调整）
LLM_INPUT_PRICE_PER_MILLION=2
LLM_OUTPUT_PRICE_PER_MILLION=8
EMBEDDING_PRICE_PER_MILLION=0
COST_CURRENCY=¥
```

- 未填写 `LLM_API_KEY` 或 `LLM_MOCK=true` 时，问答走「模拟回答」；向量化同理走「确定性模拟向量」，便于无接口额度时完成开发与测试。
- `EMBEDDING_API_BASE` 留空时复用 `LLM_API_BASE`；`EMBEDDING_API_KEY` 留空时复用 `LLM_API_KEY`。
- 注意：切换「模拟向量(384 维)」与「接口向量(如 1536 维)」后，请清空 `backend/data/store` 再重新上传，避免新旧维度混用影响检索质量。

> 向量库选型说明：优先尝试了 ChromaDB，但其 1.x 的 Rust SQLite 后端在部分 Windows 环境（含本机受限工作区）下无法打开数据库文件，0.x 又需本机编译 `chroma-hnswlib`。为保证开箱即用，本脚手架改用 SQLite + numpy 的轻量向量存储（零原生依赖、已验证可用）；数据规模增大后可平滑替换为 Chroma 或 FAISS。

## 监控与成本统计（仅最高管理员可见）

平台现在会记录真实的大模型 / 向量化 API 调用元数据到 `backend/data/store/usage.sqlite3`，并在侧栏为**唯一初始超级管理员**显示「监控与成本」页面。**普通管理员与普通用户看不到入口，直接访问 `GET /api/admin/monitoring` 返回 403**。

- **调用计费口径**：每次真实外部 API 请求记 1 次调用（成功的与失败的都计入调用量）；未配置真实接口（`LLM_MOCK=true` 或没有 API Key）时的模拟回答/模拟向量不计入。失败请求只计入调用量和失败数，不产生 Token 与成本。
- **统计场景**：AI 对话（`chat`）、模拟考试组卷（`exam_generate`）、主观题评阅（`exam_grade`）、知识点 AI 讲解（`explain`）、知识图谱抽取（`graph_extract`）、题库 AI 整理（`question_ai`）、向量化（`embedding`）；按发起用户归因（流式对话显式传用户，非流式通过认证上下文绑定）。
- **Token 用量**：非流式读取响应中的 `usage`；流式请求携带 `stream_options.include_usage=true` 读取最终用量分片；供应商未返回 usage 时按字符保守估算并在界面用 `≈` 标记（`estimated`），同时统计估算次数。当前已用真实 DeepSeek 非流式/流式调用验证用量可精确记录。
- **成本估算**：`估算成本 = Prompt Tokens × LLM_INPUT_PRICE_PER_MILLION / 1,000,000 + Completion Tokens × LLM_OUTPUT_PRICE_PER_MILLION / 1,000,000`；向量化按 `EMBEDDING_PRICE_PER_MILLION` 计。可在 `backend/.env` 设置这些键（示例值 `2 / 8 / 0` 按 DeepSeek `deepseek-flash` 高峰时段、缓存未命中价格给出，**仅为估算示例，非报价**；空闲时段折扣、缓存命中折扣、服务商调价、汇率等未计入，以实际账单为准）。未配置单价（全 0）时页面会提示成本为 0，但仍正常统计调用量/Token/耗时。
- **页面内容**：顶部累计调用量、累计 Token、估算总成本、覆盖用户数；区间切换（近 7 / 30 / 90 天）下的调用量/成功率/Prompt/Completion/平均耗时/成本；**AI 回答缓存板块**（当前区间命中率、命中/未命中/查询次数、精确命中/相似命中/Redis 命中分布、进度条、全部历史命中率与减少外部调用次数）；每日调用量柱状图（蓝色成功、红色失败部分）；按场景/功能统计表（调用量、成功率、Prompt、Completion、Tokens、平均耗时、成本）；调用用户排行；调用类型拆分；最近 50 条调用记录（时间、用户、场景、类型/模型、Tokens、耗时、状态、成本、失败原因悬停）。数据生成时间、刷新按钮、移动端适配。
- **隐私**：只保存调用元数据（时间、用户 ID/用户名、场景、模型、tokens、耗时、成功/失败、错误摘要、成本），**不保存提示词或回答正文**。测试及脚本可验证 `usage_events` 表无正文列。
- **历史数据**：监控从本次功能上线后开始记录，升级前已发生的调用无法追溯/回填；既有聊天、题库、图谱、考试数据不受影响。

## 可选 Redis 缓存（热启动，自动回退 SQLite）

缓存层完全可选，不需要手动切换：

- **自动探测与回退**：后端启动后第一次使用缓存时尝试连接 Redis（默认 `redis://127.0.0.1:6379/0`）。没有 Redis 或连接失败时静默回退现有 SQLite，不报错；失败后在冷却时间（`REDIS_RETRY_COOLDOWN_SECONDS`，默认 15 秒）内直接跳过 Redis 以免拖慢请求，之后自动重试。**如果 Redis 是在后端启动之后才启动的，冷却重试成功后会自动开始使用，无需重启后端**；Redis 停止后也会自动回退。`/health` 返回 `redis_cache` 状态（`enabled`、`available`）。
- **零新增依赖**：`backend/app/redis_cache.py` 使用 Python 标准库 socket 实现最小 RESP 客户端；不安装任何 Python Redis 包也可启用真实 Redis。
- **AI 图文讲解缓存（L2）**：`ExplainStore` 读取讲解时先查 Redis（`llm:<数据目录哈希>:explain:v1:<node_id>`），命中直接返回；未命中回源 SQLite 并自动回填（TTL 默认 6 小时，`REDIS_EXPLAIN_TTL_SECONDS`）。保存新讲解同步写 SQLite + Redis；删除知识点讲解时同步删除 Redis key；原有基于内容签名的过期判断仍保留，知识点修改后仍返回 stale 并重新生成覆盖缓存。
- **题库读取缓存**：缓存 `GET /api/question-bank/stats`、`/sources`、题目列表与题目详情，TTL 默认 300 秒（`REDIS_CACHE_TTL_SECONDS`）。key 为 `llm:<哈希>:qb:v1:<题库版本>:...`；**题库版本由 SQLite 触发器在 questions/sources/question_images/question_submissions 任意增删改时自动加 1**，因此新增/编辑/审核/图片变更/删除来源/导入后旧缓存自动失效，不会读到旧题。普通用户的列表缓存写的是脱敏后的结果（answer 为 null、无解析），不会通过 Redis 泄露答案。key 带数据目录哈希，同一 Redis 供多个项目副本或测试环境使用时不会串数据。
- **配置（可选）**：在 `backend/.env` 可覆盖：

```ini
REDIS_ENABLED=true
REDIS_URL=redis://127.0.0.1:6379/0
REDIS_CONNECT_TIMEOUT_SECONDS=0.35
REDIS_RETRY_COOLDOWN_SECONDS=15
REDIS_CACHE_TTL_SECONDS=300
REDIS_EXPLAIN_TTL_SECONDS=21600
REDIS_KEY_NAMESPACE=llm
```

  - 如果你的本机已安装 Redis（例如 Windows 版 `redis-server.exe`），启动它（默认端口 6379）即可自动生效；项目不写死任何 Redis 程序路径。Windows 版 Redis 可从你本地的 Redis 程序目录启动 `redis-server.exe redis.windows.conf`。
  - Redis 密码/其它数据库可用 `REDIS_URL=redis://:password@127.0.0.1:6379/1`；TLS 用 `rediss://`。
  - 要关闭缓存设 `REDIS_ENABLED=false`。
- **已实测**：无 Python redis 包情况下使用本地真实 `redis-server.exe` 验证——后端先启动时 `available=false` 且接口走 SQLite；启动 Redis 后无需重启后端 `available=true`，题库统计/列表写入带 TTL 的真实 Redis key；停止 Redis 后接口继续 200 并从 SQLite 返回；另有 `redis_cache_smoke_test.py` 验证热启动、AI 讲解缓存、题库缓存命中/普通用户脱敏缓存/写操作自动失效。

## AI 回答缓存（相似提问复用，降低 API 调用量）

对话问答现在带有多层缓存：相同或相似的问题在满足上下文一致条件时，直接返回/流式输出之前成功的大模型回答，**不再调用外部 API**。

- **只缓存真实大模型成功回答**：`LLM_MOCK=true` 或未配置 API Key 时的模拟回答不进入缓存；外部调用异常/中断的回答也不会被缓存。
- **匹配范围（必须全部一致）**：模型名 + 缓存版本 + 规范化提问 + 参考资料指纹 + 对话历史指纹。这样：
  - 无历史对话的提问（例如新对话第一问）**可跨用户共享**：Alice 问“请问，什么是进程？”，Bob 问“进程是什么”会命中同一条缓存；
  - 有历史对话时，历史内容会影响回答，仅相同历史上下文的提问才会命中，**不会把另一段对话的答案串给当前用户**；历史内容只存哈希，不存正文；
  - 上传资料/检索结果不同（参考资料指纹变化）时不会复用旧答案；
  - 更换模型（`LLM_MODEL`）不会命中旧缓存；改提示词时可递增 `qa_cache_store.CACHE_VERSION` 主动失效。
- **相似度与规范化**：提问会做 NFKC 全半角/大小写统一、去尾部标点、去“请问/请解释一下/麻烦/谢谢/please”等礼貌词、统一“如何/怎么”“为何/为什么”“啥/什么”和“什么是 X / X 是什么意思 → X 是什么”句式；数学符号会被保留（`17+25` 与 `17-25` 不会被当作相同问题）。除规范化后的精确匹配外，还在同一模型/资料/历史范围内做模糊匹配（`difflib`，默认阈值 `0.92`，可配置）；例如末尾多一个“呢”的相近问法可命中。匹配结果会回填到 SQLite 和 Redis 的精确 key，后续更快。
- **存储**：SQLite `backend/data/store/qa_cache.sqlite3` 始终可用；Redis 可用时作为 L2 精确查找缓存（不可用自动走 SQLite）。缓存条目默认 TTL 14 天（`QA_CACHE_TTL_DAYS`）；key 带项目数据目录哈希，多个项目副本/测试不串用。缓存只保存提问文本、规范化 key、回答、实际引用来源和命中信息，不保存历史正文。
- **接口表现**：`POST /api/qa/ask` 返回 `cached: true/false`；`POST /api/qa/ask/stream` 先发 `{"type":"cache","hit":true/false}` 事件，命中时后续 `token` 来自缓存（分 24 字一块），最后照常发 `sources` 与 `done`；前端无需修改即可直接展示。缓存命中不产生外部 API 调用与调用量/成本（监控只统计真实 API 请求）。
- **监控命中率**：每次启用 AI 回答缓存且真实模型可用时的问答查询都会记录一次缓存命中或未命中（按日期累计，不改变外部 API 调用量/成本）。「监控与成本」页面显示所选区间与全部历史的 **AI 缓存命中率 = 命中次数 ÷（命中次数 + 未命中次数）**，同时展示命中/未命中/查询次数以及精确命中、相似命中、Redis 命中分布；模拟回答或关闭 AI 回答缓存时不记录。统计数据在 `backend/data/store/usage.sqlite3` 的 `ai_cache_stats` 表。
- **配置（`backend/.env`）**：
  ```ini
  QA_CACHE_ENABLED=true
  QA_CACHE_TTL_DAYS=14
  QA_CACHE_SIMILARITY_THRESHOLD=0.92
  ```
  设为 `QA_CACHE_ENABLED=false` 可关闭；阈值越高越保守（仅在几乎完全相近时复用）。
- **已验证**：`qa_response_cache_smoke_test.py` 覆盖规范化/相似度、跨用户只调用一次模型、历史不同不复用、相同历史可复用、流式缓存命中、模型/资料/历史隔离；另用真实 Redis + 真实 DeepSeek 验证 Alice 首次提问新增 1 次 API 调用，Bob 等价问法非流式与流式都命中缓存且监控调用量保持不变。

## 异步上传与后台任务

长耗时上传解析已从请求线程迁移到后台任务中心（`backend/app/job_store.py` + `job_handlers.py`），页面不再等待解析完成：

- **异步提交接口（返回 202 + `job_id`）**：
  - `POST /api/documents/upload-async`：`file`；后台执行文本抽取 → 分段 → 向量化 → 写入资料知识库；任务完成结果 `{filename, chunks}`。
  - `POST /api/graph/upload-async`：`file`、`directory_id`、`use_ai`、`add_to_kb`；后台解析 → 可选写入资料知识库 → 抽取/合并知识点与关系；结果含 `directory_id/mode/created_nodes/created_edges/duplicate_nodes/uploaded` 摘要。
  - `POST /api/graph/extract-async`：JSON `{source, directory_id}`；从已有资料后台抽取图谱。
  - `POST /api/question-bank/import-async`（管理员）：`question_pdf`、`solution_pdf`、`title`、`use_ai`；后台解析题目/解析 PDF 对并入库；完成后任务 `result` 含 `duplicate/message/source/report/stats`。
  - 原同步接口 `/api/documents/upload`、`/api/graph/upload`、`/api/graph/extract`、`/api/question-bank/import` 保留，供旧客户端/测试兼容；页面使用异步接口。
- **任务查询**：`GET /api/jobs?kind=&limit=` 返回当前登录用户最近任务（按创建时间倒序，默认 50、最多 100）；`GET /api/jobs/{job_id}` 查询单个任务（只能查自己的任务，其他用户 404）。公共任务字段：`id/kind/kind_label/title/status/status_label/progress/message/result/error/created_at/started_at/finished_at/updated_at`；`status` 为 `queued/running/succeeded/failed`。
- **任务执行与恢复**：`ThreadPoolExecutor(max_workers=JOB_MAX_WORKERS)` 默认 2 并发，其余任务排队；原请求只做文件大小/类型/权限校验和落盘，耗时处理在后台执行，因此可连续选择下一批文件。任务状态存于 `jobs.sqlite3`；后端启动时通过 `get_job_store()` 把上次中断的 `queued/running` 任务标记为 `failed`（「服务重启，后台任务已中断，请重新上传文件」）。任务只对创建用户可见；后台执行仍用 `usage_user_scope` 绑定发起用户，LLM/向量化用量照常归因到用户。
- **前端交互**：
  - 顶部新增「**后台任务**」按钮与任务面板，所有页面共享：显示任务类型、文件名、状态、进度条、错误原因；轮询间隔 1.5 秒。上传后按钮不会再被「解析中」禁用，聊天可继续发送，可切换任意页面或继续选下一批文件。
  - 聊天页资料上传可**一次多选**多个文件、逐份快速提交到队列；系统消息会先显示「已提交后台解析」，任务完成/失败后自动回写「已上传…拆分为 N 个片段」或失败原因。
  - 知识图谱页「上传资料」支持一次多选；提交后立即出现后台任务条，不必等待；任务完成自动刷新当前目录图谱并显示新增知识点/关系摘要（失败任务显示原因）。「从资料抽取」同样改为后台任务。
  - 题目仓库上传题目册+解析册后点击「提交后台识别入库」立即返回，文件选择框清空可继续选择下一批；后台任务面板显示进度，完成时自动刷新题库统计/题目列表并显示导入报告（不会重置当前浏览筛选）；失败显示错误原因。旧页面同步进度提示改为「提交中」。
- **已验证**：`async_upload_jobs_smoke_test.py` 覆盖：提交 202 在 0.02 秒返回、后台慢任务 1.1 秒期间接口/Mock 可继续响应且任务为 running、文档/图谱/图谱抽取/题库导入成功路径、题库失败任务可读错误、普通用户不能调用题库异步导入、跨用户任务 404、重启把中断任务标失败。另在独立临时后端用真实浏览器端到端验证：一次选两份资料上传并立即切到图谱；图谱两份文件后台完成自动刷新出 5 个知识点；题库 1000 题 PDF 对提交后切到对话再回来，任务完成并自动刷新为 1576 题；顶栏任务中心显示 7 个任务；测试不写入真实数据。

## 账号、角色与权限

系统默认开启登录（除 `/health`、登录、当前登录态查询等少数公开接口外，所有 `/api/*` 都需要登录）：

- **首次启动默认管理员是唯一超级管理员**：用户名 `admin`，默认密码 `admin123456`（可通过环境变量 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 修改默认值；首次启动会在 `backend/data/store/auth.sqlite3` 创建管理员；升级时最早的管理员自动标记为超级管理员；**登录后请点击左下角账号区域 →「账户管理」→「修改密码」修改默认密码**）。系统始终只有一个超级管理员（`is_super_admin=1`），其角色不可降级、不可停用、不可注销、不可删除。
- **账号统一由管理员创建（默认关闭公开注册）**：登录页只提供账号登录，不提供注册入口。初始超级管理员可在「管理 → 用户管理」创建新的**管理员**或普通用户账号（用户名 2~24 位，密码至少 6 位）；只有超级管理员能创建管理员账号，普通管理员只能创建普通用户。只有设置 `ALLOW_REGISTRATION=true` 时才会临时开放 `POST /api/auth/register`（默认 403）。
- **管理员账号规则**：管理员账号（含超级管理员）**不可转为普通用户**，也不可通过用户管理停用；管理员可以在「账户管理」页或管理页账号列表中点击「**注销账号**」，输入当前密码确认后账号立即停用、所有登录会话退出且无法再次登录（超级管理员不可注销）。管理员账号只能由**超级管理员删除**（被注销后的管理员也可由超级管理员删除；仍有图谱目录的用户需先处理图谱；同步删除该用户的题目申请记录与聊天记录）。普通管理员不能创建、修改、重置密码或删除其他管理员账号，也不能管理超级管理员。
- **普通用户账号**：可由管理员创建、停用/启用、重置密码或删除；普通用户没有「管理」标签。
- **界面布局（ChatGPT 风格）**：登录后采用「左侧浅色导航栏 + 右侧全宽内容区」布局。侧栏顶部为品牌和「**＋ 新对话**」按钮，中部纵向排列「对话 / 知识图谱 / 题目仓库 / 模拟考试 / 系统管理（仅管理员）」，在对话页还会显示「**最近对话**」聊天列表（每条含自动生成的标题与删除按钮）。底部不再有直接的修改密码/退出按钮，只显示当前账号区域；点击该区域会展开一个小菜单，包含「**个人信息** / **账户管理** / **退出登录**」。账户管理页显示账号信息、用户 ID、账号状态、创建时间、「修改密码」入口，普通管理员另显示「注销账号」入口，超级管理员显示受保护说明。内容区顶栏仅保留当前页面标题、在线状态与「新对话」按钮；桌面端内容区占满浏览器剩余宽度（不再限制为 980/1180px 居中卡片、两侧不再留大块空白）；窗口宽度 ≤ 900px 时侧栏自动收进抽屉，由内容区左上角菜单按钮开合，点击导航或遮罩后自动关闭。
- **个人信息热力图**：点击左下角账号区域 →「个人信息」显示学习热力图。顶部四张统计卡片为「累计刷题」（已提交模拟考试中实际填写答案的题目总数，同一天多场考试累加）、「打卡天数」（有提交试卷记录的日期数；即使提交了空卷也计入打卡日）、「当前连续」（连续打卡天数；今天未打卡但昨天有则仍计到昨天）、「最长连续」。下方是近一年（约 53 周、以周日为第一行）的日历热力图：可在「刷题量」和「打卡天数」间切换着色——刷题量按当天作答题数分为 0/1–2/3–5/6–9/≥10 五档绿色；打卡天数为未打卡（灰）/已打卡（深绿）。悬停任意方格可查看日期、当天刷题量与是否打卡（页面下方同步显示），今天带边框高亮；图上方显示月份，右侧图例说明颜色深浅。数据完全来自现有考试记录（提交/删除试卷后统计自动更新；未提交试卷不计入）；管理员按考试历史权限额外包含升级前遗留记录，普通用户只统计自己的。窄屏时统计卡片两列排列，热力图容器可横向滚动而不导致页面横向溢出。
- **多聊天保存（类比 ChatGPT）**：每个登录用户可保存多个聊天，聊天数据存放在 `backend/data/store/chats.sqlite3`，按用户隔离（其他用户无法查看/追加/删除）。点击「新对话」或顶栏「新对话」开始一段空白聊天；发送第一条消息时自动创建会话并以首条提问自动生成标题（如「请解释一下什么是进程？」），之后每次用户/助手消息及引用来源都会保存；左侧「最近对话」列出历史聊天（最新在前），点击可切换恢复完整消息，hover/当前项可点删除按钮删除一段聊天。刷新页面或退出重新登录后聊天列表与消息仍然保留；删除用户时同步清理其全部聊天记录。
- **可选 Redis 缓存（热启动，自动回退 SQLite）**：默认开启，自动探测 `127.0.0.1:6379`；主机没有安装/没有启动 Redis 时，首次探测失败后按冷却时间（默认 15 秒）跳过 Redis、继续用 SQLite，业务完全不受影响；如果 Redis 之后才启动，下一个冷却周期后会自动接入，无需重启后端（热启动）；Redis 运行中断也会自动回退。健康检查 `GET /health` 的 `redis_cache: {enabled, available}` 可查看当前状态。项目用标准库 socket 实现最小 RESP 客户端，**不需要额外安装 Python redis 包**；支持 `REDIS_URL=redis://[:密码@]host:port/db` 或 `rediss://`。缓存接入 AI 图文讲解与题库读取，详见下方「可选 Redis 缓存」。
- **AI 回答缓存（相似提问复用，降低 API 调用量）**：对话问答会缓存真实大模型成功回答，后续不同用户提出相同/相似问题（统一全半角、大小写、标点、礼貌词、常见同义表达）可直接复用，命中时不调用外部 API；匹配范围必须一致（模型、参考资料指纹、对话历史指纹）；无历史可跨用户共享，有历史时仅相同历史命中，避免串答案。SQLite 持久化 + Redis L2 可选；默认 TTL 14 天，阈值 0.92。详见下方「AI 回答缓存」。
- **异步上传/解析（后台任务，不阻塞操作）**：聊天页上传课程资料、知识图谱页上传资料/从资料抽取、题目仓库上传题目册+解析册 PDF，均改为**先上传文件、立即返回后台任务**；耗时的文本抽取、分段、向量化、AI 识别/抽取、题目配对与 AI 整理在后台线程池执行。用户可以立即继续对话/浏览/切换页面/编辑，或选择下一批文件提交（任务自动排队，默认 `JOB_MAX_WORKERS=2` 并发）。顶栏「后台任务」展示所有页面共享的任务列表、状态、进度、失败原因与历史；任务状态持久化在 `backend/data/store/jobs.sqlite3`，刷新页面后仍可查询最近任务，服务重启中断的排队/运行任务会标为失败并提示重新上传。**原有同步接口保留兼容**（测试/脚本用），页面使用 `/api/*-async` 新接口与 `/api/jobs` 查询。详见下方「异步上传与后台任务」。
- **通用 AI 对话（不再只能检索 PDF）**：对话页已改为正常的通用 AI 助手，可进行日常交流，也可回答计算机、数学、自然科学、人文通识等任何问题，**没有上传资料、资料库为空或资料未提及问题时也会直接由模型用通用知识回答**（不再返回「知识库为空，请先上传课程资料」或「资料不足以回答」）。已上传的资料仍会自动检索并作为**可选参考资料**：与问题相关时模型优先参考并在回答中标注来源编号（如 `[来源1]`）；资料无关或不足时，提示词明确要求忽略资料、直接用通用知识正常回答。多轮对话会把**当前聊天最近最多 12 条历史消息**（仅用户/助手文本，过滤系统提示与失败提示）传给模型，支持连续追问与上下文记忆。界面只显示回答中**真正出现 `[来源N]` 引用**的 PDF 来源；普通对话未引用资料时不再挂着无关资料标签（流式结束时后端会补发筛选后的来源，保存到聊天的 sources 也一致）。未配置 `LLM_API_KEY` 或 `LLM_MOCK=true` 时仍走模拟回答用于测试/无额度环境。
- **平台监控与成本统计（仅最高管理员可见）**：侧栏的「**监控与成本**」导航、对应页面和 `GET /api/admin/monitoring` 接口都**只对唯一初始超级管理员**（`is_super_admin=true`）开放；普通管理员、普通用户看不到入口，直接请求接口返回 403。统计范围是所有**真实外部 API 调用**（未配置真实接口时的模拟回答不计调用量）：AI 对话、模拟考试组卷、主观题评阅、知识点 AI 讲解、知识图谱抽取、题库 AI 整理、向量化；不保存提示词或回答内容，只记录元数据。详见下方「监控与成本统计」。
- **系统知识图谱（所有用户可见）**：升级前已有的所有图谱目录、节点、关系自动迁移为「系统图谱」（`owner_id=''`，`share_status='approved'`），所有登录用户可浏览、搜索、查看 AI 讲解并用于组卷；**仅管理员可修改**（上传/抽取、增删改节点关系、重命名/清空/删除系统目录）。普通用户在系统图谱上看到只读提示，写操作按钮禁用，后端返回 403。
- **用户私有图谱**：普通用户可在知识图谱页左侧「＋」新建自己的目录（自动成为私有图谱，仅自己可见可编辑）；其他用户和管理员均不能通过常规图谱/搜索/组卷接口访问私有目录。每个用户可拥有多个私有图谱。
- **申请共享图谱**：私有图谱创建者在目录项点击 `↗` 提交共享申请（无知识点时不可提交），状态变为「共享审核中」，其他用户仍不可见；管理员在「管理 → 共享图谱审核」查看创建者、节点/关系数量与知识点预览，填写备注后「通过共享」或「驳回」。
  - 通过后状态为「共享图谱」，出现在所有用户目录列表中，其他用户**只读**（可浏览/搜索/查看讲解/组卷，不能编辑、删除或清空）；创建者（及管理员仅对系统图谱）仍可编辑；创建者可随时 `↩` 取消共享恢复私有，或撤回待审核申请；驳回后可重新申请。
- **题库权限**：
  - 管理员：可上传/导入题目 PDF 对、手动新增/编辑题目、管理题目图片、删除来源、查看所有题目答案与解析；
  - 普通用户：可浏览所有题库题目、按题库组卷；**列表接口不返回答案和解析**，题卡显示「答案与解析已隐藏」，点击「查看答案与解析」才调用详情接口按需展示（可再收起）；普通用户没有上传/新增/编辑/图片管理/删除入口，后端对应写接口也仅管理员可用（403）；
  - **用户题目提交**：普通用户可点击「＋ 提交题目」填写科目、章节、题干、A/B/C/D 选项、答案、解析，提交后进入「待审核」，可在「我的提交记录」查看状态和审核备注；管理员在「管理 → 题目审核」查看完整题目/答案/解析，选择通过（自动创建为题库题目，进入公共题库）或驳回；不能重复审核已处理的申请。
  - **清除「需人工核对」标记**：管理员在题卡上对标记为「需人工核对」的题目可点击「✓ 标记已核对」（仅清除人工核对提示，不改题干/选项/答案/解析，也不会把缺内容题目加入可自动判分组卷池）；题库浏览区右上角还有「✓ 全部标为已核对（N）」可一键清除全部待核对标记。题目统计与来源统计会同步更新；普通用户无权清除（403）。
- **考试范围与历史隔离**：组卷配置与出题只使用当前用户可见的图谱（系统 + 自己的 + 已通过共享的）；不能使用他人私有/待审核/被驳回的图谱出题。考试记录归属创建者；普通用户看不到/打不开别人的试卷，管理员仅可访问自己的和升级前遗留的历史试卷。
- **测试/本地演示**：可设置环境变量 `AUTH_REQUIRED=false` 跳过登录（测试中以内置管理员上下文运行）；默认 `AUTH_REQUIRED=true`。

## 知识图谱

在左侧导航栏切换到「知识图谱」即可使用：

- **直接上传文件抽取（知识图谱页内完成）**：点击工具栏「**↑ 上传资料**」可一次选择多个文件，支持 **PDF、Word（.docx）、PPT（.pptx）、TXT、Markdown（.md/.markdown）**：
  - **解析**：PDF 读取文本层；DOCX 读取段落 + 表格 + 页眉页脚；PPTX 逐页读取所有文本框/表格文字；TXT/MD 直接读取；解析后的文本也会同步写入课程资料知识库（可在「对话」页问答或再次「从资料抽取」）；如果写入知识库失败，图谱抽取仍会继续并在结果中提示；
  - **抽取主要知识点**：配置了真实大模型（`LLM_MOCK=false` 且填写 `LLM_API_KEY`）时，AI 专注提炼章节/标题级核心概念、关键方法/技术/工具及重要组成，避免普通修饰词、句子片段和同义词重复输出；未配置或接口异常时自动回退离线规则抽取（标题层级、定义句、列举项、关系动词等）；上传接口支持 `use_ai=false` 强制规则模式；
  - **当前目录不重复**：AI 提示词会附带当前目录已有知识点，要求不要重复输出；合并阶段再做一次稳健去重，规范化大小写、空格、标点、全角/半角及括号别名（如「机器学习（ML）」同时匹配已有「机器学习」），命中已有知识点直接复用已有节点并保留原描述/关系，只新增真正的新概念；重复上传同一资料不会新增重复节点，最多补充缺失关系；
  - 上传完成提示会显示本次新增知识点/关系数量、跳过的当前目录已有知识点数量；不同目录仍相互独立，同一知识点名称可以分别存在于不同目录；
  - 旧版二进制 `.doc` / `.ppt` 不支持解析，接口和页面会提示先在 Office/WPS 中另存为 `.docx` / `.pptx` 再上传；纯图片扫描件无文本层时返回 422 提示；
- **从资料抽取**：已有课程资料后，点击「从资料抽取」可选择「全部资料」或某一份资料。系统抽取知识点（名称、类型、描述）及有向关系（包含、属于、组成、基于、依赖、使用、相关等），并合并进**当前选中的分类目录**（同样使用上述目录内稳健去重，重复执行不会产生重复节点/关系）。
- **浏览**：力导向布局自动排布，支持拖拽节点、拖动空白平移、滚轮/按钮缩放、适应窗口；节点大小反映关联数量，颜色区分类型，箭头表示关系方向。
- **查看详情**：点击节点可看描述、所属目录、来源与所有关联关系，并可直接「向 AI 提问」跳回对话页提问；点击关系可看起止知识点。
- **关键词搜索**：图谱画布左上角的搜索框支持按知识点**名称、描述、类型**进行关键词搜索（空格分隔多个关键词为 AND 语义，不区分大小写），命中的关键词会高亮显示，并在结果中标注所属目录、类型与描述摘要。
  - 搜索范围可选「**当前目录**」（默认，只搜索当前选中目录）或「**全局**」（搜索所有分类目录）；
  - 点击搜索结果会自动选中该知识点；若结果位于其它目录，会自动切换到对应目录并定位高亮该知识点。
- **分类目录（可自定义）**：左侧「分类目录」栏列出所有目录及各自知识点数量，支持「＋」新建、✎ 重命名、× 删除（删除非空目录需确认，会级联删除该目录下的知识点与关系；至少保留一个目录）。不同目录相互独立：
  - 每个知识点属于一个目录，切换目录只会展示该目录自己的知识点与关系图谱；
  - 同一名称的知识点可以分别存在于不同目录，互不影响；
  - 关系只能建立在同一目录内的知识点之间，跨目录不可连边；
  - 抽取、新增知识点、新增关系、清空、重新布局等操作均作用于当前选中的目录；
  - 在知识点的「编辑」弹窗中可修改所属目录（移动知识点）；移动后其原有关联关系会被移除，以保证目录独立性（弹窗中有提示）。
  - 首次升级时旧版图谱会自动迁移到「默认目录」，数据不会丢失。
- **人工修改**：
  - 「＋ 知识点」新增、编辑弹窗修改名称/所属目录/类型/描述、删除（会同时删除其关联关系）；
  - 「＋ 关系」新增有向关系（起点、关系名称、终点，关系名称支持自定义）、在关系详情中编辑或删除；
  - 节点详情面板中也可直接删除单条关联关系；
  - 「清空」可清空当前目录；「重新布局」重新排布。
- **AI 图文讲解小窗**：选中知识点后，右侧详情卡片会附带一个「AI 图文讲解」小窗，由 AI 自动生成对应知识点的**简约图文讲解卡**（首次生成后持久化缓存，再次打开秒开）：
  - **图文形式**：渐变主题封面的知识图卡（大图标、知识点标题、副标题、关键词标签）+ 带彩色小图标的分节正文（默认「是什么 / 怎么理解 / 关联看什么 / 学习提示」等，由 AI 按知识点组织）+ 一句话记忆点；
  - **严格限制讲解内容不超过 1000 字**：小窗顶部实时显示 `已生成字数 / 1000 字`；字数按全部可见文字统计（标题、副标题、关键词、各节小标题与正文、记忆点，含标点），后端在规范化阶段做硬截断，任何情况下都不会超过 1000 字符；模型目标为 350~700 字，宁短勿长；
  - **每个知识点内容范围受限（模型技能要求 · 简约版）**：一个讲解只讲当前一个知识点，不扩展到整章、不堆砌资料原文、不编造资料中没有的事实；最多 4 个小节，每节只讲 1 个核心观点、正文 1~3 句；关键词 2~4 个。完整规范见 [AI 讲解模型技能规范](docs/ai-explainer-skill.md)，运行时也可通过 `GET /api/explain/skill` 查看当前提示词；
  - **真实大模型生成**：配置了接口时按规范输出结构化 JSON（`title / subtitle / keywords / sections[{heading,icon,text}] / takeaway`）；未配置或接口异常时自动回退到**离线智能模板**（同样遵守同一简约规范与 1000 字上限，界面标注生成方式），保证无接口也可用；
  - **自动加载 / 重新生成 / 失效更新**：选中知识点时自动读取缓存或生成；小窗右上角可「↻ 重新生成」；当知识点名称、描述、类型、所属目录或其关联关系发生变化时，旧讲解自动失效并在下次查看时重新生成；删除知识点会同步清理讲解缓存；
  - **持久化**：讲解缓存在 `backend/data/store/explanations.sqlite3`（与图谱、向量库相互独立）。
- 数据持久化在 `backend/data/store/graph.sqlite3`（directories / nodes / edges 三张表），与向量库 `knowledge.sqlite3` 相互独立。

## 题目仓库（题目 PDF + 解析 PDF 上传识别）

点击左侧导航「**题目仓库**」进入题库页。核心目标：把成对的题目册 PDF 与解析册 PDF 自动整理为**结构化、可检索、带答案与解析的题目仓库**，同时**尽量不调用 AI**。

### 1. 上传与识别流程

1. 同时选择两份 PDF：**题目册 PDF**（题干、选项）与**对应解析册 PDF**（答案、解析），可填写来源名称（如 `relax 1000题`）；
2. 后端用 pypdf 抽取两份 PDF 文本层，自动识别：
   - **部分/科目**：如 `第一部分 4081000题ds` → 数据结构、`co` → 计算机组成原理、`os` → 操作系统、`cn` → 计算机网络；
   - **章节**：如 `第 1 章 绪论`、`第 3、4 章 栈、队列、数组、字符串`（每部分章节重新编号）；
   - **连续题号**：按 `部分 + 章节 + 题号` 一一配对题目与解析（自动跳过封面、目录、页眉页脚、答案速对表）；
3. **本地规则优先**拆分每题：
   - 题干 + A-D 四个选项（兼容选项 A/C/B/D 乱序、西里尔形近字母 А/В/С、标签重复如 A/B/B/D、题干中出现 A、B、C、D 枚举等 PDF 版式异常）；
   - 答案字母（单选、多选如 `C、D`、多空如 `①C ②D ③A`）与解析正文；
   - 解析册跨页丢失题号的条目（如新条目直接从 `A。【解析】` 开始）自动按下一题号补回；
4. **AI 只做兜底整理**：仅当某题本地无法拆分（例如选项是图片、PDF 文本层只剩 `A． B． C． D.`）时，才把该题原文与解析按批（每批最多 6 题）交给大模型整理为 `stem / options / answer / explanation`；整理结果**按题目内容哈希缓存**，后续重复导入或删除来源后重导可直接命中缓存，不再调用 AI；
5. **重复上传去重**：同一对 PDF（内容哈希指纹）再次上传时直接复用已有来源，不重新解析、不调用 AI；
6. 入库后可在页面按部分、章节、关键词检索浏览，展开查看解析；显示每题来源（本地解析 / AI 整理 / 手动添加/编辑 / 需人工核对）与答案标注；**分页栏固定在页面（浏览器）底部**，始终可见：包含总题量/当前显示范围/当前页、上一页/下一页、首页/末页/当前页附近页码区间（自动省略号），支持输入页码自定义跳转到 `1~总页数` 范围内的任意页（回车或「跳转」，越界会提示并保持当前页），以及每页显示 **10 / 20 / 50 / 100 题** 切换（切换后回到第 1 页并重新计算总页数）；
7. **题目图片附件（多图）**：题干、选项 A/B/C/D、解析都可以附加图片，每个位置可上传多张（PNG / JPG / WEBP / GIF / BMP，单张 ≤ 8MB，同一位置最多 10 张、单题最多 30 张）：
   - 在题目卡片点击「图片管理」打开弹窗，切换「题干 / 选项 A-D / 解析」分区后一次选择多张图片上传；可查看缩略图、点击放大、单张删除；
   - 解析册对应解析同样支持图片，点击题卡「查看解析」即可看到解析文字与解析图；
   - 图片不可用的位置（如题干只有图、选项全为图、解析只有图）也可正常保存，只要每个应有内容有文字或有图片即视为完整；删除全部图片且无文字时会自动重新标记为「需人工核对」；
   - 图片文件保存在 `backend/data/uploads/question_bank/images/`，引用记录在题库数据库的 `question_images` 表中；`GET /api/question-bank/images/{id}` 提供图片读取；删除题库来源时会同步清理题目图片文件；
8. **手动新增 / 编辑题目**：题目浏览区右上角「＋ 新增题目」可手动录入一道题（科目分类、章节编号/名称、题干、A-D 选项文字、答案、解析）；文字选项或解析可以先留空，保存后会自动打开图片管理弹窗供补充对应图片。题卡上的「编辑」可修改已有题目的题干、选项文字、答案与解析；图片通过「图片管理」独立维护。手动题目标记为「手动添加/编辑」，与 PDF 识别题目共用同一题库、同一检索与考试组卷体系。

### 2. Relax 1000 题实测导入结果

当前目录的 `27relax1000题题目册_10月勘误版.pdf`（252 页）与 `27relax1000题解析册_10月勘误版.pdf`（312 页）已实际导入题库：

| 项目 | 结果 |
| --- | --- |
| 题库总题量 | **1576 题**（与题目册题量一致） |
| 题目/解析一一配对 | **1576 / 1576**（0 未匹配） |
| 章节 | 24 章 / 4 个部分 |
| 各部分题量 | 数据结构 411、计算机组成原理 373、操作系统 417、计算机网络 375 |
| 本地规则解析 | **1573 题**（零 AI 调用完成） |
| AI 批量整理 | **3 题**（均为图片选项题） |
| 实际 AI 调用 | **1 次**（3 题合并为 1 批） |
| 需人工核对 | **1 题**（操作系统第 2 章第 74 题：解析册原文无详细解析，答案 C 已保留） |
| 识别耗时 | 约 17~22 秒（含真实 AI 批处理与写库） |

> 说明：pypdf 对 PDF 文本层中特殊数学字体的公式可能提取为 `?` 等近似字符；题目册中 3 道图片选项题由 AI 依据解析整理为「见原题图示（A/B/C/D）」并保留答案字母与原解析，其余题目均保留原资料文字。题库保存了每题的原始题目/解析文本，后续可继续用于「模拟考试」组卷。

### 3. 持久化

- 数据库：`backend/data/store/question_bank.sqlite3`
  - `sources`：来源试卷（标题、两份 PDF 文件名/哈希、题目数量、本地/AI 数量、AI 调用次数、缓存命中次数、解析报告）；
  - `questions`：结构化题目（部分/章节/题号、题干、选项 JSON、答案、解析、原始题目/解析文本、来源 `local/ai`、是否需人工核对）；
  - `ai_cache`：异常题 AI 整理缓存（内容哈希 → 整理结果）；
- 上传文件副本：`backend/data/uploads/question_bank/`（原始 PDF 不会被修改或删除；删除题库来源只删除本项目保存的副本与对应题目）。

完整解析规则与省 AI 策略见 [题库 PDF 识别与省 AI 策略](docs/question-bank-import.md)。

## 模拟考试

点击左侧导航「**模拟考试**」进入考试页：

### 1. 出题范围（知识图谱 AI 出题 / 题目仓库抽题）

**来自知识图谱（AI 出题）**：

- **用户选择知识点**：在可搜索的知识点清单里手动勾选一个或多个知识点（可跨目录，支持按目录筛选、全选当前筛选），AI 仅围绕所选知识点出题；
- **AI · 当前目录统一出题**：选择某个分类目录（课程）作为范围，由 AI 汇总该目录内全部知识点统一命题；
- **AI · 全局知识点统一出题**：汇总所有目录的知识点，统一生成一套试卷。

**来自题目仓库（复用已导入的题库，选择题不再调用 AI 命题）**：

- **题库 · 随机抽题**：从题目仓库全部可用选择题中随机抽取本卷所需的选择题（例如半小时 6 道、1 小时 12 道），每次组卷随机且同一套卷内不重复；
- **题库 · 按分类抽题**：先选择**分类（科目）**——数据结构 / 计算机组成原理 / 操作系统 / 计算机网络，再可选具体**章节**（留空表示整个科目，如「数据结构 · 第 7 章 查找」或「操作系统 · 第 2 章 进程管理」），系统从所选范围内的题库题目中随机抽取；
- **可用题库池**：只纳入完整可自动判分的四选一单选题（有答案、题干/选项/解析有文字或对应图片、非待核对）；多选/多空题、待核对题与尚无图片补充的 AI 图片题不参与自动判分。手动新增/编辑的图文题目补充完整后会自动进入可用题池。当前 Relax 1000 题入库 1576 道，可用于组卷 **1567 道**（数据结构 404、计组 373、操作系统 416、计网 374）；
- **6:4 配比保持**：题库目前提供选择题，因此题库模式下**选择题从题目仓库抽取**（每题 2 分），**主观题（每题 10 分）由 AI 按同一范围/难度生成**（AI 依据抽中题目的章节、题干与解析要点命题；无接口或异常时模板兜底），总题量、分值与 6:4 配比与上表一致；页面会明确标注「出题方式：题库抽题 + AI 主观题 / AI/模板主观题 / 模板主观题」；
- **题量不足保护**：若所选科目/章节的可用题量少于本卷选择题数量（例如某小章节不足 1 小时卷的 12 题），页面会提示当前可选题量与所需题量并禁用组卷，后端也会返回明确错误，不会重复凑题；题库题目没有单独难度标签，难度选项主要作用于 AI 生成的主观题与评分要求。

### 2. 难度

支持 **简单 / 中等 / 困难** 三档：简单侧重基本概念、定义与核心术语识记；中等侧重理解、辨析与简单应用；困难侧重综合运用、深层辨析与易错边界。知识图谱出题时难度同时作用于题干深度、干扰项迷惑性与主观题评分要求；题目仓库抽题时难度作用于 AI 主观题与评分要求（题库选择题按原始难度随机抽取）。

### 3. 考试时长与题量（选择题 : 主观题 = 6 : 4，按题量）

| 时长 | 总题量 | 选择题（每题 2 分） | 主观题（每题 10 分） | 满分 |
| --- | --- | --- | --- | --- |
| 半小时（30 分钟） | 10 题 | 6 题（12 分） | 4 题（40 分） | 52 分 |
| 1 小时（60 分钟） | 20 题 | 12 题（24 分） | 8 题（80 分） | 104 分 |
| 2 小时（120 分钟） | 30 题 | 18 题（36 分） | 12 题（120 分） | 156 分 |
| 3 小时（180 分钟） | 40 题 | 24 题（48 分） | 16 题（160 分） | 208 分 |

- 四种时长均严格满足 `选择题 : 主观题 = 6 : 4`（6k : 4k，总题量 10k）；组卷由后端按固定规则生成，不依赖模型自行决定数量；
- 每题含对应知识点、题干、分值与解析；选择题 4 个选项、单一正确答案；主观题为简答/辨析/说明类题目，含参考答案、评分要点与解析。

### 4. 限时考试与自动保存

- 生成后先展示试卷须知（范围、难度、时长、题量、分值、规则），点击「开始考试」后倒计时启动且不可暂停；
- 答题界面：左侧单题作答（选择题采用**展开式选项卡片**：A-D 逐项全宽纵向展开，完整显示文字与选项图片，带图选项可点击「放大」全屏查看；主观题文本输入与字数显示），右侧答题卡（已答/未答/当前题高亮、题型统计、上一题/下一题、快速跳题）；
- 题干图片在答题页顶部展示；交卷后的成绩解析页会同时展示题干图、各选项图与解析图片，可点击放大；只含图片的题目会自动以图片内容替代空文字展示；
- 倒计时按服务端截止时间计算，刷新页面或切换标签后回到「考试」页会自动恢复进行中的试卷与已保存进度；
- 时间耗尽自动交卷（并触发自动判分）；也可随时点击「交卷」，交卷前会提示已答/未答题数与剩余时间，确认后不可修改答案；
- 试卷详情接口在交卷前**不返回**正确答案、解析与评分参考。

### 5. 自动判分与解析

- **选择题**：与标准答案精确比对，答对得 2 分、答错/未答 0 分，返回你的答案、正确答案、对错与解析；
- **主观题**：配置了真实大模型时，由大模型按题目、参考答案与评分要点自动评阅（0~10 分，精确到 0.5 分）并给出反馈；未配置或接口异常时回退到**离线关键词评阅**（按评分要点覆盖率与参考答案相近度计分），未作答直接 0 分；
- **解析**：交卷后每道题都给出解析；选择题回顾列出正确答案与选项标注，主观题给出你的作答、自动评阅反馈、参考答案、评分要点与解析；
- 成绩页展示总得分、满分、得分率、选择题得分/正确题数、主观题得分、答题用时、交卷时间与判分方式；支持按「全部 / 选择题 / 主观题 / 只看错题或未满分」筛选回顾；
- 判分方式会如实标注：AI 大模型评阅 / AI + 离线要点混合评阅 / 离线关键词评阅。

### 6. AI 命题与离线回退

- 配置大模型时，按题型分批命题（选择题每批最多 8 题、主观题每批最多 5 题），要求严格依据给定知识点资料、不编造资料外事实，输出结构化 JSON；不足题量时自动补题/重试，保证最终题量与配比精确；
- 未配置大模型或接口异常时，使用**离线智能模板**按同一规则生成完整试卷（同样含选择题解析、主观题参考答案/评分要点/解析），保证无接口也能演示；
- 试卷生成方式在须知、历史与结果页均会标注（AI 大模型出题 / AI 出题 + 模板补题 / 离线智能组卷）。

### 7. 持久化与历史

- 保存在 `backend/data/store/exams.sqlite3`（`exams` 表：试卷题目 JSON、状态 ready/active/submitted、开始与截止时间、答题进度、成绩与解析）；
- 考试页下方「历史试卷」列出所有模拟卷（待开始 / 进行中 / 已交卷及成绩），可继续答题、查看成绩与解析或删除；
- 浏览器 localStorage 仅记录当前进行中的试卷 ID，用于刷新/切换页签后恢复。

## API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查（返回 `status/app/llm_mock/embedding_mock`，以及可选 Redis 状态 `redis_cache: {enabled, available}`） |
| GET | `/` | 服务信息 |
| GET | `/api/auth/me` | 当前登录态（无需登录也可调用）：返回 `authenticated / user / auth_required / allow_registration` |
| POST | `/api/auth/login` | 登录（JSON：`username`、`password`）；返回 `token`（同时写入 `llm_session` HttpOnly Cookie）与 `user` |
| POST | `/api/auth/register` | 公开注册默认**关闭**（返回 403）；账号统一由管理员在 `/api/auth/users` 创建。仅当设置 `ALLOW_REGISTRATION=true` 时允许自行注册普通用户（JSON：`username`、`password`、`display_name`） |
| POST | `/api/auth/logout` | 退出登录并注销当前会话 / 删除 Cookie |
| POST | `/api/auth/change-password` | 修改自己的密码（JSON：`old_password`、`new_password`） |
| POST | `/api/auth/cancel-account` | 非超级管理员账号自行注销（JSON：`password`）；校验密码后停用账号、退出全部会话，之后无法登录；超级管理员不可注销 |
| GET/POST | `/api/auth/users` | 管理员：用户列表（含 `is_super_admin`、`role_label` 超级管理员/管理员/普通用户）/ 创建用户（JSON：`username`、`password`、`display_name`、`role=user\|admin`）；仅超级管理员可创建 `role=admin` |
| PATCH | `/api/auth/users/{id}` | 修改显示名/角色/启停用/重置密码。管理员不可降级为普通用户、不可停用；超级管理员不可降级/停用；普通管理员只能管理普通用户及自己的显示名/密码，不能修改其他管理员 |
| DELETE | `/api/auth/users/{id}` | 超级管理员可删除普通管理员和普通用户；普通管理员只能删除普通用户；超级管理员账号不可删除；不能删除当前登录账号；仍有图谱目录时需先处理；同步删除该用户题目申请记录与聊天记录 |
| GET | `/api/profile/activity` | 当前用户个人信息热力图统计：返回 `today/start_date/end_date`、累计 `total_questions`、`checkin_days`、`current_streak`、`longest_streak`、近一年 `range_questions/range_checkin_days`，以及按周日起排的每一天 `days[{date,weekday,questions,checked_in}]`。数据来自已提交模拟考试：实际作答题数计刷题量，提交日期计打卡；管理员额外包含升级前遗留考试 |
| GET | `/api/admin/monitoring?days=30` | **仅初始超级管理员**（其他角色 403）：平台调用量与成本统计。`days` 1~365（默认 30）控制区间 `range`、`daily`（补零每日调用/成功/失败/tokens/成本）、`scenes`、`types`、`users` 分组；`all_time` 为全部历史累计；`recent` 最近 50 条调用元数据（不含提示词/回答）；`pricing` 返回当前 `.env` 单价与币种及 `configured` 标记；`ai_cache` 返回 `all_time`、`range`（`hits/misses/total/hit_rate/exact_hits/similarity_hits/redis_hits`）与按日补零的 `daily` 缓存命中统计 |
| GET | `/api/chats` | 当前用户的聊天列表（最新在前，含 `id/title/created_at/updated_at/message_count/preview`，不含完整消息） |
| POST | `/api/chats` | 新建聊天会话（JSON：`title` 可省略；省略或空时标题为「新对话」，发送首条用户消息后自动取标题） |
| GET | `/api/chats/{id}` | 获取当前用户某段聊天的完整消息（`messages` 含 `role/content/sources/time`）；非本人或不存在返回 404 |
| POST | `/api/chats/{id}/messages` | 向当前用户的聊天追加消息（JSON：`role=user\|assistant`、`content`、`sources` 可省略）；自动更新标题与更新时间；空内容/非法角色返回 400 |
| DELETE | `/api/chats/{id}` | 删除当前用户的一段聊天（不影响其他聊天）；非本人或不存在返回 404 |
| POST | `/api/documents/upload` | 上传资料入知识库（multipart 字段 `file`）：支持 PDF / DOCX / PPTX / TXT / MD |
| POST | `/api/qa/ask` | 通用 AI 提问（JSON：`{"question": "...", "history": [{"role":"user\|assistant","content":"..."}]}`，`history` 可省略；返回 `answer`、`sources` 与 `cached`；无论是否上传资料都正常回答，`sources` 仅包含回答中实际标注 `[来源N]` 的来源；相似问题命中 AI 回答缓存时 `cached=true` 且不调用外部 API） |
| POST | `/api/qa/ask/stream` | 流式通用 AI 提问（同 `/api/qa/ask` 的 `question` + 可选 `history`；SSE：初始 `sources` → `cache {hit}` → `token`… → 最终 `sources` → `done`）；命中 AI 回答缓存时 `cache.hit=true`，`token` 直接来自缓存，不调用模型 |
| GET | `/api/graph` | 获取当前用户可见的知识图谱；`?directory_id=<id>` 指定分类目录（省略则返回可见的首个目录），响应含 `nodes`、`edges`、`directories`（带 kind/kind_label/is_owner/is_system/share_status/can_edit）、`directory_id`、`directory`、`documents`；私有/待审核目录仅创建者可见，共享图谱审批通过后所有用户可见 |
| GET | `/api/graph/search` | 知识点关键词搜索：`?q=关键词&directory_id=<id>` 仅搜索该目录（需可读）；省略 `directory_id` 则只全局搜索当前用户可见目录，不泄露私有图谱 |
| GET | `/api/graph/directories` | 列出当前用户可见的分类目录（系统 + 自己的 + 已通过共享），含共享状态/所有者/是否可编辑 |
| POST | `/api/graph/directories` | 新建分类目录（JSON：`{"name": "..."}`）；管理员创建「系统图谱」目录，普通用户创建自己的私有图谱目录 |
| PUT | `/api/graph/directories/{id}` | 重命名分类目录（系统目录仅管理员；用户目录仅创建者） |
| DELETE | `/api/graph/directories/{id}` | 删除分类目录（系统目录仅管理员且至少保留一个系统目录；用户目录仅创建者）；非空目录需 `?cascade=true` 级联删除 |
| POST | `/api/graph/directories/{id}/share` | 图谱创建者申请共享自己的私有图谱（需至少 1 个知识点），提交管理员审核 |
| POST | `/api/graph/directories/{id}/unshare` | 图谱创建者撤回共享申请 / 取消共享 / 驳回后撤回为私有 |
| GET | `/api/admin/graph-shares` | 管理员：共享图谱审核列表，`?status=pending\|approved\|rejected\|all`；返回创建者、节点/关系数量与知识点名称预览 |
| POST | `/api/admin/graph-shares/{id}/review` | 管理员：审核共享图谱（JSON：`{"action":"approve"\|"reject","note":"..."}`）；通过后所有用户只读可见 |
| POST | `/api/graph/extract` | 从资料抽取并合并（JSON：`{"source": null, "directory_id": null}`；`source` 为空表示全部资料，`directory_id` 指定目标目录，缺省为首个目录）。响应含 `created_nodes / created_edges / duplicate_nodes / duplicate_node_names / mode` |
| POST | `/api/graph/upload` | 知识图谱页直接上传文件并抽取：multipart `file`（PDF/DOCX/PPTX/TXT/MD），可选 `directory_id`、`use_ai`（默认 true）、`add_to_kb`（默认 true，同时写入课程资料知识库）。返回当前目录图谱 + `created_nodes / created_edges / duplicate_nodes / duplicate_node_names / mode / uploaded{filename,ext,characters,chunks,kb_stored,kb_error}` |
| DELETE | `/api/graph` | 清空图谱；`?directory_id=<id>` 仅清空该目录，省略则清空所有目录内容（保留目录） |
| POST | `/api/graph/nodes` | 新增知识点（`name`、`description`、`category`、`directory_id`） |
| PUT | `/api/graph/nodes/{id}` | 修改知识点（含 `directory_id` 可移动到其它目录，返回 `removed_edges`） |
| DELETE | `/api/graph/nodes/{id}` | 删除知识点（级联删除其关系） |
| POST | `/api/graph/edges` | 新增关系（`source_id`、`target_id`、`relation`；两个节点须在同一目录） |
| PUT | `/api/graph/edges/{id}` | 修改关系 |
| DELETE | `/api/graph/edges/{id}` | 删除关系 |
| GET | `/api/graph/nodes/{id}/explain` | 查询知识点当前的 AI 图文讲解状态：`ready`（可直接展示）/ `stale`（内容已变需重生成）/ `none`；返回 `explanation`、`char_count`、`limit: 1000`、`mode` 等 |
| POST | `/api/graph/nodes/{id}/explain` | 生成或重新生成 AI 简约图文讲解（JSON：`{"regenerate": false}`；`true` 为强制重新生成）。全部可见文字保证 ≤ 1000 字符，返回 `explanation`、`char_count`、`limit`、`mode` |
| GET | `/api/explain/skill` | 查看当前「AI 知识讲解图文生成规范（简约版）」模型技能提示词、字数上限、目标字数与最大小节数 |
| GET | `/api/exams/options` | 考试配置：时长→题量/配比、难度列表、分值规则、**当前用户可见**的分类目录与知识点（供手动选择）；`bank` 字段返回题目仓库可用于组卷的选择题池（总题量及按科目/章节的题量分布） |
| GET | `/api/exams` | 当前用户的考试历史列表（含状态、成绩、得分率、判分方式）；管理员额外可见升级前遗留记录 |
| POST | `/api/exams` | 生成模拟卷；JSON：`{"scope": "manual"\|"directory"\|"global"\|"bank_random"\|"bank_category", "difficulty": "easy"\|"medium"\|"hard", "duration_minutes": 30\|60\|120\|180, ...}`。知识图谱范围用 `directory_id` / `knowledge_point_ids`；题库范围 `bank_category` 用 `bank_part_code`（ds/co/os/cn）与可选 `bank_chapter`（如 ds:7，省略为整科）；`bank_random` 无需额外字段。返回待开始试卷（不含答案/解析） |
| GET | `/api/exams/{id}` | 获取试卷：待开始/进行中返回作答视图（含已保存答案与剩余秒数）；已交卷返回完整成绩、逐题判分与解析 |
| POST | `/api/exams/{id}/start` | 开始考试：进入 active 并设置截止时间；已开始则幂等返回剩余时间 |
| PUT | `/api/exams/{id}/answers` | 自动保存答题进度；JSON：`{"answers": {"q1": "A", "q7": "作答文本"}}`（仅进行中可保存） |
| POST | `/api/exams/{id}/submit` | 交卷并自动判分；JSON：`{"answers": {...}, "auto": false}`（`answers` 可省略则使用已保存进度；超时/`auto=true` 标记为自动交卷）。返回成绩、逐题得分、反馈、参考答案与解析 |
| DELETE | `/api/exams/{id}` | 删除一份历史试卷及其成绩记录 |
| GET | `/api/question-bank/stats` | 题库统计（总题量、本地/AI 整理数量、需人工核对数、来源数、AI 调用/缓存命中总数、部分与章节列表）及来源列表 |
| GET | `/api/question-bank/sources` | 已导入的题库来源试卷列表 |
| GET | `/api/question-bank/questions` | 分页检索题目：`?part_code=ds&chapter=ds:1&search=关键词&source_id=&needs_review=true&page=1&page_size=20`；管理员返回完整答案/解析；**普通用户返回的 `answer=null`、`explanation=""`、`answer_hidden=true`**（答案解析图片隐藏），需点击展开调用详情接口 |
| GET | `/api/question-bank/questions/{id}` | 获取单题详情（登录后按需展开查看答案与解析；含 `images` 图片分组：`stem / option:A-D / explanation`） |
| POST | `/api/question-bank/questions` | 管理员：手动新增题目（JSON：`part_code`、`chapter_key`、`chapter_title`、`stem`、`options[4]`、`answer`、`explanation`）；普通用户调用返回 403，需走题目提交申请 |
| PUT | `/api/question-bank/questions/{id}` | 管理员：编辑已有题目的题干、选项文字、答案、解析（不影响已上传图片） |
| POST | `/api/question-bank/submissions` | 普通用户申请提交题目（JSON：科目/章节/题干/选项/答案/解析）；提交后状态 pending，等待管理员审核 |
| GET | `/api/question-bank/submissions/mine` | 普通用户查看自己提交的题目申请与审核状态/备注 |
| GET | `/api/question-bank/submissions` | 管理员：题目申请列表（`?status=pending\|approved\|rejected`） |
| POST | `/api/question-bank/submissions/{id}/review` | 管理员：审核题目申请（JSON：`{"action":"approve"\|"reject","note":"..."}`）；通过后题目自动进入公共题库，不能重复审核 |
| POST | `/api/question-bank/questions/{id}/review` | 管理员：手动标记题目已核对/待核对（JSON：`{"needs_review": false}` 清除需人工核对；`true` 重新标记）；返回题目与更新后的统计/来源列表 |
| POST | `/api/question-bank/reviews/clear` | 管理员：一键清除全部题目的需人工核对标记；返回 `cleared_count` 与最新统计/来源列表 |
| POST | `/api/question-bank/questions/{id}/images` | 管理员：为题目上传图片附件（multipart：`target` = `stem`/`option:A`-`option:D`/`explanation`，`files` 可多个文件一次多张）；支持 PNG/JPG/WEBP/GIF/BMP、单张≤8MB、每个位置≤10张、单题≤30张 |
| GET | `/api/question-bank/images/{id}` | 读取题目图片附件（inline，可在 img 标签直接引用） |
| DELETE | `/api/question-bank/images/{id}` | 管理员：删除某张题目图片并重新计算题目完整性 |
| POST | `/api/question-bank/import` | 管理员： 上传题库 PDF 对（multipart：`question_pdf`、`solution_pdf`、可选 `title`、`use_ai=true/false`）。本地规则解析并配对，AI 仅批量整理异常题；返回来源、解析报告与最新统计；相同 PDF 对重复上传返回 `duplicate: true` |
| POST | `/api/documents/upload-async` | 异步资料上传（multipart `file`）：校验并落盘后立即返回 `202 {job, job_id, status, message}`；后台解析文本/分段/向量化/写知识库，完成后在任务 `result` 返回 `{filename, chunks}` |
| POST | `/api/graph/upload-async` | 异步图谱上传（multipart `file`、`directory_id`、`use_ai`、`add_to_kb`）：立即返回 202 任务；后台解析、可选写资料库、抽取并合并知识点；`result` 返回 `directory_id/mode/created_nodes/created_edges/duplicate_nodes/uploaded` 摘要 |
| POST | `/api/graph/extract-async` | 异步从资料抽取图谱（JSON：`{source, directory_id}`）；立即返回 202 任务，完成后 `result` 返回合并摘要 |
| POST | `/api/question-bank/import-async` | 管理员：异步题库 PDF 对导入（multipart：`question_pdf`、`solution_pdf`、可选 `title`、`use_ai`）；立即返回 202 任务；完成时 `result` 含 `duplicate/message/source/report/stats` |
| GET | `/api/jobs?kind=&limit=` | 当前登录用户的后台任务列表（最近 50/100 条，按时间倒序）；支持按 `kind` 过滤。只返回自己的任务 |
| GET | `/api/jobs/{job_id}` | 查询单个后台任务状态/进度/结果/错误（只能查自己的任务，否则 404）；`status`: `queued/running/succeeded/failed` |
| DELETE | `/api/question-bank/sources/{id}` | 删除一个题库来源及其题目（不删除用户原始 PDF；AI 缓存保留以便复用） |
| GET | `/docs` | Swagger 接口文档 |

## 后续规划（对应课题任务）

1. 用户与学习目标（注册登录、管理员/用户角色、系统/私有/共享图谱审核、题目提交审核已实现；课程/学习目标/可用时间/学习活动记录待扩展）。
2. 资料知识库增强（引用位置标注、关键词+向量混合检索、索引管理）。
3. 智能问答增强（通用 AI 多轮对话、聊天历史上下文、多聊天保存/切换/删除、资料可选增强与引用筛选已实现；可继续扩展联网搜索、证据冲突提示等）。
4. 个性化学习计划（分阶段计划生成、任务调整、完成标记）。
5. 练习与薄弱点分析增强（模拟考试已实现按知识点/目录/全局与难度限时组卷、6:4 题量配比、自动判分与解析；后续可扩展错题本、薄弱点统计与复习建议）。
6. 学习分析与质量控制（平台调用量/成本监控仪表盘已实现；可继续扩展按模型定价/缓存命中/峰谷折扣、告警与检索命中率测试集）。
