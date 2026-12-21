# LLM 学习助手（基于大语言模型的个性化学习规划与知识问答系统）

面向个人学习场景的智能学习辅助系统：将用户上传的课程资料（PDF / DOCX / TXT）经文本抽取、分段、向量化后构建知识库，结合检索增强生成（RAG）提供带来源依据的问答，并逐步扩展个性化学习计划、练习与薄弱点分析、学习分析看板。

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
│   │   └── routes/          # health / documents / qa
│   ├── requirements.txt
│   ├── .env.example
│   └── run.py               # 启动入口
├── frontend/                # Vue 3 + Vite 前端
│   ├── src/App.vue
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

## API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET | `/` | 服务信息 |
| POST | `/api/documents/upload` | 上传 PDF/DOCX/TXT（multipart 字段 `file`） |
| POST | `/api/qa/ask` | 提问（JSON：`{"question": "..."}`），返回 `answer` 与 `sources` |
| GET | `/docs` | Swagger 接口文档 |

## 后续规划（对应课题任务）

1. 用户与学习目标（注册登录、课程/目标/可用时间、学习活动记录）。
2. 资料知识库增强（引用位置标注、关键词+向量混合检索、索引管理）。
3. 智能问答增强（会话历史、证据不足提示、追问）。
4. 个性化学习计划（分阶段计划生成、任务调整、完成标记）。
5. 练习与薄弱点分析（按知识点/难度出题、自动判分、错题与复习建议）。
6. 学习分析与质量控制（图表看板、检索命中率/响应时间测试集）。
