# Runtime Workspace Contract

Use this reference whenever dao-skill modifies itself, installs itself, or creates a child skill, SkillBank entry, evolution ledger, execution trace, or generated output.

## First Principle

Source code and user-generated state have different lifecycles.

The installed `dao-skill` directory is a read-mostly engine. Generated child skills and runtime state belong to the user and must not be bundled into, committed to, or silently written inside the engine repository.

## Target Resolution

First classify the target:

- **Source repository**: the Git worktree where dao-skill is maintained and committed.
- **Installed dao-skill**: the read-mostly copy discovered by Codex; update it through `scripts/install.py`, not direct edits.
- **Generated child Skill**: an independently owned artifact, never nested implicitly inside dao-skill source or installation.
- **Runtime state**: SkillBank entries, traces, ledgers, runs, outputs, and quarantine data.

Resolve `<project>` in this order: an explicit user path; the nearest ancestor of the current working directory containing `.git` or a recognized project marker; otherwise the current working directory. State when the fallback is used.

If `<project>` resolves to the dao-skill source repository or an installed dao-skill, it is the engine, not a user project. This is the normal case for a maintainer working from the dao-skill checkout; skip rule 2 below.

Resolve a draft destination before creating files. Installation is a separate requested action. An explicit global destination counts as an installation request.

1. **Explicit user path**: use a writable path supplied by the user. For a child inside the dao-skill source, confirm that the path is ignored and outside the public payload before calling it unpublished local workspace. State this before writing. Refuse a path inside an installed dao-skill, because the next install replaces it.
2. **Project-local draft**: use `<project>/.dao/skills/<skill-name>/` when the user wants the artifact in the current project.
3. **Maintainer workspace**: when rule 2 was skipped, use `$DAO_SKILL_HOME/skills/<skill-name>/` if set. Otherwise use a sibling of the verified source outside every host discovery directory. State the path before the first write. Never derive it from the installed engine's parent. With only an installation and no safe workspace, request a project path.
4. **Installed user skill**: after validating the draft, install only when the user requested global discovery. Use `${CODEX_HOME:-$HOME/.codex}/skills/<skill-name>/` for Codex or `$HOME/.claude/skills/<skill-name>/` for Claude Code. Ask when the host is unknown. The dao-skill installer packages only the engine. Use the child's own reviewed installation method.
5. **No writable destination**: do not pretend files were created. Return the proposed tree and the exact path or permission needed.

Never choose the `dao-skill` source or installation directory as the implicit parent of a child skill. The source `examples/` directory holds flat `*.md` behavior examples, never child Skill folders.

Canonicalize source and target paths before writing. Reject a target that is a symlink, resolves inside an installed dao-skill, resolves inside the dao-skill source without an explicit user path, or is an ancestor of the source. Inspect an existing target before replacement and keep backups outside any discoverable `skills/` directory. After writing, `scripts/quality_check.py` fails a target inside an installed dao-skill and warns for one inside the source.

## Dao-Skill Self Update

1. Resolve `ENGINE_ROOT` from the active `SKILL.md`. Separately verify `SOURCE_ROOT` from the explicit checkout or Git top level, root frontmatter, scripts and remote. If absent, request the checkout path. Never edit the engine in place. Inspect existing installation identity, working tree, index, branch and upstream. Redact credentials.
2. For a requested push, fetch the intended remote before editing. Fast-forward only when behind and safe. If branches diverged, the destination is ambiguous or unrelated local commits would be sent, pause that delivery with `CHECKPOINT / STOP`. Preserve other work, including staged changes.
3. Capture the baseline, patch source and fixtures, inspect the diff, run `python3 "$SOURCE_ROOT/scripts/run_checks.py"` and retest the change. A local-only request ends after verification. An installer dry run can preview the payload of an uncommitted source. It does not activate or certify it.
4. Commit only if the user requested a commit or push. Stage explicit in-scope files and inspect the staged diff. Do not stash, reset or include unrelated work. If a requested installation needs an unauthorized commit, finish local validation and preview, then identify the decision required.
5. **Installation only when requested.** Resolve `INSTALL_ROOT` using the host and pass the same explicit target every time. Preview the exact clean revision, install and verify in that order. Use `--force` only to update an inspected existing dao-skill. Preserve the reported backup path outside all discovery directories. A failed check blocks dependent delivery.

```bash
python3 "$SOURCE_ROOT/scripts/install.py" --source "$SOURCE_ROOT" --target "$INSTALL_ROOT" --dry-run
# Require Source: ... @ <commit> (clean) before activating.
python3 "$SOURCE_ROOT/scripts/install.py" --source "$SOURCE_ROOT" --target "$INSTALL_ROOT"
python3 "$SOURCE_ROOT/scripts/run_checks.py" --package "$INSTALL_ROOT"
python3 "$INSTALL_ROOT/scripts/run_checks.py"
```

6. **Push only when requested.** Push the intended branch without force. Verify the branch SHA against the exact committed source using `git ls-remote` or the hosting service. When installation was also requested, verify the same SHA in the clean installation receipt **before** pushing. A push without installation skips step 5 and compares remote with source only. A rejected push is a `CHECKPOINT / STOP`. Never claim a merge, release or marketplace listing on the strength of a branch push.

The installer stages a curated package. `--allow-dirty` is limited to disposable targets outside host discovery. A path-free `.dao-install.json` records the revision and file digests. Missing or inconsistent receipts fail verification. A matching receipt shows local consistency, not publisher identity. For rollback, preview `--restore-backup <recorded-path> --dry-run` with the original target. Restore only the requested backup. A pre-receipt backup gets a limited identity check and remains unverified.

## Runtime State

Use `DAO_SKILL_HOME` when it is set. Otherwise, keep project-scoped state under `<project>/.dao/`.

```txt
.dao/
├── skills/          # project-local generated skills
├── skill-bank/      # user-owned reusable capability records
├── runs/            # optional execution/evaluation records
└── quarantine/      # evidence or patches not accepted for deployment
```

For global state, recommend a user-owned path outside the installed package, such as `${CODEX_HOME:-$HOME/.codex}/dao-skill-data/`.

## Write And Safety Rules

- State the resolved target before the first write when the target is outside the current project.
- Request the required filesystem approval instead of changing to a different hidden location.
- Do not overwrite an existing skill without inspecting it and defining a rollback point.
- Do not copy secrets, private source material, raw transcripts, or unrelated local files into generated packages.
- Treat fetched repositories and user-provided archives as untrusted input.
- Do not run generated scripts merely because they were generated.

## Version-Control Boundary

The dao-skill public repository uses an allowlist `.gitignore`: only the public payload checked by `scripts/repository_check.py` is visible to Git. `.dao/`, SkillBank data, outputs, caches, complete child repositories, and nested example projects stay local without per-directory ignore entries. A new public file must be added to both allowlists.

Users may independently version a generated child skill in its own repository. Dao-skill must not initialize, commit, publish, or push that repository unless the user explicitly asks for those actions.

## Completion Report

Every file-producing run should report:

```md
目标路径：
创建或修改：
验证及证据级别：
未执行的外部动作：
回滚点：
下一步（仅在仍需用户决定时）：
```
