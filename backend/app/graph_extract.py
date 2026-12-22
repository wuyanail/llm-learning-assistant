"""知识点与关系抽取：配置了大模型接口时用 LLM 抽取，否则使用规则抽取（离线回退）。

统一输出格式：
    {
      "nodes": [{"name": str, "description": str, "category": str}, ...],
      "edges": [{"source": str, "target": str, "relation": str}, ...],
      "mode": "llm" | "rule",
    }
其中 edges 的 source / target 为节点 name。
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict

from app.config import Settings, get_settings
from app.llm import chat_complete, llm_enabled

MAX_NODES = 80
MAX_EDGES = 200

# ---------------------------------------------------------------- 大模型抽取

_GRAPH_SYSTEM = (
    "你是课程知识图谱抽取助手。请阅读用户提供的课程/课件资料，提炼其中的主要知识点（核心概念、重要术语、关键方法、技术、工具及其重要组成部分）"
    "以及知识点之间有向的关系。\n"
    "只输出一个 JSON 对象，不要输出解释、注释或 markdown 代码块。格式如下：\n"
    '{"nodes":[{"name":"知识点名称","description":"一句话解释","category":"概念|方法|技术|工具|其他"}],'
    '"edges":[{"source":"知识点A","target":"知识点B","relation":"包含|属于|基于|依赖|使用|组成|相关"}]}\n'
    "要求：\n"
    "1. 聚焦主要知识点，宁缺毋滥：优先提炼章节/标题级概念、核心定义、关键方法/技术/工具及其重要组成；不要抽取普通修饰词、泛化动词或句子片段；\n"
    "2. 知识点名称简短（2~20 字），不要带序号/项目符号/引号，不要包含整句；同一概念只输出一次，不要同时输出全称、简称或同义词；\n"
    "3. 关系必须有方向：source 是主体，target 是客体，例如 A 包含 B 记为 source=A, target=B, relation=包含；\n"
    "4. 原则上 edges 的 source / target 应与 nodes 中的 name 一致；若用户消息给出了当前目录已有知识点，可在 edges 中引用它们的名称，但不要在 nodes 中重复输出已有知识点；\n"
    "5. 不要臆造资料中没有的内容；资料信息不足时宁可少提取。"
)


def _parse_json(raw: str) -> dict | None:
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    candidates = [s]
    start, end = s.find("{"), s.rfind("}")
    if start != -1 and end > start:
        candidates.append(s[start : end + 1])
    for c in candidates:
        try:
            data = json.loads(c)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None


def _split_for_llm(text: str, size: int = 3500, max_chunks: int = 4) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text) and len(chunks) < max_chunks:
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind("\n", start, end)
            if cut > start + size // 2:
                end = cut
        chunks.append(text[start:end])
        start = end
    return chunks


def _extract_llm(text: str, s: Settings, existing_names: list[str] | None = None) -> dict:
    nodes: OrderedDict[str, dict] = OrderedDict()
    edges: list[dict] = []
    edge_keys: set[tuple[str, str, str]] = set()
    known_list = [str(n).strip() for n in (existing_names or []) if str(n).strip()]
    known_names: dict[str, str] = {_norm(n): n for n in known_list}
    existing_hint = ""
    if known_list:
        existing_hint = (
            "当前目录已有知识点（请勿在 nodes 中重复输出同名或同义概念；可在 edges 中直接引用这些名称）：\n"
            + "、".join(known_list[:80])
            + "\n\n"
        )

    for chunk in _split_for_llm(text):
        raw = chat_complete(
            [
                {"role": "system", "content": _GRAPH_SYSTEM},
                {"role": "user", "content": existing_hint + "课程资料如下：\n\n" + chunk},
            ],
            settings=s,
            temperature=0,
            scene="graph_extract",
        )
        data = _parse_json(raw) or {}

        local_names: dict[str, str] = {}
        for item in data.get("nodes") or []:
            if not isinstance(item, dict):
                continue
            name = " ".join(str(item.get("name") or "").split()).strip()
            if not (2 <= len(name) <= 24):
                continue
            key = _norm(name)
            local_names[key] = name
            if key not in nodes and len(nodes) < MAX_NODES:
                category = str(item.get("category") or "概念").strip() or "概念"
                nodes[key] = {
                    "name": name,
                    "description": str(item.get("description") or "").strip()[:400],
                    "category": category,
                }

        for item in data.get("edges") or []:
            if not isinstance(item, dict):
                continue
            src_key = _norm(str(item.get("source") or ""))
            tgt_key = _norm(str(item.get("target") or ""))
            relation = str(item.get("relation") or "").strip()[:20]
            src_name = local_names.get(src_key) or known_names.get(src_key)
            tgt_name = local_names.get(tgt_key) or known_names.get(tgt_key)
            if not relation or not src_name or not tgt_name or src_key == tgt_key:
                continue
            ek = (src_key, tgt_key, relation)
            if ek in edge_keys:
                continue
            edge_keys.add(ek)
            edges.append({"source": src_name, "target": tgt_name, "relation": relation})

    kept = list(nodes.values())[:MAX_NODES]
    kept_keys = {_norm(n["name"]) for n in kept}
    endpoint_keys = kept_keys | set(known_names.keys())
    edges = [
        e
        for e in edges
        if _norm(e["source"]) in endpoint_keys and _norm(e["target"]) in endpoint_keys
    ][:MAX_EDGES]
    return {"nodes": kept, "edges": edges, "mode": "llm"}


# ---------------------------------------------------------------- 规则抽取

_BAD_TERM_CHARS = re.compile(r"[，。！？；、：,;!?:\n\r\t\"“”‘’《》<>【】\[\]{}]")

_STOP_PREFIXES = (
    "这", "那", "它", "他", "她", "其", "该", "此", "本", "我", "你", "您", "大家", "我们", "你们",
    "以上", "以下", "上述", "下述", "其中", "例如", "比如", "如果", "假如", "若", "随着",
    "因此", "所以", "但是", "但", "而", "并且", "同时", "另外", "此外", "总之", "首先", "其次",
    "最后", "目前", "现在", "当前", "所谓", "本文", "一般来说", "通常", "不是", "并非", "主要",
    "也", "都", "还", "就", "又", "再", "只", "才", "很", "已", "曾", "正",
)

_EN_STOP_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "it", "its", "they", "them", "their",
    "we", "our", "you", "your", "he", "she", "his", "her", "and", "or", "but", "so", "as",
    "in", "on", "at", "to", "for", "from", "by", "with", "of", "when", "where", "which",
    "while", "who", "whom", "whose", "why", "how", "if", "because", "since", "although",
    "though", "however", "therefore", "thus", "then", "than", "also", "such", "each",
    "every", "both", "all", "some", "any", "no", "not", "only", "more", "most", "many",
    "much", "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "can", "could", "should", "would", "will", "shall", "may",
    "might", "must", "into", "over", "under", "between", "through", "during", "before",
    "after", "above", "below", "about", "against", "among", "within", "without", "across",
    "along", "around", "behind", "beyond", "upon", "per", "via",
}

_CN_DEF = re.compile(
    r"^\s*(?:[（(]?\d+[）).、]\s*)?"
    r"(?P<term>[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\-_·/（）() ]{1,24}?)\s*"
    r"(?:是指|指的是|定义为|被称为|称为|叫做|是一种|是一个|是用于|是用来|是由|用于|是)"
)
_EN_DEF = re.compile(
    r"^\s*(?P<term>[A-Za-z][A-Za-z0-9 _\-/]{1,40}?)\s+(?:is|are|refers to|means)\b",
    re.IGNORECASE,
)
# 组成/包含类定义句：「神经网络由神经元、权重组成」「卷积神经网络包含卷积层、池化层」
_COMPOSE_DEF = re.compile(
    r"^\s*(?:[（(]?\d+[）).、]\s*)?"
    r"(?P<term>[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\-_·/（）() ]{1,24}?)\s*"
    r"(?:由.{1,30}?组成|包含|包括|可分为|分为|划分为|分成)"
)
# 列举关系：动词后的一串并列项
_LIST_VERB = re.compile(r"(?:包含|包括|含有|涵盖|分为|分成|可分为|划分为)(?P<rest>[^。！？；!?;]{1,60})")
_BY_COMPOSE = re.compile(r"由(?P<inner>[^，。；！？,;!?]{1,40}?)组成")
# 「A 是 B 的一个分支/一种」→ A 属于 B（后置关系词，B 在关系词之前）
_BELONGS_POST = re.compile(r"的一个?分支|的一[种类]")
# 「A 属于/is a kind of B」→ A 属于 B（中置关系词，主语在前、宾语在后）
_BELONGS_INFIX = re.compile(r"属于|归属于|隶属于|is a (?:kind|type|branch) of|is part of|belongs? to", re.I)

# 列举项常见的泛化后缀，清理后作为知识点名称
_GENERIC_SUFFIX = re.compile(r"(?:任务|方法|技术|模型|系统|算法|内容|方面|步骤|问题|概念|过程|结构|类型|模式|阶段|环节|部分)$")
_COUNT_CLASSIFIER = re.compile(r"[两二三四五六七八九十\d]+[类种个项]$")

_RELATION_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"包含|包括|含有|涵盖|分为|分成|可分为|划分为"), "包含"),
    (re.compile(r"构成"), "组成"),
    (re.compile(r"属于|归属于|隶属于"), "属于"),
    (re.compile(r"基于|建立在|依托于?"), "基于"),
    (re.compile(r"依赖于?|依赖"), "依赖"),
    (re.compile(r"使用|采用|利用|借助|调用|运用"), "使用"),
    (re.compile(r"用于|应用于|适用于"), "用于"),
    (re.compile(r"支持"), "支持"),
    (re.compile(r"\b(?:includes?|contains?|comprises?|consists? of|is divided into)\b", re.I), "包含"),
    (re.compile(r"\b(?:is based on|based on|relies on|relies upon|depends on)\b", re.I), "基于"),
    (re.compile(r"\b(?:uses?|utilizes?|employs?|calls?)\b", re.I), "使用"),
    (re.compile(r"\b(?:belongs? to|is a kind of|is a type of|is part of)\b", re.I), "属于"),
]
_BY_COMPOSE = re.compile(r"由(?P<inner>[^，。；！？,;!?]{1,40}?)组成")


def _norm(text: str) -> str:
    return " ".join((text or "").split()).strip().casefold()


def _clean_title(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    return s.strip(" 　#*-_·:：")


def _valid_title(title: str) -> bool:
    if not (2 <= len(title) <= 30):
        return False
    if _BAD_TERM_CHARS.search(title):
        return False
    # 排除 PDF 页码行残留：如「(2022)」「S. Xu et al.」
    if title.startswith(("(", "（", "[", "【")):
        return False
    if "." in title or re.search(r"\bet al\b", title):
        return False
    return not title.endswith(("的", "了", "是", "在", "和", "与", "对"))


def _valid_term(term: str) -> bool:
    term = term.strip(" 　-—_·")
    if not (2 <= len(term) <= 24):
        return False
    if _BAD_TERM_CHARS.search(term):
        return False
    if term.endswith(("的", "了", "着", "过", "地", "得", "吗", "呢", "吧", "啊", "与", "和", "及", "或", "在", "对", "为", "是")):
        return False
    if term.startswith(_STOP_PREFIXES):
        return False
    if re.fullmatch(r"[\d.\-_/]+", term):
        return False
    # 英文术语：要求首字母大写、非冠词/代词/连词开头（避免 "The encoder"、"our method" 之类）
    if re.match(r"[A-Za-z]", term):
        if not term[0].isupper():
            return False
        if term.split()[0].lower() in _EN_STOP_WORDS:
            return False
        if re.search(r"\b(?:and|or)\b", term, re.I):
            return False
    return True


def _guess_category(name: str) -> str:
    if re.search(r"算法|模型|方法|流程|步骤|策略|技巧|公式|定理|定律|计划", name):
        return "方法"
    if re.search(r"系统|框架|平台|工具|库|数据库|接口|协议|语言|软件|API|SDK", name, re.I):
        return "技术"
    return "概念"


def _parse_heading(line: str) -> tuple[int, str] | None:
    s = line.strip()
    if not s or len(s) > 60:
        return None
    m = re.match(r"^(#{1,6})\s*(.+?)\s*$", s)
    if m:
        title = _clean_title(m.group(2))
        return (len(m.group(1)), title) if _valid_title(title) else None
    if re.search(r"[。！？；;!?]$", s):
        return None
    m = re.match(r"^第[一二三四五六七八九十百零\d]+[章节讲部篇回]\s*[、.：:\s]?\s*(.*)$", s)
    if m:
        title = _clean_title(m.group(1))
        if _valid_title(title):
            return 1, title
    m = re.match(r"^([一二三四五六七八九十]+)[、.．]\s*(.+)$", s)
    if m:
        title = _clean_title(m.group(2))
        if _valid_title(title):
            return 1, title
    m = re.match(r"^(\d+(?:\.\d+)*)[、．)）]\s*(.+)$", s) or re.match(r"^(\d+(?:\.\d+)*)\s+(.+)$", s)
    if m:
        title = _clean_title(m.group(2))
        first = int(m.group(1).split(".")[0])
        # 章节编号通常较小；排除 PDF 中「92 S. Xu et al.」「919 (2022)」这类页码行
        if 1 <= first <= 60 and _valid_title(title) and len(title) <= 24:
            return m.group(1).count(".") + 1, title
    return None


def _split_sentences(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+|(?<=\.)\s+(?=[A-Z\u4e00-\u9fff])", text)
    return [p.strip() for p in parts if p and p.strip()]


def _aliases(name: str) -> list[str]:
    res = {name}
    for m in re.finditer(r"[（(]([^（）()]{2,24})[）)]", name):
        res.add(m.group(1).strip())
    base = re.sub(r"[（(][^（）()]*[）)]", "", name).strip()
    if base:
        res.add(base)
    return sorted((a for a in res if len(a) >= 2), key=len, reverse=True)


def _list_items(rest: str) -> list[str]:
    """从「包含/包括/由…组成」后的短语中拆出并列的知识点名称。"""
    rest = re.split(r"[，,]|等|其中|即|[（(]", rest)[0]
    parts = re.split(r"、|以及|或者|和|及|与|或", rest)
    out: list[str] = []
    for raw in parts:
        t = raw.strip(" 　-—_·。；;")
        if not t:
            continue
        t = re.sub(r"[（(][^（）()]*[）)]$", "", t).strip()
        t = _GENERIC_SUFFIX.sub("", t).strip()
        t = _COUNT_CLASSIFIER.sub("", t).strip(" 　-—_·")
        if not t or "的" in t or "了" in t:
            continue
        if _valid_term(t) and len(t) <= 16:
            out.append(t)
    return out


def _is_pronoun_subject(sentence: str, pos: int) -> bool:
    """判断关系动词前是否紧邻「它/它其/该/此/这」等指代词（用于承前省略的主语）。"""
    prefix = sentence[:pos].rstrip()
    return prefix.endswith(("它", "它们", "其", "该", "此", "这"))


def _find_occurrences(sentence: str, aliases: list[tuple[str, str]]) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    for alias_key, canonical in aliases:
        for m in re.finditer(re.escape(alias_key), sentence, flags=re.IGNORECASE):
            found.append((m.start(), m.end(), canonical))
    found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    kept: list[tuple[int, int, str]] = []
    for occ in found:
        if kept and occ[0] < kept[-1][1]:
            continue
        kept.append(occ)
    return kept


def _extract_rules(text: str) -> dict:
    text = (text or "")[:100000]
    nodes: OrderedDict[str, dict] = OrderedDict()
    edges: OrderedDict[tuple[str, str, str], dict] = OrderedDict()

    def add_node(name: str, description: str = "", category: str | None = None) -> None:
        name = " ".join((name or "").split()).strip()
        if not name:
            return
        key = _norm(name)
        if key in nodes:
            node = nodes[key]
            if not node["description"] and description:
                node["description"] = description[:400]
            return
        if len(nodes) >= MAX_NODES:
            return
        nodes[key] = {
            "name": name,
            "description": (description or "")[:400],
            "category": category or _guess_category(name),
        }

    def add_edge(a: str, b: str, relation: str) -> None:
        if not relation or not a or not b or _norm(a) == _norm(b):
            return
        if len(edges) >= MAX_EDGES:
            return
        ek = (_norm(a), _norm(b), relation)
        if ek not in edges:
            edges[ek] = {"source": a, "target": b, "relation": relation}

    # 1) 标题及上下级包含关系
    stack: list[tuple[int, str]] = []
    for line in text.split("\n"):
        parsed = _parse_heading(line)
        if not parsed:
            continue
        level, title = parsed
        add_node(title)
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            add_edge(stack[-1][1], title, "包含")
        stack.append((level, title))

    sentences = _split_sentences(text)

    # 2) 定义句：X 是/指/称为/用于 ...，以及「X 由 … 组成 / X 包含 …」
    for sentence in sentences:
        for clause in re.split(r"[，,：:]+", sentence):
            m = _CN_DEF.match(clause) or _COMPOSE_DEF.match(clause) or _EN_DEF.match(clause)
            if not m:
                continue
            term = m.group("term").strip(" 　-—_·")
            if not _valid_term(term):
                continue
            add_node(term, description=sentence.strip()[:160])

    # 3) 粗体 / 反引号 / 书名号等显式术语
    for pattern in (r"\*\*(.+?)\*\*", r"`([^`\n]{2,24})`", r"「([^」\n]{2,24})」"):
        for m in re.finditer(pattern, text):
            term = m.group(1).strip(" 　-—_·")
            if _valid_term(term):
                add_node(term)

    # 3.5) 列举项 / 组成成分也作为知识点，如「由神经元、权重和激活函数组成」
    for sentence in sentences:
        for m in _LIST_VERB.finditer(sentence):
            for term in _list_items(m.group("rest")):
                add_node(term)
        for m in _BY_COMPOSE.finditer(sentence):
            for term in _list_items(m.group("inner")):
                add_node(term)

    # 4) 关系抽取
    if len(nodes) >= 2:
        alias_map: dict[str, str] = {}
        for node in nodes.values():
            for alias in _aliases(node["name"]):
                alias_map.setdefault(alias.casefold(), node["name"])
        aliases = sorted(alias_map.items(), key=lambda kv: len(kv[0]), reverse=True)

        def pick_left(occs: list[tuple[int, int, str]], sentence: str, pos: int) -> str | None:
            if _is_pronoun_subject(sentence, pos) and occs:
                return occs[0][2]
            lefts = [o for o in occs if o[1] <= pos]
            return max(lefts, key=lambda o: o[1])[2] if lefts else None

        for sentence in sentences:
            occs = _find_occurrences(sentence, aliases)
            if len(occs) < 2:
                continue
            explicit = False

            # 4a) 由 B、C 组成 → A 组成 B / A 组成 C
            for m in _BY_COMPOSE.finditer(sentence):
                left = pick_left(occs, sentence, m.start())
                if not left:
                    continue
                for term in _list_items(m.group("inner")):
                    canonical = nodes.get(_norm(term), {}).get("name", term)
                    if canonical != left:
                        add_edge(left, canonical, "组成")
                        explicit = True

            # 4b) 包含/包括/分为 后的并列项 → A 包含 B / A 包含 C ...
            for m in _LIST_VERB.finditer(sentence):
                left = pick_left(occs, sentence, m.start())
                if not left:
                    continue
                for term in _list_items(m.group("rest")):
                    canonical = nodes.get(_norm(term), {}).get("name", term)
                    if canonical != left:
                        add_edge(left, canonical, "包含")
                        explicit = True

            # 4c1) 后置：「A 是 B 的一个分支/一种」→ A 属于 B（取关系词前最近的两个知识点）
            for m in _BELONGS_POST.finditer(sentence):
                before = [o for o in occs if o[1] <= m.start()]
                if len(before) >= 2:
                    a, b = before[-2][2], before[-1][2]
                    if a != b:
                        add_edge(a, b, "属于")
                        explicit = True

            # 4c2) 中置：「A 属于 B」「A is a kind of B」→ 主语在前、宾语在后
            for m in _BELONGS_INFIX.finditer(sentence):
                before = [o for o in occs if o[1] <= m.start()]
                after = [o for o in occs if o[0] >= m.end()]
                if before and after:
                    a, b = before[-1][2], after[0][2]
                    if a != b:
                        add_edge(a, b, "属于")
                        explicit = True

            # 4d) 常见动词模式：主语(动词前最近的节点) -> 宾语(动词后最近的节点)
            for pattern, label in _RELATION_RULES:
                for m in pattern.finditer(sentence):
                    left = pick_left(occs, sentence, m.start())
                    rights = [o for o in occs if o[0] >= m.end()]
                    if not left or not rights:
                        continue
                    right = min(rights, key=lambda o: o[0])[2]
                    if left != right:
                        add_edge(left, right, label)
                        explicit = True

            # 4e) 同句共现但没有显式关系 → 相邻知识点记为「相关」
            if not explicit:
                for i in range(len(occs) - 1):
                    a, b = occs[i][2], occs[i + 1][2]
                    if a != b:
                        add_edge(a, b, "相关")

    kept = list(nodes.values())[:MAX_NODES]
    kept_keys = {_norm(n["name"]) for n in kept}
    edge_list = [
        e
        for e in edges.values()
        if _norm(e["source"]) in kept_keys and _norm(e["target"]) in kept_keys
    ][:MAX_EDGES]
    return {"nodes": kept, "edges": edge_list, "mode": "rule"}


# ---------------------------------------------------------------- 对外入口


def extract_graph(
    text: str,
    settings: Settings | None = None,
    existing_names: list[str] | None = None,
    use_ai: bool = True,
) -> dict:
    """从课程资料文本中抽取主要知识点与关系。LLM 不可用/失败或 use_ai=False 时回退规则抽取。

    existing_names：当前目录已有知识点名称，用于提示大模型不要重复输出（最终仍会由合并阶段做目录内去重）。
    """
    s = settings or get_settings()
    if use_ai and llm_enabled(s):
        try:
            result = _extract_llm(text, s, existing_names=existing_names)
            if result["nodes"] or result["edges"]:
                return result
        except Exception:
            # 大模型接口异常时不影响功能可用性，回退到离线规则抽取
            pass
    return _extract_rules(text)
