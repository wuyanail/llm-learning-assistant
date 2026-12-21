"""题库 PDF 识别与整理（本地规则优先，AI 仅处理异常）。

针对题号连续的题目册/解析册：
- 自动识别部分（ds/co/os/cn）与章节，按「部分 + 章节 + 题号」一一配对；
- 本地拆分题干、A-D 选项、答案与解析；
- 只有本地无法完整整理的题目才会进入 AI 批量整理（见 question_ai.py），并对结果做缓存，尽量减少调用。
"""
from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from app.config import Settings, get_settings
from app.llm import llm_enabled

PART_NAMES = {
    "ds": "数据结构",
    "co": "计算机组成原理",
    "os": "操作系统",
    "cn": "计算机网络",
}
PART_ORDER = {"ds": 1, "co": 2, "os": 3, "cn": 4}

PART_CODE_RE = re.compile(r"408\s*1000\s*题\s*(ds|co|os|cn)", re.IGNORECASE)
PART_HEAD_RE = re.compile(r"^第\s*[一二三四五六七八九十\d]+\s*部分")
CHAPTER_RE = re.compile(r"^第\s*([0-9]+(?:\s*[、,，]\s*[0-9]+)*)\s*章(?:\s+(.*))?$")
_BLOCK_NUM_RE = re.compile(r"^(\d{1,4})\s*[．.、]\s*(.*)$")
# 选项标记：全角/半角句点；兼容 PDF 中形近的西里尔字母 А/В/С；不用「、」以免误伤题干里的 A、B、C 枚举
_OPTION_MARK_RE = re.compile(r"(?<![A-Za-z0-9])([A-DАВС])\s*[．.]\s*")
_LOOKALIKE_LETTERS = {"А": "A", "В": "B", "С": "C"}
_ANSWER_RE = re.compile(r"^\s*([A-D](?:\s*[、,，]\s*[A-D])*)\s*[。.．、]?\s*(.*)$", re.DOTALL)
_COMPLEX_ANSWER_RE = re.compile(r"^\s*((?:[①-⑳]\s*[A-D]\s*)+)\s*[。.．]?\s*(.*)$", re.DOTALL)
# 解析册偶发跨页导致题号丢失：新条目直接以「A。【解析】」开头
_SILENT_ANSWER_RE = re.compile(r"^[A-D](?:\s*[、,，]\s*[A-D])*\s*[。.．]\s*(?:【[^】]{1,10}】|解析)")


# ------------------------------------------------------------------ 文本清洗
def _sanitize_text(text: str) -> str:
    """替换 PDF 提取失败的代理字符，去掉控制字符。"""
    return (text or "").encode("utf-8", "replace").decode("utf-8").replace("\x00", "")


def _clean_line(line: str) -> str:
    s = _sanitize_text(line).replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"[\u200b-\u200f\ufeff]", "", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def _clean_block_text(text: str) -> str:
    """整理题目/解析文本：保留段落换行，去掉中文之间多余空格。"""
    lines = [_clean_line(x) for x in (text or "").splitlines()]
    lines = [x for x in lines if x]
    out = "\n".join(lines)
    # pypdf 有时在中文/中文标点之间插入空格，影响阅读，做温和清理
    out = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", out)
    out = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：！？、）】》”’])", "", out)
    out = re.sub(r"(?<=[，。；：！？、（【《“‘])\s+(?=[\u4e00-\u9fff])", "", out)
    return out.strip()


def _norm_chapter_num(raw: str) -> str:
    s = re.sub(r"\s+", "", raw or "")
    return s.replace(",", "、").replace("，", "、")


# ------------------------------------------------------------------ PDF 文本与章节结构
def extract_pdf_pages(pdf_path: Path | str) -> list[str]:
    reader = PdfReader(str(pdf_path))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception:
            pass
    pages: list[str] = []
    for page in reader.pages:
        pages.append(_sanitize_text(page.extract_text() or ""))
    return pages


def _detect_page_part(raw_lines: list[str]) -> str | None:
    for line in raw_lines[:10]:
        m = PART_CODE_RE.search(line)
        if m:
            return m.group(1).lower()
    return None


