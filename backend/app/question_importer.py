"""题库导入管线：解析 PDF 对 → 章节/题号一一配对 → 本地规则整理 → AI 仅补异常 → 入库。"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.llm import llm_enabled
from app.question_ai import organize_unresolved
from app.question_bank_store import QuestionBankStore
from app.question_parser import (
    PART_ORDER,
    parse_book,
    split_question_text,
    split_solution_text,
)


def _derive_title(question_filename: str, title: str | None) -> str:
    if title and title.strip():
        return title.strip()[:80]
    stem = Path(question_filename).stem
    cleaned = re.sub(r"(题目册|题目|试题册|试题|题库|试卷).*$", "", stem).strip(" _-·")
    return (cleaned or stem)[:80]


def _base_record(qch: dict, qb: dict, raw_q: str, raw_s: str) -> dict:
    return {
        "part_code": qch["part_code"],
        "part_name": qch["part_name"],
        "part_order": qch.get("part_order", PART_ORDER.get(qch["part_code"], 99)),
        "chapter_key": qch["chapter_key"],
        "chapter_title": qch.get("chapter_title") or "",
        "chapter_seq": qch.get("chapter_seq", 0),
        "chapter_uid": qch["uid"],
        "number": qb["number"],
        "stem": "",
        "options": [],
        "answer": "",
        "explanation": "",
        "question_raw": raw_q,
        "solution_raw": raw_s,
        "origin": "local",
        "needs_review": True,
    }


def _fallback_record(rec: dict, qp: dict, sp: dict) -> dict:
    rec["stem"] = qp.get("stem") or rec.get("question_raw") or ""
    rec["options"] = qp.get("options") or []
    rec["answer"] = sp.get("answer") or ""
    rec["explanation"] = sp.get("explanation") or ""
    return rec


def import_question_pair(
    question_pdf: Path | str,
    solution_pdf: Path | str,
    *,
    question_filename: str | None = None,
    solution_filename: str | None = None,
    title: str | None = None,
    use_ai: bool = True,
    store: QuestionBankStore,
    settings: Settings | None = None,
    question_hash: str = "",
    solution_hash: str = "",
    fingerprint: str = "",
    question_path: str = "",
    solution_path: str = "",
) -> dict[str, Any]:
    """导入一对题目 PDF 与解析 PDF，返回来源信息与解析报告。"""
    t0 = time.time()
    s = settings or get_settings()
    qfile_name = question_filename or Path(question_pdf).name
    sfile_name = solution_filename or Path(solution_pdf).name

    qbook = parse_book(question_pdf)
    sbook = parse_book(solution_pdf, answer_mode=True)
    s_chapters = {c["uid"]: c for c in sbook["chapters"]}

    total_question_blocks = sum(c["block_count"] for c in qbook["chapters"])
    total_solution_blocks = sum(c["block_count"] for c in sbook["chapters"])
    if total_question_blocks == 0:
        raise ValueError("题目 PDF 中未识别到连续题号的题目，请确认上传的是题目册（非解析册）")

    records: list[dict] = []
    pending_ai: list[dict] = []
    matched_pairs = 0
    local_parsed = 0
    matched_chapter_uids: set[str] = set()

    for qch in qbook["chapters"]:
        sch = s_chapters.get(qch["uid"])
        smap = {b["number"]: b for b in sch["blocks"]} if sch else {}
        for qb in qch["blocks"]:
            raw_q = qb["raw"]
            sb = smap.get(qb["number"])
            raw_s = sb["raw"] if sb else ""
            rec = _base_record(qch, qb, raw_q, raw_s)
            qp = split_question_text(raw_q)
            sp = split_solution_text(raw_s) if sb else {"ok": False, "answer": "", "explanation": ""}
            if sb:
                matched_pairs += 1
                matched_chapter_uids.add(qch["uid"])

            if sb and qp["ok"] and sp["ok"] and sp["explanation"]:
                rec.update(
                    stem=qp["stem"],
                    options=qp["options"],
                    answer=sp["answer"],
                    explanation=sp["explanation"],
                    origin="local",
                    needs_review=False,
                )
                records.append(rec)
                local_parsed += 1
                continue

            _fallback_record(rec, qp, sp)
            # 只有题目选项/答案解析结构无法本地确定、且有对应解析原文时才交给 AI 整理
            if sb and raw_s and (not qp["ok"] or not sp["ok"]):
                rec["_local_explanation"] = sp["explanation"] if sp["ok"] else ""
                rec["_local_answer"] = sp["answer"] if sp["ok"] else ""
                pending_ai.append(
                    {
                        "index": len(pending_ai),
                        "record_index": len(records),
                        "raw_question": raw_q,
                        "raw_solution": raw_s,
                    }
                )
                records.append(rec)
            else:
                rec["needs_review"] = True
                records.append(rec)

    # AI 仅处理 pending_ai（通常为 0；Relax 1000 题仅 3 道图片选项题），否则保留为需人工核对
    ai_stats = {"ai_calls": 0, "cache_hits": 0, "ai_failed": 0}
    ai_organized = 0
    if pending_ai and use_ai and llm_enabled(s):
        ai_results, ai_stats = organize_unresolved(pending_ai, s, store, use_ai=True)
        for item in pending_ai:
            rec = records[item["record_index"]]
            res = ai_results.get(item["index"])
            if res:
                rec["stem"] = res["stem"]
                rec["options"] = res["options"]
                rec["answer"] = rec.get("_local_answer") or res["answer"]
                rec["explanation"] = rec.get("_local_explanation") or res["explanation"]
                rec["origin"] = "ai"
                rec["needs_review"] = False
                ai_organized += 1
            else:
                rec["needs_review"] = True
    else:
        for item in pending_ai:
            records[item["record_index"]]["needs_review"] = True

    for rec in records:
        for k in list(rec.keys()):
            if k.startswith("_local_"):
                rec.pop(k, None)

    needs_review_count = sum(1 for r in records if r.get("needs_review"))
    ai_count = sum(1 for r in records if r.get("origin") == "ai")
    local_count = sum(1 for r in records if r.get("origin") == "local")

    # 按章节统计（供报告/展示）
    chapter_summary: list[dict] = []
    seen_ch: set[str] = set()
    for r in records:
        if r["chapter_uid"] in seen_ch:
            continue
        seen_ch.add(r["chapter_uid"])
        cnt = sum(1 for x in records if x["chapter_uid"] == r["chapter_uid"])
        chapter_summary.append(
            {
                "chapter_uid": r["chapter_uid"],
                "part_code": r["part_code"],
                "part_name": r["part_name"],
                "chapter_key": r["chapter_key"],
                "chapter_title": r["chapter_title"],
                "count": cnt,
            }
        )

    unmatched_questions = max(0, total_question_blocks - matched_pairs)
    unmatched_solutions = max(0, total_solution_blocks - matched_pairs)
    warnings: list[str] = []
    if unmatched_questions:
        warnings.append(f"题目册中有 {unmatched_questions} 题未找到对应解析（已保留为需人工核对）")
    if unmatched_solutions:
        warnings.append(f"解析册中有 {unmatched_solutions} 条解析未匹配到题目")
    if needs_review_count:
        warnings.append(f"{needs_review_count} 题被标记为「需人工核对」（如选项为图片或解析原文缺失详细解析）")
    if ai_stats.get("ai_failed"):
        warnings.append(f"{ai_stats['ai_failed']} 题 AI 整理未成功，已保留本地最佳结果")
    if pending_ai and not (use_ai and llm_enabled(s)):
        warnings.append(f"{len(pending_ai)} 题本地解析异常，未启用 AI 或未配置大模型，已保留为需人工核对")

    title_text = _derive_title(qfile_name, title)
    source = store.create_source(
        title=title_text,
        question_filename=qfile_name,
        solution_filename=sfile_name,
        question_hash=question_hash,
        solution_hash=solution_hash,
        fingerprint=fingerprint,
        question_path=question_path,
        solution_path=solution_path,
    )
    source_id = source["id"]
    duration = round(time.time() - t0, 2)
    stats = {
        "question_pdf_pages": qbook["pdf_pages"],
        "solution_pdf_pages": sbook["pdf_pages"],
        "question_book_questions": total_question_blocks,
        "solution_book_entries": total_solution_blocks,
        "matched_pairs": matched_pairs,
        "matched_chapters": len(matched_chapter_uids),
        "unmatched_questions": unmatched_questions,
        "unmatched_solutions": unmatched_solutions,
        "ai_failed": ai_stats.get("ai_failed", 0),
        "ai_organized": ai_organized,
        "duration_seconds": duration,
        "chapters": chapter_summary,
        "warnings": warnings,
    }
    try:
        store.add_questions(source_id, records)
        store.update_source_stats(
            source_id,
            stats=stats,
            total=len(records),
            local=local_count,
            ai=ai_count,
            ai_calls=int(ai_stats.get("ai_calls", 0)),
            cache_hits=int(ai_stats.get("cache_hits", 0)),
            needs_review=needs_review_count,
        )
    except Exception:
        store.delete_source(source_id)
        raise

    source = store.get_source(source_id)
    return {"source": source, "report": stats}


def get_part_totals(records_or_stats: Any) -> dict[str, int]:
    """辅助：返回各部分题目数量。"""
    totals: dict[str, int] = {}
    if isinstance(records_or_stats, dict):
        items = records_or_stats.get("parts") or []
    else:
        items = []
    for p in items:
        totals[p["part_code"]] = p["count"]
    return totals
