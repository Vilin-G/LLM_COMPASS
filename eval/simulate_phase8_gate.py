"""第八阶段离线确定性探针汇总（无网络、无模型；预登记 §8）。

用合成证据块直接调用 ``assess_subgoals`` 逐场景断言，并把 phase8 两套题集的
necessary_facts 标注重放为状态机输入核对聚合档位。结果写
``eval/results/phase8_offline_probes.json``。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.config import Settings  # noqa: E402
from llm_compass.evidence_gate import assess_subgoals  # noqa: E402
from llm_compass.indexing import KEY_CHUNK_ID, assign_chunk_ids, load_and_split  # noqa: E402

OUT = ROOT / "eval" / "results" / "phase8_offline_probes.json"
BLOCKS = [
    {"source": "alpha.md", "content": "BM25 的 b 参数默认值是 0.75。HNSW 的 M 是 16，construction_ef 是 100。", "chunk_id": "chunk-alpha-1"},
    {"source": "beta.md", "content": "Chroma 默认距离函数是 L2。", "chunk_id": "chunk-beta-1"},
]


def _sg(sid, text, slot="槽位", scope="范围", rtype="text", necessity="necessary", candidate="", status="missing", chunk_id="", span=""):
    return {
        "subgoal_id": sid, "subgoal_text": text, "requested_slot": slot,
        "requested_type": rtype, "requested_scope": scope, "necessity": necessity,
        "candidate_answer": candidate, "status": status,
        "evidence_chunk_id": chunk_id, "evidence_span": span, "reason": "探针",
    }


def _sup_b(sid="s1"):
    return _sg(sid, "b 默认值是多少", slot="b默认值", scope="BM25", rtype="number", candidate="0.75", status="supported", chunk_id="chunk-alpha-1", span="BM25 的 b 参数默认值是 0.75")


def _run(subgoals, mode="subgoal_v1"):
    return assess_subgoals(json.dumps({"subgoals": subgoals}, ensure_ascii=False), evidence_blocks=BLOCKS, mode=mode)


def _detail(result, sid):
    for entry in result.subgoal_gate.get("subgoals", []):
        if entry.get("subgoal_id") == sid:
            return entry
    return {}


def _probes():
    rows = []

    def record(pid, expect, result, check):
        rows.append({"probe": pid, "expect": expect, "grade": result.grade, "whole_invalid": bool((result.subgoal_gate or {}).get("whole_invalid")), "fallback_reason": (result.subgoal_gate or {}).get("fallback_reason"), "decision_reason": result.decision_reason, "passed": bool(check(result))})

    sup2 = _sg("s2", "距离函数是什么", slot="距离函数", scope="Chroma", rtype="entity", candidate="L2", status="supported", chunk_id="chunk-beta-1", span="Chroma 默认距离函数是 L2")
    miss2 = _sg("s2", "实测最大值是多少", slot="实测最大值", scope="本项目实测")
    conf2 = _sg("s2", "冲突子目标是多少", slot="冲突槽位", scope="范围", status="conflict")
    bg_miss = _sg("s2", "背景细节是多少", slot="背景", scope="背景", necessity="background")
    record("P1", "yes", _run([_sup_b(), sup2]), lambda r: r.grade == "yes")
    record("P2", "partial", _run([_sup_b(), miss2]), lambda r: r.grade == "partial" and bool(r.gaps))
    record("P3", "partial", _run([_sup_b(), conf2]), lambda r: r.grade == "partial" and r.has_conflict)
    record("P4", "no", _run([_sg("s1", "问题一"), miss2]), lambda r: r.grade == "no")
    record("P5", "yes", _run([_sup_b(), bg_miss]), lambda r: r.grade == "yes")
    bg_sup = dict(sup2)
    bg_sup["necessity"] = "background"
    record("P6", "no", _run([_sg("s1", "必要缺失"), bg_sup]), lambda r: r.grade == "no")
    bad_span = _sup_b()
    bad_span["evidence_span"] = "b 参数默认值大约是 0.75"
    record("P7", "该子目标降级 missing", _run([bad_span, sup2]), lambda r: r.grade == "partial" and "span_not_contiguous" in _detail(r, "s1").get("validation_errors", []))
    bad_chunk = _sup_b()
    bad_chunk["evidence_chunk_id"] = "chunk-foreign"
    record("P8a", "chunk 不属于本次证据", _run([bad_chunk]), lambda r: "chunk_not_in_retrieval" in _detail(r, "s1").get("validation_errors", []))
    cross = _sup_b()
    cross["evidence_span"] = "Chroma 默认距离函数是 L2"
    cross["candidate_answer"] = "L2"
    cross["requested_type"] = "entity"
    record("P8b", "跨 chunk 引用", _run([cross]), lambda r: r.grade == "no" and "span_not_contiguous" in _detail(r, "s1").get("validation_errors", []))
    bad_num = _sup_b()
    bad_num["candidate_answer"] = "999"
    record("P9", "数值不在 span", _run([bad_num]), lambda r: "candidate_number_not_in_span" in _detail(r, "s1").get("validation_errors", []))
    bad_ent = _sg("s1", "距离是什么", slot="距离函数", scope="Chroma", rtype="entity", candidate="CosineXYZ", status="supported", chunk_id="chunk-beta-1", span="Chroma 默认距离函数是 L2")
    record("P10", "实体不在 span", _run([bad_ent]), lambda r: "candidate_not_in_span" in _detail(r, "s1").get("validation_errors", []))
    dup1 = _sg("s1", "M 是多少", slot="hnsw_m", scope="HNSW", rtype="number", candidate="16", status="supported", chunk_id="chunk-alpha-1", span="HNSW 的 M 是 16，construction_ef 是 100")
    dup2 = _sg("s2", "M 是多少", slot="hnsw_m", scope="HNSW", rtype="number", candidate="100", status="supported", chunk_id="chunk-alpha-1", span="HNSW 的 M 是 16，construction_ef 是 100")
    record("P11", "同槽冲突双双无效", _run([dup1, dup2]), lambda r: r.grade == "no" and all("duplicate_conflicting_subgoal" in _detail(r, s).get("validation_errors", []) for s in ("s1", "s2")))
    record("P12", "whole_invalid 解析失败", assess_subgoals("not json", evidence_blocks=BLOCKS, mode="subgoal_v1"), lambda r: bool(r.subgoal_gate.get("whole_invalid")))
    top = json.dumps({"grade": "yes", "subgoals": [_sup_b()]}, ensure_ascii=False)
    record("P12b", "whole_invalid 顶层 grade", assess_subgoals(top, evidence_blocks=BLOCKS, mode="subgoal_v1"), lambda r: bool(r.subgoal_gate.get("whole_invalid")))
    record("P13", "whole_invalid 无必要子目标", _run([dict(bg_miss, subgoal_id="s1")]), lambda r: bool(r.subgoal_gate.get("whole_invalid")))
    many = [_sg(f"s{i}", f"子目标{i}", slot=f"槽位{i}") for i in range(9)]
    record("P13b", "whole_invalid 超上限", _run(many), lambda r: bool(r.subgoal_gate.get("whole_invalid")))
    record("P15", "strict 整输出无效", _run([bad_num], mode="subgoal_v1_strict"), lambda r: bool(r.subgoal_gate.get("whole_invalid")))
    return rows


def _replay_sets(settings):
    chunks = assign_chunk_ids(load_and_split(settings))
    expected = {"answerable": "yes", "partial": "partial", "unanswerable": "no"}
    out = {}
    all_blocks = [
        {"source": str(d.metadata.get("source", "")), "content": d.page_content, "chunk_id": str(d.metadata.get(KEY_CHUNK_ID, ""))}
        for d in chunks
    ]
    for label, fname in (("phase8_dev", "questions_phase8_dev.json"), ("phase8_acceptance", "questions_phase8_acceptance.json")):
        items = json.loads((ROOT / "eval" / fname).read_text(encoding="utf-8"))["questions"]
        results = []
        for item in items:
            subgoals = []
            for idx, fact in enumerate(item.get("necessary_facts") or [], start=1):
                necessity = "necessary" if fact.get("necessity") in ("core", "supporting") else "background"
                if fact.get("support") == "supported":
                    entry = fact["evidence"][0]
                    hits = [d for d in chunks if d.metadata.get("source") == entry["file"] and entry["span"] in d.page_content]
                    subgoals.append({"subgoal_id": f"s{idx}", "subgoal_text": fact["fact"], "requested_slot": fact.get("id", ""), "requested_type": "text", "requested_scope": "题集标注", "necessity": necessity, "candidate_answer": fact["fact"], "status": "supported", "evidence_chunk_id": str(hits[0].metadata[KEY_CHUNK_ID]) if hits else "", "evidence_span": entry["span"], "reason": "题集标注重放"})
                else:
                    subgoals.append({"subgoal_id": f"s{idx}", "subgoal_text": fact["fact"], "requested_slot": fact.get("id", ""), "requested_type": "text", "requested_scope": "题集标注", "necessity": necessity, "candidate_answer": "", "status": "missing", "evidence_chunk_id": "", "evidence_span": "", "reason": "题集标注重放"})
            gold_files = {g["file"] for g in item.get("gold") or []}
            gold_spans = {g["span"] for g in item.get("gold") or []}
            scoped = [b for b in all_blocks if b["source"] in gold_files and any(s in b["content"] for s in gold_spans)] or all_blocks
            assessment = assess_subgoals(json.dumps({"subgoals": subgoals}, ensure_ascii=False), evidence_blocks=scoped, mode="subgoal_v1")
            results.append({"id": item["id"], "answerability": item["answerability"], "expected_grade": expected[item["answerability"]], "replay_grade": assessment.grade, "matched": assessment.grade == expected[item["answerability"]]})
        out[label] = {"total": len(results), "matched": sum(1 for r in results if r["matched"]), "rows": results}
    return out


def main() -> int:
    probes = _probes()
    replay = _replay_sets(Settings.offline(notes_dir=ROOT / "notes"))
    payload = {"schema_version": "llm-compass-phase8-offline-probes-v1", "probes_total": len(probes), "probes_passed": sum(1 for r in probes if r["passed"]), "probes": probes, "sets_replay": replay, "note": "离线确定性探针与标注重放；不调用任何模型，不代表真实判定表现。"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"probes passed {payload['probes_passed']}/{payload['probes_total']}")
    for label, data in replay.items():
        print(f"{label}: matched {data['matched']}/{data['total']}")
    print(f"wrote {OUT}")
    return 0 if payload["probes_passed"] == payload["probes_total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