def _detect_page_chapter(raw_lines: list[str]) -> tuple[str, str] | None:
    for i, raw in enumerate(raw_lines[:14]):
        s = _clean_line(raw)
        if not s:
            continue
        m = CHAPTER_RE.match(s)
        if not m:
            continue
        num = _norm_chapter_num(m.group(1))
        title = _clean_line(m.group(2) or "")
        if not title:
            for nxt in raw_lines[i + 1 : i + 6]:
                ns = _clean_line(nxt)
                if not ns:
                    continue
                if re.fullmatch(r"\d{1,4}", ns) or re.fullmatch(r"[IVXLC]+", ns):
                    continue
                if ns.startswith("第") and ("部分" in ns or "章" in ns or "节" in ns):
                    break
                if len(ns) <= 48:
                    title = ns
                    break
        if title:
            return num, title
    return None


def _is_noise_line(s: str, index: int) -> bool:
    if not s:
        return True
    if re.match(r"^计算机考研\s*408", s):
        return True
    if re.match(r"^408\s*1000\s*题", s):
        return True
    if PART_HEAD_RE.match(s):
        return True
    if CHAPTER_RE.match(s):
        return True
    if PART_CODE_RE.search(s) and ("题目册" in s or "解析册" in s or len(s) <= 36):
        return True
    if index < 6 and re.fullmatch(r"\d{1,4}", s):
        return True
    if index < 4 and re.fullmatch(r"[IVXLC]+", s):
        return True
    return False


def _is_toc_page(raw_lines: list[str]) -> bool:
    head = [_clean_line(x) for x in raw_lines[:12]]
    # 仅跳过真正的目录页，避免把含省略号/点线的代码页或解析页误判为目录
    return any(re.fullmatch(r"目\s*录", x) for x in head)


def parse_book(pdf_path: Path | str, answer_mode: bool = False) -> dict[str, Any]:
    """把一本题目册/解析册解析为按章节分组的题块（未配对、未整理）。

    answer_mode=True 用于解析册：额外支持跨页漏题号的「A。【解析】」条目。
    """
    pages = extract_pdf_pages(pdf_path)
    chapters: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    current_part: str | None = None
    current_uid: str | None = None
    chapter_seq = 0

    for page_text in pages:
        raw_lines = page_text.splitlines()
        if _is_toc_page(raw_lines):
            continue
        page_part = _detect_page_part(raw_lines)
        if page_part and page_part != current_part:
            current_part = page_part
            current_uid = None
            chapter_seq = 0
        detected = _detect_page_chapter(raw_lines)
        if detected and current_part:
            ch_num, ch_title = detected
            ch_title = re.sub(r"[.．…·]{3,}.*$", "", ch_title).strip()
            uid = f"{current_part}:{ch_num}"
            if uid not in chapters:
                chapter_seq += 1
                chapters[uid] = {
                    "uid": uid,
                    "part_code": current_part,
                    "part_name": PART_NAMES.get(current_part, current_part),
                    "part_order": PART_ORDER.get(current_part, 99),
                    "chapter_key": ch_num,
                    "chapter_title": ch_title,
                    "chapter_seq": chapter_seq,
                    "lines": [],
                }
            elif not chapters[uid]["chapter_title"]:
                chapters[uid]["chapter_title"] = ch_title
            current_uid = uid

        if not current_part or not current_uid:
            continue
        target = chapters[current_uid]
        for idx, raw in enumerate(raw_lines):
            s = _clean_line(raw)
            if _is_noise_line(s, idx):
                continue
            target["lines"].append(s)

    result_chapters: list[dict[str, Any]] = []
    for ch in chapters.values():
        blocks = _parse_numbered_blocks(ch.pop("lines"), answer_mode=answer_mode)
        if not blocks:
            continue
        ch["blocks"] = blocks
        ch["block_count"] = len(blocks)
        result_chapters.append(ch)
    return {"pdf_pages": len(pages), "chapters": result_chapters}


def _parse_numbered_blocks(lines: list[str], answer_mode: bool = False) -> list[dict[str, Any]]:
    """按连续题号切分题块；非连续的编号（如题内小标号）视为上一题的内容。

    answer_mode 下，若解析册因跨页丢失了题号（如第 52 题直接从「A。【解析】」开始），
    则按当前期望题号补入一个新题块，避免额外调用 AI。
    """
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    expected = 1
    for line in lines:
        s = _clean_line(line)
        if not s:
            continue
        m = _BLOCK_NUM_RE.match(s)
        if m:
            num = int(m.group(1))
            if num == expected:
                current = {"number": num, "lines": [m.group(2).strip()] if m.group(2).strip() else []}
                blocks.append(current)
                expected += 1
                continue
        if answer_mode and current is not None and _SILENT_ANSWER_RE.match(s):
            current = {"number": expected, "lines": [s]}
            blocks.append(current)
            expected += 1
            continue
        if current is not None:
            current["lines"].append(s)
    for b in blocks:
        b["raw"] = "\n".join(x for x in b["lines"] if x).strip()
        b.pop("lines", None)
    return blocks


