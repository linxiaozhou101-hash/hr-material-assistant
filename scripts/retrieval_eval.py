"""知识库检索评测：对“有依据”的测试题，检查 Dify 检索出的前 3 段是否包含期望条款。

在 dify-api 容器内运行，调用 Dify 自己的检索服务（与界面上的“召回测试”同一套逻辑，
使用知识库当前的检索设置）。会消耗少量 Embedding / Rerank 调用额度。

两个指标：
  命中：前 3 段中至少有一段来自期望条款（按原文比对归属）。
  可引用：命中的那一段自带条款号（如“M5”），AI 才能据此写出出处。

用法（在本机执行）：
  bash scripts/run_retrieval_eval.sh <标签>
"""

import csv
import json
import os
import re
import sys

from app_factory import create_app

POLICY, QUESTIONS, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
QIDS = sys.argv[4].split(",") if len(sys.argv) > 4 and sys.argv[4] else None


def norm(s: str) -> str:
    return re.sub(r"[\s#|\-]", "", s)


def parse_sections(path: str) -> dict[str, str]:
    sections, cur = {}, None
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^#+\s+(M\d+(?:\.\d+)?)\s", line)
        if m:
            cur = m.group(1)
            sections[cur] = ""
        if cur:
            sections[cur] += line
    return {k: norm(v) for k, v in sections.items()}


def owner(chunk: str, sections: dict[str, str]) -> str | None:
    c = norm(chunk)
    if not c:
        return None
    hits = [k for k, v in sections.items() if c in v]
    return hits[0] if len(hits) == 1 else (hits[0] if hits else None)


sections = parse_sections(POLICY)
with open(QUESTIONS, encoding="utf-8-sig") as f:
    questions = [q for q in csv.DictReader(f) if q["题型"] == "有依据" and (not QIDS or q["编号"] in QIDS)]

_, app = create_app()
with app.app_context():
    from sqlalchemy.orm import Session

    from core.rag.datasource.retrieval_service import RetrievalService
    from core.rag.retrieval.retrieval_methods import RetrievalMethod
    from extensions.ext_database import db
    from models.dataset import Dataset

    rows = []
    with Session(db.engine) as session:
        ds = session.query(Dataset).order_by(Dataset.created_at.desc()).first()
        rm = ds.retrieval_model
        for q in questions:
            expected = re.findall(r"M\d+(?:\.\d+)?", q["期望出处"])
            docs = RetrievalService.retrieve(
                retrieval_method=RetrievalMethod(rm.get("search_method", "semantic_search")),
                dataset_id=ds.id, query=q["问题"], top_k=int(os.environ.get("TOP_K") or rm.get("top_k", 3)),
                score_threshold=rm.get("score_threshold", 0.0) if rm.get("score_threshold_enabled") else 0.0,
                reranking_model=rm.get("reranking_model") if rm.get("reranking_enable") else None,
                reranking_mode=rm.get("reranking_mode") or "reranking_model", weights=rm.get("weights"),
            )
            got = [owner(d.page_content, sections) for d in docs]
            hit_idx = [i for i, g in enumerate(got) if g and any(g == e or g.startswith(e + ".") for e in expected)]
            # 可引用：这一段既带条款号，又有正文（只有标题一行的段不算）
            def has_label_and_body(text: str, clause: str) -> bool:
                lines = [ln for ln in text.strip().splitlines() if ln.strip()]
                return bool(lines) and re.match(rf"^\s*{re.escape(clause)}\s", lines[0]) is not None and len(lines) > 1
            citable = any(has_label_and_body(docs[i].page_content, got[i]) for i in hit_idx)
            rows.append({
                "编号": q["编号"], "问题": q["问题"], "期望条款": "；".join(expected),
                "检索到的条款": "；".join(g or "?" for g in got),
                "命中": "是" if hit_idx else "否", "可引用": "是" if citable else "否",
                "第1段": docs[0].page_content.replace("\n", " ⏎ ")[:80] if docs else "",
            })
            print(f"{q['编号']} 命中={rows[-1]['命中']} 可引用={rows[-1]['可引用']} 期望={expected} 检索到={got}")
            if q["编号"] == "Q03":
                for i, d in enumerate(docs, 1):
                    print(f"    Q03 第{i}段：{d.page_content.strip().replace(chr(10), ' ⏎ ')[:90]}")

    n = len(rows)
    hit = sum(r["命中"] == "是" for r in rows)
    cit = sum(r["可引用"] == "是" for r in rows)
    shown = {k: rm.get(k) for k in ('search_method', 'top_k', 'reranking_enable')}
    if os.environ.get("TOP_K"):
        shown["top_k"] = int(os.environ["TOP_K"])
    print(f"\n检索设置：{json.dumps(shown, ensure_ascii=False)}")
    print(f"命中率：{hit}/{n}　可引用率：{cit}/{n}")
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
