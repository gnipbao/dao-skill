#!/usr/bin/env python3
"""Check that dao-skill's evaluation contract is internally consistent."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from validation_utils import strip_nonsemantic_markdown


EXPECTED_WEIGHTS = {
    "根问题与适用性": 15,
    "流程可靠性": 20,
    "结果有效性": 20,
    "边界与可信披露": 10,
    "规范与维护性": 10,
    "组合与交接能力": 10,
    "证据与验证闭环": 10,
    "可进化性": 5,
}
LEVELS = ("E0", "E1", "E2", "E3", "E4")
GATES = ("PASS", "CONDITIONAL", "FAIL", "UNKNOWN", "N/A")


def score_review(
    level: str,
    gates: list[str],
    scores: list[int],
    *,
    high_risk: bool = False,
    human_reviewed: bool = False,
) -> tuple[int | None, str]:
    """Apply the rubric to supplied judgments. The reviewer owns the evidence."""
    if level not in LEVELS or len(gates) != 5 or any(gate not in GATES for gate in gates):
        raise ValueError("Supply an evidence level and all five Trust ratings")
    if level == "E0":
        if scores:
            raise ValueError("E0 is declaration only. Omit numeric scores")
        return None, "拒绝（Trust FAIL）" if "FAIL" in gates else "仅定位"
    if len(scores) != len(EXPECTED_WEIGHTS):
        raise ValueError("Supply all eight scores in rubric order")
    for (name, maximum), score in zip(EXPECTED_WEIGHTS.items(), scores):
        if level == "E1" and name in {"流程可靠性", "结果有效性"}:
            maximum = 15
        if type(score) is not int or not 0 <= score <= maximum:
            raise ValueError(f"{level} {name} must be an integer from 0 to {maximum}")

    total = sum(scores)
    if "FAIL" in gates:
        return total, "拒绝（Trust FAIL）"
    if "UNKNOWN" in gates or all(gate == "N/A" for gate in gates):
        return total, "评估不完整"
    if level == "E1":
        return total, "结构估分"
    if total < 70:
        return total, "不可发布"
    if total < 85:
        return total, "MVP（限定环境）"
    if level == "E2" or (high_risk and level != "E4" and not human_reviewed):
        return total, "可发布候选"
    if total >= 95 and "CONDITIONAL" not in gates:
        return total, "标杆候选"
    return total, "已验证可发布"


REQUIRED_RUBRIC_MARKERS = [
    "## 0. Evaluation Mode And Evidence Level",
    "## 1. Trust Gate",
    "## 2. Scorecard",
    "## 3. Verdict Rules",
    "Permission scope",
    "Sensitive data",
    "Input and action safety",
    "Dependencies and provenance",
    "Environment fitness",
    "E1 -> structural estimate only",
    "Trust `FAIL` -> reject",
]

REQUIRED_SKILL_MARKERS = [
    "evidence level -> Trust Gate -> 100-point score",
    "Trust is a hard gate",
    "scripts/evaluation_check.py",
]


def extract_weights(text: str) -> dict[str, int]:
    weights: dict[str, int] = {}
    pattern = re.compile(r"^([^\n：:]+)[：:]0-(\d+)\s*$", re.MULTILINE)
    for label, maximum in pattern.findall(text):
        label = label.strip()
        if label in EXPECTED_WEIGHTS:
            weights[label] = int(maximum)
    table_pattern = re.compile(r"^\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|\s*$", re.MULTILINE)
    for label, maximum in table_pattern.findall(text):
        label = label.strip()
        if label in EXPECTED_WEIGHTS:
            weights[label] = int(maximum)
    return weights


def check(root: Path) -> list[str]:
    issues: list[str] = []
    skill_path = root / "SKILL.md"
    rubric_path = root / "references" / "evaluation-rubric.md"

    for path in (skill_path, rubric_path):
        if not path.is_file():
            issues.append(f"Missing required file: {path.relative_to(root)}")
    if issues:
        return issues

    skill = strip_nonsemantic_markdown(skill_path.read_text(encoding="utf-8"))
    rubric = strip_nonsemantic_markdown(rubric_path.read_text(encoding="utf-8"))

    for rel, text, markers in (
        ("SKILL.md", skill, REQUIRED_SKILL_MARKERS),
        ("references/evaluation-rubric.md", rubric, REQUIRED_RUBRIC_MARKERS),
    ):
        for marker in markers:
            if marker not in text:
                issues.append(f"Missing evaluation marker in {rel}: {marker}")

    weights = extract_weights(rubric)
    if weights != EXPECTED_WEIGHTS:
        issues.append(
            "Score weights in references/evaluation-rubric.md differ from the canonical "
            f"weights: {weights}"
        )
    elif sum(weights.values()) != 100:
        issues.append(
            "Score weights in references/evaluation-rubric.md sum to "
            f"{sum(weights.values())}, not 100"
        )

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check dao-skill evaluation weights, gates, and evidence rules."
    )
    parser.add_argument("path", nargs="?", default=".", help="Path to dao-skill folder")
    parser.add_argument("--level", choices=LEVELS, help="calculate a constrained verdict from a review")
    parser.add_argument(
        "--gates", choices=GATES, nargs=5, metavar="RATING",
        help="permission, data, input, provenance, environment. Ratings: " + ", ".join(GATES),
    )
    parser.add_argument(
        "--scores", type=int, nargs=8, metavar="N",
        help="eight scores in rubric order (max 15 20 20 10 10 10 10 5), omitted for E0",
    )
    parser.add_argument("--high-risk", action="store_true", help="require E4 or human review above candidate")
    parser.add_argument("--human-reviewed", action="store_true", help="explicit human checkpoint completed")
    args = parser.parse_args()

    if args.level or args.gates or args.scores or args.high_risk or args.human_reviewed:
        try:
            total, verdict = score_review(
                args.level, args.gates or [], args.scores or [],
                high_risk=args.high_risk, human_reviewed=args.human_reviewed,
            )
        except ValueError as exc:
            parser.error(str(exc))
        display = f"{total}/100" if total is not None else "unscored"
        print(f"{args.level} | {display} | {verdict}")
        return 0

    root = Path(args.path).resolve()
    issues = check(root)
    if issues:
        print("Evaluation check failed:")
        for issue in issues:
            print(f"- {issue}")
        return 1
    print("Evaluation check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
