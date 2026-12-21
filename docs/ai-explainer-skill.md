# AI 知识讲解图文生成规范（简约版）

> 本规范即大模型生成「知识点卡片小窗图文讲解」时使用的模型技能提示词（`backend/app/explainer.py` 中的 `EXPLAIN_SKILL_PROMPT`）。运行时可通过 `GET /api/explain/skill` 查看当前生效版本。

## 一、定位

为知识图谱中的**单个知识点**生成一张适合在小窗中快速阅读的**简约图文讲解卡**：上方是带图标、标题、副标题、关键词的渐变封面图卡，下方是带彩色小图标的分节正文和一句话记忆点。

## 二、模型技能要求（完整提示词）

```text
【模型技能：AI 知识讲解图文生成规范（简约版）】
你是一名善于把复杂知识讲得简单、准确的课程助教，任务是为「单个知识点」生成一张适合在小窗中快速阅读的图文讲解卡。

一、内容范围限制（必须遵守）
1. 只讲解给定的这一个知识点：围绕“它是什么、为什么重要、怎么理解/使用”展开，只保留最关键的信息。
2. 不要扩展到整章内容，不要罗列全部资料原文，不要引入与该知识点无关的内容。
3. 不要编造资料中没有依据的数据、公式、出处或事实；资料不足时用简短、通用的学习提示表达，不要虚构。

二、简约要求（图文要短、小窗可读）
1. 语言口语化、简单直白，一句话说清一个意思，避免长句和套话。
2. 最多 4 个小节，每节只讲 1 个核心观点，正文 1~3 句。
3. 关键词 2~4 个；不要重复堆砌标题里的词。

三、字数预算（硬上限）
1. 全部可见文字（title、subtitle、keywords、每个 section 的 heading 与 text、takeaway）合计绝对不能超过 1000 字符（含标点、字母、汉字）。
2. 目标总字数为 350~700 字符，尽量精简，宁短勿长。
3. 单项上限：title ≤ 24 字；subtitle ≤ 50 字；keywords 2~4 个且每个 ≤ 12 字；每节 heading ≤ 12 字、text ≤ 200 字；takeaway ≤ 50 字。

四、输出格式（只输出 JSON，不要 markdown 代码块，不要解释）
{"title":"知识点名称","subtitle":"一句话定位","keywords":["关键词1","关键词2"],"sections":[{"heading":"是什么","icon":"definition","text":"..."}],"takeaway":"一句话记忆点"}
其中 icon 只能取以下值之一：definition（定义）、idea（理解）、steps（步骤）、example（例子）、link（关联）、tip（提示）、flash（记忆点）。
```

## 三、传给模型的知识点上下文

仅包含当前这一个知识点的有限信息，避免范围扩散：

- 知识点名称、类型（颜色标签）、所属分类目录、课程资料中的描述（没有则为「资料未给出直接描述」）；
- 当前目录内与该知识点直接相连的关联关系（最多 6 条，标明方向，如 `A —包含→ B`）；
- 再次强调总字数目标与 1000 字硬上限。

## 四、工程层硬约束（即使模型不遵守也能保证不超限）

| 约束 | 实现位置 | 说明 |
| --- | --- | --- |
| 总字数硬上限 1000 字符 | `backend/app/explainer.py` | `EXPLAIN_CHAR_LIMIT = 1000`；字数统计覆盖全部可见文字：`title + subtitle + keywords + Σ(heading + text) + takeaway`（含标点） |
| 规范化与截断 | `normalize_explanation()` / `_enforce_limit()` | 小节最多 4 个、关键词最多 4 个、非法 icon 归为 `idea`；超限时优先压缩/移除末尾小节，极端情况压缩记忆点、关键词、副标题、正文，最终强制 ≤1000 字符 |
| 输出字段 | 接口返回 | `title / subtitle / keywords / sections[{heading, icon, text}] / takeaway / char_count / mode / generated_at` |
| 小窗展示 | `frontend/src/components/GraphView.vue` | 封面图卡（图标、标题、副标题、关键词）+ 分节图文 + 记忆点；顶部实时显示 `已生成字数 / 1000 字` |
| 真实大模型 | `generate_explanation()` | 配置了接口时调用大模型并解析 JSON；失败自动回退模板 |
| 离线回退 | `_template_explanation()` | 沿用同一简约规范与字数上限：核心定义（资料描述）+ 关联脉络 + 学习提示 + 一句话记忆点；界面标注「离线智能模板」 |
| 缓存与失效 | `backend/app/explain_store.py`、`routes/explain.py` | 按知识点 ID 缓存；签名包含名称、描述、类型、目录名、关联关系，任一变化或目录重命名后旧讲解自动失效；删除知识点同步清理缓存 |

## 五、接口速查

- `GET /api/explain/skill`：查看当前模型技能提示词、字数上限、目标字数、最大小节数；
- `GET /api/graph/nodes/{id}/explain`：查询讲解状态（`ready` / `stale` / `none`）；
- `POST /api/graph/nodes/{id}/explain`：生成或重新生成讲解（`{"regenerate": true}` 强制重新生成）。
