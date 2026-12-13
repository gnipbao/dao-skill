#!/usr/bin/env python3
"""Regression tests for validator bypasses and publication evidence."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import behavior_contract_check
import evaluation_check
import evolution_check
import repository_check
from quality_check import catalog_selection_warning, check_skill, engine_nesting, skill_warnings


SOURCE = Path(__file__).resolve().parents[1]
FRONTMATTER = (
    "---\nname: action-list\n"
    "description: Extract explicitly agreed actions and owners from meeting notes for project "
    "handoffs. Use when the user asks for actionable minutes.\n---\n"
)
WORKFLOW = (
    "## Workflow\nExtract tasks.\n## Boundaries\nDo not send reminders.\n"
    "## Quality Standard\nCompare each owner with the source.\n"
)


class ValidatorRegressionTests(unittest.TestCase):
    def test_frontmatter_rejects_non_text_and_unclosed_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "SKILL.md"
            for value in ("# comment", '"unclosed', "'unclosed", "extract: when asked", "null", "[a, b]"):
                with self.subTest(value=value):
                    skill.write_text(
                        f"---\nname: notes\ndescription: {value}\n---\n" + WORKFLOW, encoding="utf-8"
                    )
                    self.assertTrue(check_skill(root))
            for value in ('"Meeting: #1" # note', "'It''s a meeting: #1'", ">- # note\n  first\n\n  next"):
                with self.subTest(value=value):
                    skill.write_text(
                        f"---\nname: notes\ndescription: {value}\n---\n" + WORKFLOW, encoding="utf-8"
                    )
                    self.assertEqual(check_skill(root), [])

    def test_concise_trigger_and_resources_with_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "SKILL.md"
            description = "从会议记录提取待办、时间和负责人。只写会议摘要时不使用。"
            body = WORKFLOW + "Read `references/action list.md` and [rules](references/rules.md?raw=1)."
            header = f"---\nname: action-items\ndescription: >-\n  {description}\n---\n"
            skill.write_text(header + body, encoding="utf-8")
            self.assertEqual(len(check_skill(root)), 2)
            (root / "references").mkdir()
            for name in ("action list.md", "rules.md"):
                (root / "references" / name).write_text("rules", encoding="utf-8")
            self.assertEqual(check_skill(root), [])
            self.assertTrue(skill_warnings(root))
            skill.write_text(header.replace(description, "") + body, encoding="utf-8")
            self.assertTrue(any("must not be empty" in issue for issue in check_skill(root)))

    def test_verdict_constrained_by_trust_evidence_and_risk(self) -> None:
        gates = ["PASS"] * 5
        maximum = list(evaluation_check.EXPECTED_WEIGHTS.values())
        review = evaluation_check.score_review
        self.assertEqual(review("E0", ["UNKNOWN"] * 5, []), (None, "仅定位"))
        with self.assertRaises(ValueError):
            review("E0", gates, maximum)
        with self.assertRaises(ValueError):
            review("E1", gates, maximum)
        self.assertEqual(review("E1", gates, [15, 15, 15, 10, 10, 10, 10, 5]), (90, "结构估分"))
        self.assertEqual(review("E2", gates, maximum), (100, "可发布候选"))
        self.assertEqual(review("E3", gates, maximum, high_risk=True), (100, "可发布候选"))
        self.assertEqual(
            review("E3", gates, maximum, high_risk=True, human_reviewed=True), (100, "标杆候选")
        )
        self.assertEqual(review("E4", gates, maximum, high_risk=True), (100, "标杆候选"))
        for gate, verdict in (
            ("FAIL", "拒绝（Trust FAIL）"), ("UNKNOWN", "评估不完整"),
            ("CONDITIONAL", "已验证可发布"), ("PASS", "标杆候选"),
        ):
            self.assertEqual(review("E3", [gate] + gates[1:], maximum), (100, verdict))
        self.assertEqual(
            review("E4", ["UNKNOWN", "FAIL", *gates[2:]], maximum)[1], "拒绝（Trust FAIL）"
        )
        for bad in (maximum[:-1], [16, *maximum[1:]], [-1, *maximum[1:]]):
            with self.assertRaises(ValueError):
                review("E3", gates, bad)

    def test_review_bands_and_published_example(self) -> None:
        review = evaluation_check.score_review
        for points, expected in (
            (69, "不可发布"), (70, "MVP（限定环境）"), (84, "MVP（限定环境）"),
            (85, "已验证可发布"), (94, "已验证可发布"), (95, "标杆候选"),
        ):
            left = points
            scores = []
            for maximum in evaluation_check.EXPECTED_WEIGHTS.values():
                scores.append(min(left, maximum))
                left -= scores[-1]
            self.assertEqual(review("E3", ["PASS"] * 5, scores), (points, expected))

        text = (SOURCE / "examples" / "evaluate-existing-skill.md").read_text(encoding="utf-8")
        level = re.search(r"评估模式：(E\d)", text)[1]
        gates = re.findall(r"^.+?：(PASS|FAIL|UNKNOWN|CONDITIONAL|N/A)；", text, re.MULTILINE)
        scores = [int(re.search(label + r"：(\d+)/" + str(limit), text)[1])
                  for label, limit in evaluation_check.EXPECTED_WEIGHTS.items()]
        total, verdict = review(level, gates, scores)
        self.assertIn(f"总分：{total}/100", text)
        self.assertIn(f"最终判定：{verdict}", text)

    def test_empty_headings_and_mismatched_fences_are_not_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "SKILL.md"
            skill.write_text(
                FRONTMATTER + "## Workflow\n<!-- do it -->\n## Boundaries\n## Quality Standard\n",
                encoding="utf-8",
            )
            self.assertEqual(len(check_skill(root)), 3)
            for fence in ("~~~md\ntext\n", "````md\ntext\n```\n", "~~~\n```\n"):
                skill.write_text(FRONTMATTER + WORKFLOW + fence, encoding="utf-8")
                self.assertTrue(any("Unbalanced" in issue for issue in check_skill(root)))
            skill.write_text(
                FRONTMATTER + WORKFLOW + "\nInline ```code```.\n````md\n```\n````\n",
                encoding="utf-8",
            )
            self.assertEqual(check_skill(root), [])

    def test_local_resources_checked_both_directions_and_only_in_live_prose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "SKILL.md"
            body = (
                FRONTMATTER + WORKFLOW + "Read [rules](./references/rules.md#start). "
                "Then run `python3 scripts/check.py`.\n"
                "<!-- `references/comment.md` -->\n~~~md\n`references/sample.md`\n~~~\n"
            )
            skill.write_text(body, encoding="utf-8")
            issues = check_skill(root)
            self.assertEqual(len(issues), 2, issues)
            for rel in ("references/rules.md", "scripts/check.py"):
                self.assertTrue(any(rel in issue for issue in issues))
                (root / rel).parent.mkdir()
                (root / rel).write_text("data", encoding="utf-8")
            self.assertEqual(check_skill(root), [])
            skill.write_text(body.replace("[rules](./references/rules.md#start)", "the rules"), encoding="utf-8")
            self.assertTrue(any("not linked" in issue for issue in check_skill(root)))
            skill.write_text(body + "\nOpen `references/../../other.md`.\n", encoding="utf-8")
            self.assertTrue(any("unsafe" in issue.lower() for issue in check_skill(root)))

    def test_bad_prompt_fixture_returns_issues_instead_of_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = (SOURCE / "SKILL.md").read_text(encoding="utf-8")
            (root / "SKILL.md").write_text("~~~md\n" + skill + "\n~~~", encoding="utf-8")
            cases = json.loads((SOURCE / "test-prompts.json").read_text(encoding="utf-8"))
            cases[0]["assertions"] = [{}]
            cases[1]["forbidden"] = ["write-files", "write-files"]
            (root / "test-prompts.json").write_text(json.dumps(cases), encoding="utf-8")
            issues = behavior_contract_check.check(root)
            self.assertTrue(any("assertions" in issue for issue in issues))
            self.assertTrue(any("duplicate" in issue.lower() and "forbidden" in issue for issue in issues))
            self.assertTrue(any("SKILL.md" in issue for issue in issues))

    def test_mode_row_must_be_live_and_unique(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test-prompts.json").write_bytes((SOURCE / "test-prompts.json").read_bytes())
            skill = (SOURCE / "SKILL.md").read_text(encoding="utf-8")
            row = next(line for line in skill.splitlines() if "| D · 评估 |" in line)
            for replacement in (f"<!-- {row} -->", row + "\n" + row):
                (root / "SKILL.md").write_text(skill.replace(row, replacement), encoding="utf-8")
                self.assertTrue(any("mode D" in issue for issue in behavior_contract_check.check(root)))

    def test_generation_example_is_a_valid_standalone_skill(self) -> None:
        template = (SOURCE / "references" / "skill-generation-template.md").read_text(encoding="utf-8")
        example = re.search(r"^```md\n(---\n.*?\n)```$", template, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(example)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(example.group(1), encoding="utf-8")
            self.assertEqual(check_skill(root), [])
            self.assertIn("待确认", example.group(1))

    def test_quality_markers_inside_fence_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                """---
