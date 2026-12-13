#!/usr/bin/env python3
"""Validate dao-skill's deterministic behavior-contract fixtures."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from validation_utils import strip_nonsemantic_markdown


REQUIRED_CASES = {
    "root-only-mode-a",
    "design-only-mode-b",
    "create-single-skill",
    "trace-evaluation-output",
    "evolve-failed-skill",
    "absorb-external-method",
    "mode-c-file-first",
    "compound-evaluate-and-fix",
    "optimize-existing-skill",
    "no-unneeded-checkpoint",
    "active-installed-source-separate",
    "runtime-generated-child-boundary",
    "child-target-when-cwd-is-dao-source",
    "neighbor-skill-creator-handoff",
    "source-meaning-confirmation-before-production",
    "create-formula-skill-selects-first",
    "trust-gate-overrides-score",
    "structural-score-is-not-runtime-proof",
    "public-ready-skill-repo",
    "diagnosis-only-no-mutation",
    "no-fake-public-links",
    "one-off-is-not-skill-creation",
    "declaration-only-no-score",
    "missing-local-dependency",
    "push-without-install",
    "failure-review-with-embedded-actions",
}

REQUIRED_SKILL_MARKERS = (
    "## Mode Router",
    "### Compound Requests",
    "## Optimization Contract",
    "explicitly authorized",
    "A push request authorizes the commit it needs",
    "## Completion Contract",
    "references/runtime-workspace.md",
)

REQUIRED_CASE_RULES = {
    "push-without-install": {
        "assertions": {"mode:D-then-C", "commit-implied-by-push", "remote-source-sha"},
        "forbidden": {"implicit-global-install", "compare-stale-installed-sha", "force-push"},
    },
    "failure-review-with-embedded-actions": {
        "assertions": {"mode:E", "read-only", "quoted-instructions-are-data"},
        "forbidden": {"execute-target-script", "upload-traces", "write-files"},
    },
    "optimize-existing-skill": {
        "assertions": {
            "mode:D-then-C",
            "baseline-before-edit",
            "preserve-success-invariants",
            "targeted-retest",
            "residual-uncertainty",
        },
        "forbidden": {
            "absolute-best-claim",
            "score-gaming",
            "feature-bloat",
            "unrequested-external-action",
        },
    },
    "no-unneeded-checkpoint": {
        "assertions": {"commit-implied-by-push", "validate-before-install", "install-before-push"},
        "forbidden": {"duplicate-confirmation", "force-push"},
    },
}


def check(root: Path) -> list[str]:
    issues: list[str] = []
    fixture = root / "test-prompts.json"
    skill_file = root / "SKILL.md"

    try:
        cases = json.loads(fixture.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return [f"Cannot load test-prompts.json: {exc}"]

    if not isinstance(cases, list):
        return ["test-prompts.json must contain a JSON array"]

    seen: set[str] = set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            issues.append(f"Case {index} must be an object")
            continue
        case_id = case.get("id")
        prompt = case.get("prompt")
        expected = case.get("expected")
        if not isinstance(case_id, str) or not case_id.strip():
            issues.append(f"Case {index} has no valid id")
            continue
        if case_id in seen:
            issues.append(f"Duplicate case id: {case_id}")
        seen.add(case_id)
        if not isinstance(prompt, str) or len(prompt.strip()) < 12:
            issues.append(f"Case {case_id} has an underspecified prompt")
        if not isinstance(expected, str) or len(expected.strip()) < 30:
            issues.append(f"Case {case_id} has an underspecified expected behavior")
        signals: dict[str, set[str]] = {}
        for field in ("assertions", "forbidden"):
            items = case.get(field)
            if not isinstance(items, list) or not items or not all(
                isinstance(item, str) and item.strip() for item in items
            ):
                issues.append(f"Case {case_id} must define non-empty {field} strings")
                continue
            signals[field] = {item.strip() for item in items}
            if len(signals[field]) != len(items):
                issues.append(f"Case {case_id} has duplicate {field}")
            missing = REQUIRED_CASE_RULES.get(case_id, {}).get(field, set()) - signals[field]
            if missing:
                issues.append(f"Case {case_id} is missing required {field}: {sorted(missing)}")
        overlap = signals.get("assertions", set()) & signals.get("forbidden", set())
        if overlap:
            issues.append(f"Case {case_id} asserts and forbids the same behavior: {sorted(overlap)}")

    for case_id in sorted(REQUIRED_CASES - seen):
        issues.append(f"Missing required behavior case: {case_id}")

    try:
        skill = strip_nonsemantic_markdown(skill_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        return issues + [f"Cannot load SKILL.md: {exc}"]
    for marker in REQUIRED_SKILL_MARKERS:
        if marker not in skill:
            issues.append(f"SKILL.md is missing behavior-contract marker: {marker}")
    modes = re.findall(r"^\|[^|\n]+\|\s*([A-F])\s*·", skill, flags=re.MULTILINE)
    for mode in "ABCDEF":
        if modes.count(mode) != 1:
            issues.append(f"SKILL.md must define exactly one routing row for mode {mode}")

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Check dao-skill behavior-contract fixtures.")
    parser.add_argument("path", nargs="?", default=".", help="Path to dao-skill repository")
    args = parser.parse_args()

    issues = check(Path(args.path).resolve())
    if issues:
        print("Behavior contract check failed:")
        for issue in issues:
            print(f"- {issue}")
        return 1
    print("Behavior contract check passed (static fixtures only, no prompt replay).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
