# LLM 学习助手（基于大语言模型的个性化学习规划与知识问答系统）

面向个人学习场景的智能学习辅助系统：将用户上传的课程资料（PDF / DOCX / TXT）经文本抽取、分段、向量化后构建知识库，结合检索增强生成（RAG）提供带来源依据的问答，并从资料中抽取知识点与关系生成可浏览、可编辑的知识图谱；后续逐步扩展个性化学习计划、练习与薄弱点分析、学习分析看板。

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
| 知识图谱 | SQLite 存储节点/关系；大模型抽取（OpenAI 兼容接口）或离线规则抽取；SVG 力导向图浏览与编辑 |

## 目录结构

```
llm-learning-assistant/
├── backend/                 # FastAPI 后端
│   ├── app/
│   │   ├── main.py          # 应用入口
│   │   ├── config.py        # 配置（.env）
│   │   ├── loader.py        # PDF/DOCX/TXT 文本抽取
│   │   ├── chunker.py       # 文本分段
│   │   ├── embedding.py     # 向量化（接口 / 模拟）
│   │   ├── llm.py           # 问答生成（接口 / 模拟）
│   │   ├── store.py         # SQLite+numpy 轻量向量库
│   │   ├── graph_store.py   # 知识图谱存储（节点/关系 CRUD）
│   │   ├── graph_extract.py # 知识点与关系抽取（LLM / 规则回退）
│   │   └── routes/          # health / documents / qa / graph
│   ├── requirements.txt
│   ├── .env.example
│   └── run.py               # 启动入口
├── frontend/                # Vue 3 + Vite 前端
│   ├── src/App.vue          # 顶部「对话 / 知识图谱」标签页 + 聊天界面
│   ├── src/components/GraphView.vue  # 知识图谱画布与编辑面板
│   ├── src/api.js
│   ├── vite.config.js
│   └── package.json
└── docs/
```

## 环境要求

- Python 3.12（已通过 DSH 自带 Python 创建项目虚拟环境 `.venv`）
- Node.js 22（含 npm）
- Git

## 首次搭建

> 本项目环境已就绪（`.venv` 与 `node_modules` 均已安装），以下仅供重新搭建或换机器时参考。

```powershell
cd D:\APP\Code\Claude\llm-learning-assistant

# 1) 创建虚拟环境并安装后端依赖（本机无系统 python，用 DSH 自带 python 作底座）
& 'C:\Users\wuyan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe' -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# 2) 安装前端依赖（PowerShell 里用 npm.cmd，规避执行策略）
cd frontend
npm.cmd install
cd ..
```

## 运行（推荐：双击启动脚本）

项目根目录已提供两个启动脚本，**双击即可**（自动使用正确的 python / npm 命令，规避 PowerShell 执行策略与无系统 Python 的问题）：

- `启动后端.cmd` → 启动后端（端口 8000）
- `启动前端.cmd` → 启动前端（端口 5173，已代理 `/api`、`/health` 到后端）

先双击「启动后端」，再双击「启动前端」，然后浏览器打开 http://localhost:5173 ，即可上传课程资料并提问。

### 或手动在终端运行

**启动后端**（端口 8000）：

```powershell
cd D:\APP\Code\Claude\llm-learning-assistant\backend
..\.venv\Scripts\python.exe run.py
```

**启动前端**（端口 5173）：

```powershell
cd D:\APP\Code\Claude\llm-learning-assistant\frontend
npm.cmd run dev
```