# ------------------------------------------------------------------ 题目拆分
def _marker_letter(raw_letter: str) -> str:
    return _LOOKALIKE_LETTERS.get(raw_letter, raw_letter)


def split_question_text(raw: str) -> dict[str, Any]:
    """本地拆分题干与 A-D 选项；兼容选项乱序、形近字母与偶发重复标签。"""
    text = raw or ""
    marks = [
        {"letter": _marker_letter(m.group(1)), "match": m}
        for m in _OPTION_MARK_RE.finditer(text)
    ]

    ordered: list[dict[str, Any]] | None = None
    assigned_letters: list[str] | None = None

    # 方案 1：按原文出现顺序找到连续四项且字母集合恰好为 {A,B,C,D}（允许 A/C/B/D 这类乱序）
    for i in range(0, max(0, len(marks) - 3)):
        window = marks[i : i + 4]
        if {x["letter"] for x in window} == {"A", "B", "C", "D"}:
            ordered = window
            assigned_letters = [x["letter"] for x in window]
            break

    # 方案 2：某项的标签印错/重复（如 A、B、B、D，第二项应为 C）：从 A 起按期望顺序修复
    if ordered is None:
        for i, first in enumerate(marks):
            if first["letter"] != "A":
                continue
            picked = [first]
            want = "B"
            for x in marks[i + 1 :]:
                if x["letter"] == want:
                    picked.append(x)
                    want = chr(ord(want) + 1)
                elif want <= "D" and x["letter"] == picked[-1]["letter"]:
                    # 重复标签视为下一个选项
                    picked.append(x)
                    want = chr(ord(want) + 1)
                if len(picked) == 4:
                    break
            if len(picked) == 4:
                ordered = picked
                assigned_letters = ["A", "B", "C", "D"]
                break

    if ordered is not None and assigned_letters is not None:
        stem = text[: ordered[0]["match"].start()].strip()
        option_map: dict[str, str] = {}
        for k, x in enumerate(ordered):
            start = x["match"].end()
            end = ordered[k + 1]["match"].start() if k + 1 < len(ordered) else len(text)
            option_map[assigned_letters[k]] = _clean_block_text(text[start:end])
        options = [option_map.get(letter, "") for letter in ("A", "B", "C", "D")]
        ok = bool(stem) and all(options)
        return {
            "ok": ok,
            "stem": _clean_block_text(stem),
            "options": options,
            "issues": [] if ok else ["题目或选项内容为空（可能是图片选项）"],
        }

    # 最佳努力：若连选项标号都没有，则整段作为题干
    return {
        "ok": False,
        "stem": _clean_block_text(text),
        "options": [],
        "issues": ["未能识别 A-D 四个选项"],
    }


def split_solution_text(raw: str) -> dict[str, Any]:
    """本地拆分答案字母与解析正文；兼容多空题（如 ①C ②D ③A）。"""
    text = (raw or "").strip()
    complex_m = _COMPLEX_ANSWER_RE.match(text)
    if complex_m:
        answer = re.sub(r"\s+", " ", complex_m.group(1)).strip()
        rest = complex_m.group(2) or ""
        rest = re.sub(r"^\s*【[^】]{1,12}】\s*", "", rest)
        return {"ok": True, "answer": answer, "explanation": _clean_block_text(rest), "issues": []}
    m = _ANSWER_RE.match(text)
    if not m:
        return {"ok": False, "answer": "", "explanation": _clean_block_text(text), "issues": ["未能识别答案字母"]}
    letters = re.sub(r"[\s、,，]+", "、", m.group(1).upper()).strip("、")
    rest = m.group(2) or ""
    # 去掉开头标记（【解析】或【答案】等）
    rest = re.sub(r"^\s*【[^】]{1,12}】\s*", "", rest)
    explanation = _clean_block_text(rest)
    return {"ok": bool(letters), "answer": letters, "explanation": explanation, "issues": []}
