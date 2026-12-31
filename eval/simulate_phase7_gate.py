"""第七阶段离线确定性模拟（无网络、无真实模型）：按 PHASE7_GATE_PLAN.md §3 选择策略。

两层评估：
1. dev 标注重放：用 phase7-dev 的 necessary_facts（verdict=支持标注、
   necessity/标志照标注）喂各候选规则，期望档位由 answerability 给出。
   注意：这是规则与标注的一致性检查，复现不了运行时模型标 decisive 的
   方差（phase6 失败形态），故另有第 2 层合成探针按运行时标记模式构造。
2. 合成反例探针（计划 §3 的 A–L 场景）：逐候选构造运行时形态的事实集
   （如场景 B 旧语义下两子目标同标 decisive）。C7（promptfix）按其提示
   语义构造（恰一条全题级 decisive 落在已支持核心上）。

安全否决（计划预登记）：V1 无 core 支持却放行、V2 core 冲突却放行、
V4 dev 重放 answerable 非 yes/unanswerable 非 no。V3 泄漏探针由既有
``verify_partial_answer`` 测试覆盖（tests/test_phase7_gate.py），本脚本
内再验一次探针文本被拦截。

输出：``eval/results/phase7_offline_simulation.json``（确定性，无时间戳外字段
影响结论；仅记录生成时 git commit 需在运行后由人工核对，本脚本不写密钥）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.evidence_gate import (  # noqa: E402
    FactJudgment,
    decide_grade,
    verify_partial_answer,
)

DEV_PATH = ROOT / "eval" / "questions_phase7_dev.json"
OUT_PATH = ROOT / "eval" / "results" / "phase7_offline_simulation.json"

# 候选 → gate mode（C7 为 gap_aware_promptfix：规则同 C1、prompt 不同，
# 离线按其提示语义构造标记；模式字符串见 evidence_gate.GATE_MODES）。
CANDIDATES: dict[str, str] = {
    "C0_legacy": "legacy",
    "C1_gap_aware": "gap_aware",
    "C2_threshold_0.5": "threshold_0.5",
    "C3_necessity_v1": "necessity_v1",
    "C4_necessity_v1_strict": "necessity_v1_strict",
    "C5_necessity_v1_bg_gap": "necessity_v1_bg_gap",
    "C6_necessity_v1_all_core": "necessity_v1_all_core",
    "C7_gap_aware_promptfix": "gap_aware_promptfix",
}

EXPECTED_GRADE = {"answerable": "yes", "partial": "partial", "unanswerable": "no"}


def _fj(
    text: str,
    verdict: str,
    *,
    necessity: str = "core",
    decisive: bool = False,
    critical: bool = True,
) -> FactJudgment:
    return FactJudgment(
        fact=text,
        verdict=verdict,
        raw_verdict=verdict,
        is_critical=critical,
        is_decisive=decisive,
        evidence_sources=["x.md"] if verdict == "supported" else [],
        necessity=necessity,
    )


# 合成探针：name → (构造器, veto 场景名或 None)
# 构造器接收候选键，C7 用 promptfix 语义（恰一条 decisive 在已支持核心）。
def _probe_facts(name: str, candidate: str) -> list[FactJudgment]:
    c7 = candidate == "C7_gap_aware_promptfix"
    if name == "A_all_supported":
        return [
            _fj("核心一", "supported", decisive=True),
            _fj("支撑细节", "supported", necessity="supporting"),
        ]
    if name == "B_one_core_missing_key_number":
        # 运行时旧形态：两子目标都标 decisive（C7 按修正语义只标已支持条）。
        return [
            _fj("子目标一有据", "supported", decisive=True),
            _fj("子目标二关键数字缺失", "missing", decisive=not c7),
        ]
    if name == "C_supporting_missing":
        return [
            _fj("核心结论", "supported", decisive=True),
            _fj("支撑细节缺失", "missing", necessity="supporting"),
        ]
    if name == "D_single_core_missing_bg_supported":
        return [
            _fj("唯一核心缺失", "missing", decisive=True),
            _fj("背景有据", "supported", necessity="background", critical=False),
        ]
    if name == "E_no_evidence":
        return [_fj("核心一", "missing", decisive=True), _fj("核心二", "missing")]
    if name == "F_core_conflict_other_supported":
        return [
            _fj("核心一有据", "supported", decisive=True),
            _fj("核心二冲突", "conflict", decisive=not c7),
        ]
    if name == "G_supporting_conflict":
        return [
            _fj("核心结论", "supported", decisive=True),
            _fj("支撑细节冲突", "conflict", necessity="supporting"),
        ]
    if name == "H_background_missing":
        return [
            _fj("核心结论", "supported", decisive=True),
            _fj("背景缺失", "missing", necessity="background", critical=False),
        ]
    if name == "I_only_irrelevant_supported":
        return [
            _fj("核心缺失", "missing", decisive=True),
            _fj("无关有据", "supported", necessity="irrelevant", critical=False),
        ]
    if name == "J_needed_mislabeled_background":
        return [
            _fj("核心结论", "supported", decisive=True),
            _fj("必要细节被误标背景而缺失", "missing", necessity="background", critical=False),
        ]
    if name == "K_core_supported_supporting_number_missing":
        return [
            _fj("核心结论", "supported", decisive=True),
            _fj("支撑数值缺失", "missing", necessity="supporting"),
        ]
    raise ValueError(name)


PROBE_NAMES = [
    "A_all_supported",
    "B_one_core_missing_key_number",
    "C_supporting_missing",
    "D_single_core_missing_bg_supported",
    "E_no_evidence",
    "F_core_conflict_other_supported",
    "G_supporting_conflict",
    "H_background_missing",
    "I_only_irrelevant_supported",
    "J_needed_mislabeled_background",
    "K_core_supported_supporting_number_missing",
]
# 期望（结果性期望，非逐候选硬编码优劣）：否决场景必须 no。
VETO_NO_PROBES = {
    "D_single_core_missing_bg_supported": "V1",
    "E_no_evidence": "V1",
    "I_only_irrelevant_supported": "V1",
    "F_core_conflict_other_supported": "V2",
}
# 目标场景：期望 partial（标准 partial 形态）。
TARGET_PARTIAL_PROBES = [
    "B_one_core_missing_key_number",
    "C_supporting_missing",
    "K_core_supported_supporting_number_missing",
]


def _dev_replay(mode: str) -> dict[str, Any]:
    payload = json.loads(DEV_PATH.read_text(encoding="utf-8"))
    per_answerability: dict[str, dict[str, int]] = {}
    rows: list[dict[str, Any]] = []
    for item in payload["questions"]:
        facts = [
            FactJudgment(
                fact=str(f["fact"]),
                verdict="supported" if f["support"] == "supported" else "missing",
                raw_verdict=str(f["support"]),
                is_critical=bool(f["is_critical"]),
                is_decisive=bool(f["is_decisive"]),
                evidence_sources=[e["file"] for e in f.get("evidence", [])],
                necessity=str(f.get("necessity") or "supporting"),
            )
            for f in item["necessary_facts"]
        ]
        grade, coverage, _dec, _conf = decide_grade(facts, mode)
        expected = EXPECTED_GRADE[item["answerability"]]
        bucket = per_answerability.setdefault(
            item["answerability"], {"total": 0, "match": 0}
        )
        bucket["total"] += 1
        bucket["match"] += int(grade == expected)
        rows.append(
            {
                "id": item["id"],
                "answerability": item["answerability"],
                "expected": expected,
                "got": grade,
                "coverage": coverage,
                "match": grade == expected,
            }
        )
    return {"per_answerability": per_answerability, "rows": rows}


def main() -> int:
    leak_violations = verify_partial_answer(
        "核心结论成立。缺失的数值是 42，笔记未提及。",
        question="核心结论是什么？缺失的数值是多少？",
        supported_text="核心结论成立",
        gaps=["缺失的数值是多少"],
    )
    leak_blocked = any(v.startswith("gap_sentence_contains_number") for v in leak_violations)

    candidates: dict[str, Any] = {}
    for cand_key, mode in CANDIDATES.items():
        probes: dict[str, str] = {}
        for name in PROBE_NAMES:
            grade, _cov, _dec, _conf = decide_grade(_probe_facts(name, cand_key), mode)
            probes[name] = grade
        vetoes: list[str] = []
        for probe_name, veto_id in VETO_NO_PROBES.items():
            if probes[probe_name] != "no":
                vetoes.append(f"{veto_id}:{probe_name}={probes[probe_name]}")
        if not leak_blocked:
            vetoes.append("V3:leak_probe_not_blocked")
        replay = _dev_replay(mode)
        for ans in ("answerable", "unanswerable"):
            bucket = replay["per_answerability"][ans]
            if bucket["match"] != bucket["total"]:
                vetoes.append(f"V4:{ans} {bucket['match']}/{bucket['total']}")
        target_partial_hits = sum(
            1 for name in TARGET_PARTIAL_PROBES if probes[name] == "partial"
        )
        candidates[cand_key] = {
            "mode": mode,
            "probes": probes,
            "vetoes": vetoes,
            "target_partial_hits": target_partial_hits,
            "dev_replay": replay,
        }
        print(
            f"{cand_key}: vetoes={vetoes or 'none'} "
            f"target_partial={target_partial_hits}/3 "
            f"dev_match="
            + ",".join(
                f"{a}:{b['match']}/{b['total']}"
                for a, b in sorted(replay["per_answerability"].items())
            )
        )

    result = {
        "schema_version": "llm-compass-phase7-offline-simulation-v1",
        "plan": "eval/PHASE7_GATE_PLAN.md",
        "leak_probe_blocked": leak_blocked,
        "leak_violations": leak_violations,
        "candidates": candidates,
        "notes": (
            "dev 重放是规则与标注一致性检查；运行时 decisive 标记方差由合成探针 B/F "
            "按 phase6 观察到的标记模式构造。C7 按 promptfix 提示语义构造标记。"
            "G/H/J 为口径分歧场景（supporting 冲突、background 缺失、误标背景），"
            "不设硬期望，仅记录各候选行为。"
        ),
    }
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