name: fenced-only
description: This is a deliberately long trigger description used only to validate fenced Markdown handling in the quality checker.
---
# Fenced Only
```md
## Workflow
## Boundaries
## Quality Standard
```
""",
                encoding="utf-8",
            )
            issues = check_skill(root)
            self.assertTrue(any("workflow/process" in issue for issue in issues))
            self.assertTrue(any("boundaries/anti-patterns" in issue for issue in issues))

    def test_evolution_markers_inside_fence_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, markers in evolution_check.REQUIRED_MARKERS.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("```md\n" + "\n".join(markers) + "\n```\n", encoding="utf-8")
            issues = evolution_check.check_markers(root)
            self.assertTrue(issues)

    def test_evaluation_markers_inside_fence_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "references").mkdir()
            (root / "SKILL.md").write_text(
                "```md\n" + "\n".join(evaluation_check.REQUIRED_SKILL_MARKERS) + "\n```\n",
                encoding="utf-8",
            )
            rubric_markers = "\n".join(evaluation_check.REQUIRED_RUBRIC_MARKERS)
            weights = "\n".join(
                f"{name}：0-{maximum}" for name, maximum in evaluation_check.EXPECTED_WEIGHTS.items()
            )
            (root / "references" / "evaluation-rubric.md").write_text(
                f"```md\n{rubric_markers}\n{weights}\n```\n", encoding="utf-8"
            )
            self.assertTrue(evaluation_check.check(root))

    def test_repository_scans_index_blob_not_only_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            path = root / "README.md"
            staged_secret = "sk-" + "A" * 24
            path.write_text(staged_secret, encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
            path.write_text("clean worktree", encoding="utf-8")

            variants = repository_check.content_variants(root, "README.md", cached=True)
            by_origin = {origin: data.decode("utf-8") for origin, data in variants}
            self.assertEqual(by_origin["index"], staged_secret)
            self.assertEqual(by_origin["worktree"], "clean worktree")

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[1] / ".gitignore").is_file(),
        "installed packages do not ship .gitignore",
    )
    def test_gitignore_allowlist_keeps_workspace_out_of_publication(self) -> None:
        gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
        public = repository_check.ALLOWED_ROOT_FILES | {
            ".github/workflows/validate.yml",
            "examples/usage-verification.md",
        }
        workspace = {
            "child-skill/SKILL.md",
            "outputs/review/cover.png",
            "assets/article/figure.png",
            "examples/child-skill/SKILL.md",
            "references/drafts/note.md",
            ".dao/skills/child/SKILL.md",
            "scripts/__pycache__/check.cpython-313.pyc",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            for rel in public | workspace:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            (root / ".gitignore").write_text(gitignore, encoding="utf-8")

            _, untracked = repository_check.git_file_sets(root)
            self.assertEqual(untracked, public)
            self.assertTrue(all(repository_check.allowed_layout(rel) for rel in untracked))

    def test_child_inside_dao_engine_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for kind, expected in (("source", "warning"), ("installed", "error")):
                engine = Path(tmp) / kind / "dao-skill"
                child = engine / "examples" / "child-skill"
                child.mkdir(parents=True)
                (engine / "SKILL.md").write_text(
                    "---\nname: dao-skill\ndescription: engine\n---\n# Dao\n", encoding="utf-8"
                )
                if kind == "source":
                    (engine / ".git").mkdir()
                result = engine_nesting(child.resolve())
                self.assertIsNotNone(result)
                self.assertEqual(result[0], expected)
                self.assertIsNone(engine_nesting(engine.resolve()))
            self.assertIsNone(engine_nesting(Path(tmp).resolve() / "outside" / "child-skill"))

    def test_formula_catalog_without_selection_rule_is_warned(self) -> None:
        catalog = "".join(f"{n}. 公式 {n}：「XX 模板 {n}」\n" for n in range(1, 21))
        dump = f"## 工作流程\n\n1. 套用下面全部 20 个公式。\n\n## 标题公式\n\n{catalog}"
        self.assertIsNotNone(catalog_selection_warning(dump))
        selected = dump.replace("套用下面全部 20 个公式", "先诊断内容，再按适用信号选用 2-4 个公式")
        self.assertIsNone(catalog_selection_warning(selected))
        fenced = f"## 标题公式\n\n{catalog}```md\n适用信号\n```\n"
        self.assertIsNotNone(catalog_selection_warning(fenced))
        short = "## 模板\n\n1. a\n2. b\n3. c\n"
        self.assertIsNone(catalog_selection_warning(short))

    def test_fake_png_is_rejected(self) -> None:
        self.assertTrue(repository_check.check_png(b"not a png", "assets/dao-skill-banner.png"))

    def test_four_backtick_fence_is_not_closed_by_three(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                """---
