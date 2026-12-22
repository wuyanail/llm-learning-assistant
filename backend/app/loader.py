"""课程资料文本抽取：支持 PDF / DOCX / PPTX / TXT / Markdown。

- PDF：pypdf 文本层抽取；
- DOCX：段落 + 表格（按文档顺序）+ 页眉页脚；
- PPTX：逐页读取幻灯片中所有文本框/表格文本（不依赖 python-pptx，直接解析 OpenXML）；
- TXT / Markdown：UTF-8 文本读取。
旧版二进制 .doc/.ppt 不支持，会提示另存为 .docx/.pptx。
"""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pypdf
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

SUPPORTED_EXTS = {".pdf", ".docx", ".pptx", ".txt", ".md", ".markdown"}
LEGACY_EXTS = {".doc", ".ppt"}


def _extract_pdf(path: Path) -> str:
    try:
        reader = pypdf.PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as e:
        raise ValueError(f"PDF 文件无法解析：{e}") from e


def _extract_docx(path: Path) -> str:
    try:
        doc = Document(str(path))
    except Exception as e:
        raise ValueError(f"DOCX 文件无法解析：{e}") from e
    parts: list[str] = []
    # 按正文顺序读取段落与表格，保留章节标题的先后关系，便于知识点层级抽取
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            try:
                text = Paragraph(child, doc).text.strip()
            except Exception:
                text = ""
            if text:
                parts.append(text)
        elif tag == "tbl":
            try:
                table = Table(child, doc)
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells]
                    line = " | ".join(x for x in cells if x)
                    if line:
                        parts.append(line)
            except Exception:
                pass
    # 页眉页脚也可能包含课程/章节信息，追加在末尾
    try:
        for sec in doc.sections:
            for container in (sec.header, sec.footer):
                for p in container.paragraphs:
                    text = p.text.strip()
                    if text:
                        parts.append(text)
    except Exception:
        pass
    return "\n".join(parts)


def _extract_pptx(path: Path) -> str:
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    try:
        with zipfile.ZipFile(path) as zf:
            slide_names = [
                n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)
            ]
            slide_names.sort(key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)))
            if not slide_names:
                raise ValueError("PPTX 中没有找到幻灯片内容")
            lines: list[str] = []
            for idx, name in enumerate(slide_names, 1):
                root = ET.fromstring(zf.read(name))
                slide_lines: list[str] = []
                for para in root.findall(".//a:p", ns):
                    text = "".join((t.text or "") for t in para.findall(".//a:t", ns)).strip()
                    if text:
                        slide_lines.append(text)
                if slide_lines:
                    lines.append(f"第 {idx} 页")
                    lines.extend(slide_lines)
            return "\n".join(lines)
    except zipfile.BadZipFile as e:
        raise ValueError("PPTX 文件不是有效的 OpenXML 演示文稿，请确认文件未损坏或另存为 .pptx") from e
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"PPTX 文件无法解析：{e}") from e


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf(path)
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext in (".txt", ".md", ".markdown"):
        return path.read_text(encoding="utf-8", errors="ignore")
    if ext in LEGACY_EXTS:
        raise ValueError(f"暂不支持旧版 {ext} 二进制格式，请在 Office / WPS 中另存为 {'.docx' if ext == '.doc' else '.pptx'} 后再上传")
    raise ValueError(f"不支持的文件类型：{ext}（支持 {', '.join(sorted(SUPPORTED_EXTS))}）")
