"""生成评测题集审计、逐题数据与 owner 人工复核清单。

用法：
    python eval/audit_questions.py
    python eval/audit_questions.py --check   # CI/测试：校验已提交产物可复现

输出（默认 eval/audit/）：
    per_question.json          逐题审计数据（含词面/实体/近重复/溯源）
    AUDIT_REPORT.md            汇总审计报告
    REVIEW_CHECKLIST.md        给 owner 的简明人工复核表格
    review_checklist.json      人工复核清单机器可读版本
    FREEZE_RECORD.md           冻结记录（reviewed_by/at、整体确认依据、legacy/dev 状态）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.audit import (  # noqa: E402
    build_audit,
    build_review_checklist_json,
    render_audit_report,
    render_freeze_record,
    render_review_checklist,
)
from llm_compass.eval_schema import load_governed_dataset  # noqa: E402


def _resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def generate(dataset_path: Path, notes_dir: Path, out_dir: Path) -> dict[str, str]:
    dataset = load_governed_dataset(dataset_path)
    audit = build_audit(dataset, notes_dir)
    outputs = {
        "per_question.json": json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        "AUDIT_REPORT.md": render_audit_report(audit),
        "REVIEW_CHECKLIST.md": render_review_checklist(audit),
        "review_checklist.json": json.dumps(
            build_review_checklist_json(audit), ensure_ascii=False, indent=2
        )
        + "\n",
        "FREEZE_RECORD.md": render_freeze_record(audit),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (out_dir / name).write_text(content, encoding="utf-8")
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Compass 题集审计与复核清单生成")
    parser.add_argument("--dataset", default="eval/questions_governed.json")
    parser.add_argument("--notes-dir", default="notes")
    parser.add_argument("--out-dir", default="eval/audit")
    parser.add_argument("--check", action="store_true", help="只核对产物是否与磁盘一致")
    args = parser.parse_args(argv)

    dataset_path = _resolve(args.dataset)
    notes_dir = _resolve(args.notes_dir)
    out_dir = _resolve(args.out_dir)
    dataset = load_governed_dataset(dataset_path)
    audit = build_audit(dataset, notes_dir)
    if audit["summary"]["validation_errors"] or audit["summary"].get("split_leakage_errors"):
        print("题集 schema/gold/split 校验失败：", file=sys.stderr)
        for error in audit["summary"]["validation_errors"]:
            print(f"- {error}", file=sys.stderr)
        for error in audit["summary"].get("split_leakage_errors", []):
            print(f"- {error}", file=sys.stderr)
        return 2
    outputs = {
        "per_question.json": json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        "AUDIT_REPORT.md": render_audit_report(audit),
        "REVIEW_CHECKLIST.md": render_review_checklist(audit),
        "review_checklist.json": json.dumps(
            build_review_checklist_json(audit), ensure_ascii=False, indent=2
        )
        + "\n",
        "FREEZE_RECORD.md": render_freeze_record(audit),
    }
    if args.check:
        mismatched: list[str] = []
        for name, content in outputs.items():
            path = out_dir / name
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                mismatched.append(str(path))
        if mismatched:
            print("审计产物与磁盘不一致：", file=sys.stderr)
            for path in mismatched:
                print(f"- {path}", file=sys.stderr)
            return 1
        print("审计产物检查通过（与磁盘一致）")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (out_dir / name).write_text(content, encoding="utf-8")
    summary = audit["summary"]
    print(
        f"已生成审计产物到 {out_dir}：共 {summary['total_questions']} 题 "
        f"(legacy={summary['by_split']['legacy']}, dev={summary['by_split']['dev']}, "
        f"frozen={summary['by_split']['frozen']}); "
        f"待人工复核={sum(1 for row in audit['questions'] if row['review_status'] != 'human_reviewed')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
