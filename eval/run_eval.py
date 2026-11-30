"""检索命中率评测脚本。

用法：
    python eval/run_eval.py                 # 自动选择检索方式
    python eval/run_eval.py --k 3
    python eval/run_eval.py --out eval/baseline.json
    python eval/run_eval.py --quiet         # 只看一行一条的简版

判命中规则：top-k 的任意一个 chunk 中包含该题的 gold_span，即记为命中。
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import jieba  # noqa: E402


def load_questions(path="eval/questions.json"):
    path = ROOT / path
    return json.loads(path.read_text(encoding="utf-8"))


def rank_in(docs, span):
    """gold_span 在第几条出现，1 起始；没出现返回 None。"""
    return next((i + 1 for i, doc in enumerate(docs) if span in doc.page_content), None)


def preview(text, limit=60):
    flat = " ".join(text.split())
    return flat[:limit] + ("…" if len(flat) > limit else "")


def pick_retriever(vector_store, split_docs, bm25, k, mode="auto"):
    """auto: 有 retrieve_documents 就用混合，否则纯向量。"""

    def vector_retriever(q, rank_trace=None):
        return vector_store.similarity_search(q, k=k)

    def hybrid_retriever(q, rank_trace=None):
        return app.retrieve_documents(
            q, split_docs, bm25, vector_store, k=k, rank_trace=rank_trace
        )

    if mode == "vector":
        return "vector", vector_retriever
    if mode == "hybrid":
        if not hasattr(app, "retrieve_documents"):
            raise SystemExit("app.py 里没有 retrieve_documents，不能跑 hybrid 模式")
        return "hybrid", hybrid_retriever
    if hasattr(app, "retrieve_documents"):
        return "hybrid", hybrid_retriever
    return "vector", vector_retriever


def summarize(rows):
    buckets = defaultdict(lambda: {"hit": 0, "total": 0, "failed": []})
    for row in rows:
        bucket = buckets[row["type"]]
        bucket["total"] += 1
        if row["hit"]:
            bucket["hit"] += 1
        else:
            bucket["failed"].append(row["id"])
    return buckets


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--mode", choices=["auto", "vector", "hybrid"], default="auto")
    parser.add_argument("--questions", default="eval/questions.json")
    parser.add_argument("--out", default=None)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    questions = load_questions(args.questions)
    embeddings = app.build_embeddings()
    split_docs = app.load_and_split()
    vector_store = app.get_vector_store(split_docs, embeddings)
    bm25 = app.build_bm25(split_docs)

    mode, retrieve = pick_retriever(
        vector_store, split_docs, bm25, args.k, mode=args.mode
    )

    rows = []
    for item in questions:
        question = item["question"]
        span = item["gold_span"]
        rank_trace = {} if mode == "hybrid" else None
        docs = retrieve(question, rank_trace=rank_trace)
        final_rank = rank_in(docs, span)
        hit = final_rank is not None
        sources = [doc.metadata.get("source") for doc in docs]

        gold_vector_rank = None
        gold_bm25_rank = None
        if mode == "hybrid":
            gold_vector_rank = rank_in(rank_trace["vector_docs"], span)
            gold_bm25_rank = rank_in(rank_trace["bm25_docs"], span)

        retrieved = [
            {
                "rank": i + 1,
                "source": doc.metadata.get("source"),
                "hit": span in doc.page_content,
                "preview": preview(doc.page_content),
                "vector_rank": (
                    rank_trace["vector_rank"].get(doc.page_content)
                    if rank_trace is not None
                    else None
                ),
                "bm25_rank": (
                    rank_trace["bm25_rank"].get(doc.page_content)
                    if rank_trace is not None
                    else None
                ),
            }
            for i, doc in enumerate(docs)
        ]

        rows.append(
            {
                "id": item["id"],
                "type": item["type"],
                "question": question,
                "gold_file": item["gold_file"],
                "gold_span": span,
                "hit": hit,
                "final_rank": final_rank,
                "gold_vector_rank": gold_vector_rank,
                "gold_bm25_rank": gold_bm25_rank,
                "sources": sources,
                "retrieved": retrieved,
            }
        )

        if args.quiet:
            print(f"{item['id']} [{'HIT ' if hit else 'MISS'}] {item['type']:<8} {sources}")
            continue

        print(f"\n{item['id']} [{'HIT ' if hit else 'MISS'}] {item['type']}")
        print(f"  问题: {question}")
        print(f"  期望: {item['gold_file']} :: {span}")
        if mode == "hybrid":
            print(
                f"  gold名次: 向量 {gold_vector_rank} | "
                f"BM25 {gold_bm25_rank} | 最终 {final_rank}"
            )
        else:
            print(f"  名次: 向量 {final_rank}")
        for row in retrieved:
            mark = "✓" if row["hit"] else "✗"
            print(f"  {row['rank']}. {row['source']}  {mark}  {row['preview']}")

    buckets = summarize(rows)
    total_hit = sum(r["hit"] for r in rows)

    print()
    print("检索命中率（hit@k，只判 chunk 是否包含 gold_span，不含答案评估）")
    print(f"检索方式: {mode}    top_k: {args.k}    语料 chunk: {vector_store._collection.count()}")
    for name in ("keyword", "semantic", "both"):
        bucket = buckets[name]
        rate = bucket["hit"] / bucket["total"] * 100 if bucket["total"] else 0
        failed = " 失败题号: " + ", ".join(bucket["failed"]) if bucket["failed"] else ""
        print(f"{name:<8} {bucket['hit']}/{bucket['total']}  ({rate:.1f}%){failed}")
    print(f"{'total':<8} {total_hit}/{len(rows)}  ({total_hit / len(rows) * 100:.1f}%)  hit@{args.k}")

    if args.out:
        payload = {
            "mode": mode,
            "k": args.k,
            "corpus_chunks": vector_store._collection.count(),
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "total_hit": total_hit,
            "total": len(rows),
            "by_type": {
                name: {"hit": buckets[name]["hit"], "total": buckets[name]["total"]}
                for name in ("keyword", "semantic", "both")
            },
            "results": rows,
        }
        out_path = ROOT / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n结果已保存: {out_path}")


if __name__ == "__main__":
    main()
