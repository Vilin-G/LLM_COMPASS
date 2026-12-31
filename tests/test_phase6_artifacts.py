"""第六阶段题集与演示产物校验（离线、无 API）。"""

from __future__ import annotations

import json
from pathlib import Path

from llm_compass.config import Settings
from llm_compass.eval_schema import validate_governed_questions
from llm_compass.indexing import load_and_split
import eval.build_phase6_dev as builder

ROOT = Path(__file__).resolve().parent.parent


def test_phase6_dev_dataset_governance():
    payload = json.loads(
        (ROOT / "eval" / "questions_phase6_dev.json").read_text(encoding="utf-8")
    )
    assert payload["dataset_version"] == "phase6-dev-v1"
    items = payload["questions"]
    assert len(items) == 18
    by_answerability = {}
    for item in items:
        by_answerability[item["answerability"]] = by_answerability.get(item["answerability"], 0) + 1
    assert by_answerability == {"answerable": 7, "partial": 5, "unanswerable": 6}
    assert all(i["review_status"] == "machine_reviewed" for i in items)
    assert all(i["split"] == "dev" for i in items)
    assert validate_governed_questions(items, ROOT / "notes") == []
    chunks = load_and_split(Settings.offline())
    assert builder._check_facts(items, chunks) == []
    errors, max_sim, _pair = builder._check_isolation(items)
    assert errors == []
    assert max_sim < 0.8


def test_phase6_incremental_demo_artifact():
    path = ROOT / "eval" / "results" / "phase6_incremental_demo.json"
    if not path.exists():
        return  # 演示产物由 eval/demo_phase6_incremental.py 生成，可选提交
    payload = json.loads(path.read_text(encoding="utf-8"))
    steps = {s["step"]: s for s in payload["steps"]}
    assert steps["initial_build"]["chunk_count"] == 130
    assert steps["no_change_refresh"]["embedded_documents_delta"] == 0
    modify = steps["modify_one_file"]
    assert modify["incremental"] is True
    assert modify["embedded_documents_delta"] == modify["chunks_added"]
    assert modify["embedded_documents_delta"] < modify["chunk_count"]
    delete = steps["delete_one_file"]
    assert delete["embedded_documents_delta"] == 0
    assert delete["chunks_deleted"] > 0
