"""课程资料文本抽取：支持 PDF / DOCX / TXT。"""
from pathlib import Path

import pypdf
from docx import Document

SUPPORTED_EXTS = {".pdf", ".docx", ".txt"}


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        reader = pypdf.PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if ext == ".docx":
        doc = Document(str(path))
        return "\n".join(p.text for p in doc.paragraphs)
    if ext == ".txt":
        return path.read_text(encoding="utf-8", errors="ignore")
    raise ValueError(f"不支持的文件类型：{ext}（仅支持 {sorted(SUPPORTED_EXTS)}）")