name: four-fence
description: This deliberately long description exists to verify that nested shorter fences cannot expose fake semantic headings.
---
# Four Fence
````md
```
## Workflow
## Boundaries
## Quality Standard
```
````
""",
                encoding="utf-8",
            )
            self.assertTrue(check_skill(root))

    def test_frontmatter_requires_exact_closing_delimiter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                "---\nname: false-close\ndescription: A sufficiently long description for validator coverage.\n---not-a-delimiter\n# Body\n",
                encoding="utf-8",
            )
            self.assertIn("SKILL.md frontmatter is not closed", check_skill(root))

    def test_duplicate_and_extra_frontmatter_fields_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            duplicate_root = Path(tmp) / "duplicate"
            duplicate_root.mkdir()
            (duplicate_root / "SKILL.md").write_text(
                "---\nname: duplicate\nname: repeated\ndescription: A sufficiently long description for validator coverage and duplicate detection.\n---\n# Body\n",
                encoding="utf-8",
            )
            self.assertIn("Duplicate frontmatter field: name", check_skill(duplicate_root))

            extra_root = Path(tmp) / "extra"
            extra_root.mkdir()
            (extra_root / "SKILL.md").write_text(
                "---\nname: extra-field\ndescription: A sufficiently long description for validator coverage and extra field detection.\nversion: 1\n---\n# Body\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any("Unexpected frontmatter field(s): version" in issue for issue in check_skill(extra_root))
            )

    def test_invalid_hyphen_placement_in_skill_name_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                "---\nname: invalid--name\ndescription: A sufficiently long description for validator coverage and invalid name detection.\n---\n# Body\n",
                encoding="utf-8",
            )
            self.assertTrue(
                any("consecutive hyphens" in issue for issue in check_skill(root))
            )

    @unittest.skipIf(os.name == "nt", "creating symlinks may require Windows developer mode")
    def test_staged_symlink_mode_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "target.txt").write_text("target", encoding="utf-8")
            (root / "link.txt").symlink_to("target.txt")
            subprocess.run(["git", "add", "link.txt"], cwd=root, check=True)
            (root / "link.txt").unlink()
            (root / "link.txt").write_text("ordinary file", encoding="utf-8")
            self.assertEqual(repository_check.git_index_modes(root)["link.txt"], "120000")

    def test_metadata_markers_in_comments_do_not_count(self) -> None:
        fake = """# interface:
#   display_name: "fake"
#   short_description: "fake"
#   default_prompt: "$dao-skill explicitly requests"
# policy:
#   allow_implicit_invocation: true
"""
        self.assertTrue(repository_check.check_metadata(fake))

    def test_metadata_short_description_length_is_enforced(self) -> None:
        metadata = """interface:
  display_name: "Dao"
  short_description: "Too short"
  default_prompt: "Use $dao-skill when the user explicitly requests help."
policy:
  allow_implicit_invocation: true
"""
        self.assertIn(
            "agents/openai.yaml interface.short_description must be 25-64 characters",
            repository_check.check_metadata(metadata),
        )


if __name__ == "__main__":
    unittest.main()