> 注意：
> - 本机**没有系统级 `python`**，务必使用项目内的 `.venv\Scripts\python.exe`。
> - 在 PowerShell 里 `npm` 会被解析为 `npm.ps1` 并因「禁止运行脚本」报错，请改用 `npm.cmd`（或直接用上面的 .cmd 启动脚本 / 换成 cmd.exe 终端）。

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
```

- 未填写 `LLM_API_KEY` 或 `LLM_MOCK=true` 时，问答走「模拟回答」；向量化同理走「确定性模拟向量」，便于无接口额度时完成开发与测试。
- `EMBEDDING_API_BASE` 留空时复用 `LLM_API_BASE`；`EMBEDDING_API_KEY` 留空时复用 `LLM_API_KEY`。
- 注意：切换「模拟向量(384 维)」与「接口向量(如 1536 维)」后，请清空 `backend/data/store` 再重新上传，避免新旧维度混用影响检索质量。

> 向量库选型说明：优先尝试了 ChromaDB，但其 1.x 的 Rust SQLite 后端在部分 Windows 环境（含本机受限工作区）下无法打开数据库文件，0.x 又需本机编译 `chroma-hnswlib`。为保证开箱即用，本脚手架改用 SQLite + numpy 的轻量向量存储（零原生依赖、已验证可用）；数据规模增大后可平滑替换为 Chroma 或 FAISS。

## 知识图谱

在页面顶部切换到「知识图谱」标签即可使用：

- **自动抽取**：上传课程资料后，点击「从资料抽取」可选择「全部资料」或某一份资料。系统抽取知识点（名称、分类、描述）及有向关系（包含、属于、组成、基于、依赖、使用、相关等），并合并进现有图谱（重复执行不会产生重复节点/关系）。
  - 配置了真实大模型（`LLM_MOCK=false` 且填写 `LLM_API_KEY`）时：由大模型阅读资料并按 JSON 结构抽取，关系更丰富、更准确；
  - 未配置或接口异常时：自动回退到**离线规则抽取**（识别标题层级、定义句「X 是/指/称为…」、「包含/由…组成」列举项、常见关系动词等），无需任何外部服务即可演示。
- **浏览**：力导向布局自动排布，支持拖拽节点、拖动空白平移、滚轮/按钮缩放、适应窗口；节点大小反映关联数量，颜色区分分类，箭头表示关系方向。
- **查看详情**：点击节点可看描述、来源与所有关联关系，并可直接「向 AI 提问」跳回对话页提问；点击关系可看起止知识点。
- **人工修改**：
  - 「＋ 知识点」新增、编辑弹窗修改名称/分类/描述、删除（会同时删除其关联关系）；
  - 「＋ 关系」新增有向关系（起点、关系名称、终点，关系名称支持自定义）、在关系详情中编辑或删除；
  - 节点详情面板中也可直接删除单条关联关系；
  - 「清空」可清空整张图谱；「重新布局」重新排布。
- 数据持久化在 `backend/data/store/graph.sqlite3`，与向量库 `knowledge.sqlite3` 相互独立。

## API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET | `/` | 服务信息 |
| POST | `/api/documents/upload` | 上传 PDF/DOCX/TXT（multipart 字段 `file`） |
| POST | `/api/qa/ask` | 提问（JSON：`{"question": "..."}`），返回 `answer` 与 `sources` |
| POST | `/api/qa/ask/stream` | 流式提问（SSE：`sources` → `token`… → `done`） |
| GET | `/api/graph` | 获取知识图谱（`nodes`、`edges`）及可用于抽取的 `documents` |
| POST | `/api/graph/extract` | 从资料抽取并合并（JSON：`{"source": null}` 表示全部资料，或指定文件名） |
| DELETE | `/api/graph` | 清空知识图谱 |
| POST | `/api/graph/nodes` | 新增知识点（`name`、`description`、`category`） |
| PUT | `/api/graph/nodes/{id}` | 修改知识点 |
| DELETE | `/api/graph/nodes/{id}` | 删除知识点（级联删除其关系） |
| POST | `/api/graph/edges` | 新增关系（`source_id`、`target_id`、`relation`） |
| PUT | `/api/graph/edges/{id}` | 修改关系 |
| DELETE | `/api/graph/edges/{id}` | 删除关系 |
| GET | `/docs` | Swagger 接口文档 |

## 后续规划（对应课题任务）

1. 用户与学习目标（注册登录、课程/目标/可用时间、学习活动记录）。
2. 资料知识库增强（引用位置标注、关键词+向量混合检索、索引管理）。
3. 智能问答增强（会话历史、证据不足提示、追问）。
4. 个性化学习计划（分阶段计划生成、任务调整、完成标记）。
5. 练习与薄弱点分析（按知识点/难度出题、自动判分、错题与复习建议）。
6. 学习分析与质量控制（图表看板、检索命中率/响应时间测试集）。
