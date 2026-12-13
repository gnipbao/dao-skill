#!/usr/bin/env python3
"""Install dao-skill into a user-owned agent skill directory safely."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from quality_check import parse_frontmatter


RECEIPT_NAME = ".dao-install.json"
RECEIPT_SCHEMA = 1
# Files the host OS or Python may drop into an installation; they are not drift.
UNTRACKED_INSTALL_NOISE = {".DS_Store", "Thumbs.db"}


TOP_LEVEL_FILES = (
    "SKILL.md",
    "README.md",
    "LICENSE",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "test-prompts.json",
)

PAYLOAD_GLOBS = (
    "agents/*.yaml",
    "references/*.md",
    "examples/*.md",
    "scripts/*.py",
    "assets/*.png",
    "assets/*.jpg",
    "assets/*.jpeg",
    "assets/*.webp",
)

REQUIRED_INSTALLED_FILES = (
    "SKILL.md",
    "README.md",
    "LICENSE",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "test-prompts.json",
    "agents/openai.yaml",
    "assets/dao-skill-banner.png",
    "references/dao-framework.md",
    "references/evaluation-rubric.md",
    "references/evolution-protocol.md",
    "references/first-principles-framework.md",
    "references/meta-thinking-framework.md",
    "references/production-skill-patterns.md",
    "references/runtime-workspace.md",
    "references/self-evolving-skill-system.md",
    "references/skill-generation-template.md",
    "scripts/behavior_contract_check.py",
    "scripts/evaluation_check.py",
    "scripts/evolution_check.py",
    "scripts/install.py",
    "scripts/quality_check.py",
    "scripts/run_checks.py",
    "scripts/validation_utils.py",
)


def default_target() -> Path:
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return codex_home.expanduser() / "skills" / "dao-skill"


def host_skill_roots() -> set[Path]:
    """Directories that Codex or Claude Code scan for user Skills."""
    home = Path.home()
    roots = (default_target().parent, home / ".codex" / "skills", home / ".claude" / "skills")
    return {root.expanduser().resolve() for root in roots}


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def real_path(path: Path) -> Path:
    """Reject redirection, including dangling links, before resolving a write path."""
    expanded = path.expanduser().absolute()
    for candidate in reversed((expanded, *expanded.parents)):
        if not is_link(candidate):
            continue
        if sys.platform == "darwin" and str(candidate) in {"/var", "/tmp", "/etc"}:
            if candidate.resolve() == Path("/private") / candidate.name:
                continue
        raise ValueError(f"Path traverses a symlink or junction: {candidate}")
    return expanded.resolve()


def require_dao_package(path: Path) -> None:
    if not path.is_dir() or (path / ".git").exists():
        raise ValueError(f"Expected a dao-skill installation, not a file or Git checkout: {path}")
    skill = path / "SKILL.md"
    if is_link(skill) or not skill.is_file():
        raise ValueError(f"Missing regular dao-skill SKILL.md in {path}")
    metadata, _ = parse_frontmatter(skill.read_text(encoding="utf-8"))
    if metadata.get("name") != "dao-skill":
        raise ValueError(f"Refusing to replace or restore a different Skill as dao-skill: {path}")


def payload_files(source: Path) -> list[Path]:
    files: set[Path] = set()
    for rel in TOP_LEVEL_FILES:
        candidate = source / rel
        if is_link(candidate):
            raise ValueError(f"Refusing to install symlink: {rel}")
        if candidate.is_file():
            files.add(candidate)
    for pattern in PAYLOAD_GLOBS:
        folder = source / Path(pattern).parent
        if is_link(folder):
            raise ValueError(f"Refusing to install symlink: {folder.name}")
        files.update(source.glob(pattern))

    relative: list[Path] = []
    for path in sorted(files):
        if is_link(path):
            raise ValueError(f"Refusing to install symlink: {path.relative_to(source)}")
        if not path.is_file():
            raise ValueError(f"Expected a regular file: {path.relative_to(source)}")
        relative.append(path.relative_to(source))

    missing = [rel for rel in REQUIRED_INSTALLED_FILES if Path(rel) not in relative]
    if missing:
        raise FileNotFoundError(f"Source package is incomplete: {', '.join(missing)}")
    return relative


def source_revision(source: Path) -> tuple[str | None, list[str]]:
    """Return the source HEAD and its uncommitted entries; (None, []) for a non-Git copy."""
    source = source.expanduser().resolve()
    if not (source / ".git").exists():
        return None, []

    def git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-C", str(source), *args],
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise RuntimeError(f"Cannot verify the Git state of {source}: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or "git failed"
            raise RuntimeError(f"Cannot verify the Git state of {source}: {detail}")
        return result.stdout

    commit = git("rev-parse", "--verify", "HEAD").strip()
    dirty = [
        line
        for line in git("status", "--porcelain", "--untracked-files=all", "--", ".").splitlines()
        if line.strip()
    ]
    tracked = set(git("ls-files", "-z", "--", ".").split("\0"))
    dirty.extend(
        f"!! {rel.as_posix()} (payload file is not tracked by Git)"
        for rel in payload_files(source)
        if rel.as_posix() not in tracked
    )
    return commit, dirty


def describe_revision(commit: str | None, dirty_count: int) -> str:
    if commit is None:
        return "not a Git work tree; the installation cannot be traced to a commit"
    if dirty_count:
        return f"{commit} with {dirty_count} uncommitted or untracked change(s)"
    return f"{commit} (clean)"


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_receipt(
    staging: Path, source: Path, files: list[Path], commit: str | None, dirty_count: int
) -> None:
    """Record which commit and bytes were installed; no local paths are stored."""
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "package": "dao-skill",
        "source_commit": commit,
        "uncommitted_changes": dirty_count,
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": {rel.as_posix(): file_digest(source / rel) for rel in files},
    }
    (staging / RECEIPT_NAME).write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def valid_receipt_entry(rel: str, digest: object) -> bool:
    """Accept only canonical, relative entries in the curated payload."""
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        return False
    if any(char in rel for char in ("\\", ":", "\0")):
        return False
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != rel:
        return False
    if rel in TOP_LEVEL_FILES:
        return True
    return len(path.parts) == 2 and any(path.match(pattern) for pattern in PAYLOAD_GLOBS)


def verify_receipt(root: Path) -> tuple[str, list[str]]:
    """Compare an installed copy with its receipt; return (summary, drift issues)."""
    receipt_path = root / RECEIPT_NAME
    if is_link(receipt_path) or not receipt_path.is_file():
        return (
            "Installed source revision: unknown",
            [f"Missing regular {RECEIPT_NAME}. Legacy installations cannot be verified."],
        )
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        files = receipt["files"]
        commit = receipt["source_commit"]
        dirty_count = receipt["uncommitted_changes"]
        if (
            type(receipt["schema"]) is not int or receipt["schema"] != RECEIPT_SCHEMA
            or receipt["package"] != "dao-skill" or not isinstance(files, dict)
        ):
            raise ValueError("unsupported receipt schema")
        if commit is not None and not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
            raise ValueError("invalid source commit")
        if type(dirty_count) is not int or dirty_count < 0:
            raise ValueError("invalid uncommitted change count")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return "", [f"{RECEIPT_NAME} is unreadable: {exc}"]

    issues = [f"Receipt omits required file: {rel}" for rel in REQUIRED_INSTALLED_FILES if rel not in files]
    for rel, digest in sorted(files.items()):
        if not valid_receipt_entry(rel, digest):
            issues.append(f"{RECEIPT_NAME} lists an unsafe entry: {rel}")
            continue
        path = root / rel
        if is_link(path.parent) or is_link(path) or not path.is_file():
            issues.append(f"Installed file is missing: {rel}")
        elif file_digest(path) != digest:
            issues.append(f"Installed file differs from the recorded source: {rel}")
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        rel = relative.as_posix()
        if is_link(path):
            issues.append(f"Unexpected link in installation: {rel}")
            continue
        if (
            rel == RECEIPT_NAME or path.name in UNTRACKED_INSTALL_NOISE
            or (path.parent.name == "__pycache__" and path.suffix == ".pyc")
        ):
            continue
        if not path.is_dir() and rel not in files:
            issues.append(f"File was not placed by scripts/install.py: {rel}")
    if issues:
        return "Installed source revision: unverified", issues
    summary = f"Installed source revision: {describe_revision(commit, dirty_count)}"
    if commit is None or dirty_count:
        summary += (
            "\nWarning: this installation was not built from a clean commit, so its SHA does not "
            "reproduce it; reinstall from a clean commit before comparing it with a remote branch."
        )
    return summary, issues


def validate_staging(staging: Path) -> None:
    # Use the current toolchain. A payload must not get to grade itself.
    checker = Path(__file__).resolve().with_name("run_checks.py")
    result = subprocess.run(
        [sys.executable, str(checker), "--package", str(staging)],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    if result.returncode != 0:
        detail = (result.stdout + result.stderr).strip()
        raise RuntimeError(f"Staged package validation failed: {detail}")


def reject_unsafe_target(source: Path, raw_target: Path) -> Path:
    target = real_path(raw_target)
    if target == source or source in target.parents or target in source.parents:
        raise ValueError("Install target must be separate from and outside the dao-skill source repository")
    if any(target == root or target in root.parents for root in host_skill_roots()):
        raise ValueError("Install into a Skill directory, never the discovery root or its parent")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        require_dao_package(target)
        if any(is_link(path) for path in target.rglob("*")):
            raise ValueError("Existing installation contains symlinks and cannot be backed up safely")
    return target


def state_root_for(target: Path, explicit: Path | None = None) -> Path:
    if explicit is not None:
        state_root = real_path(explicit)
    elif target == default_target().resolve():
        state_root = target.parent.parent
    else:
        state_root = real_path(target.parent.parent / ".dao-skill-state")

    for directory in (staging_root_for(state_root), backup_root_for(target, state_root)):
        real_path(directory)
        if any(root == directory or root in directory.parents for root in host_skill_roots() | {target.parent}):
            raise ValueError("Installer state directory must be outside every Skill discovery root")
    return state_root


def backup_root_for(target: Path, state_root: Path) -> Path:
    if target == default_target().expanduser().resolve():
        target_id = "default"
    else:
        target_id = hashlib.sha256(str(target).encode("utf-8")).hexdigest()[:12]
    return state_root / "backups" / "dao-skill" / target_id


def staging_root_for(state_root: Path) -> Path:
    return state_root / "staging" / "dao-skill"


def next_backup_path(target: Path, state_root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = backup_root_for(target, state_root)
    backup_root.mkdir(parents=True, exist_ok=True)
    backup = backup_root / stamp
    counter = 1
    while backup.exists() or is_link(backup):
        backup = backup_root / f"{stamp}-{counter}"
        counter += 1
    return backup


def move_directory(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if is_link(destination) or destination.exists():
        raise FileExistsError(f"Refusing to overwrite a directory during activation: {destination}")
    try:
        source.rename(destination)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        # Cross-device copies must never expose an incomplete directory to the host.
        # A failed copy leaves the source intact. Both scratch areas stay out of skills/.
        with tempfile.TemporaryDirectory(dir=destination.parent.parent) as dst_tmp, \
                tempfile.TemporaryDirectory(dir=source.parent.parent) as src_tmp:
            staged = Path(dst_tmp) / "transfer"
            shutil.copytree(source, staged, symlinks=True)
            staged.rename(destination)
            try:
                source.rename(Path(src_tmp) / "original")
            except BaseException:
                if source.exists():
                    destination.rename(staged)
                raise


def validate_backup(backup: Path, *, warn_legacy: bool = True) -> None:
    """Check identity and recorded bytes without running code from a backup."""
    require_dao_package(backup)
    if any(is_link(path) for path in backup.rglob("*")):
        raise ValueError("Backup contains symlinks and cannot be restored safely")
    if (backup / RECEIPT_NAME).exists():
        _, issues = verify_receipt(backup)
        if issues:
            raise ValueError("Backup receipt check failed: " + ", ".join(issues))
    elif warn_legacy:
        print(
            "Warning: legacy backup without a receipt. Only package identity was checked.",
            file=sys.stderr,
        )


def activate(incoming: Path, target: Path, state_root: Path) -> Path | None:
    """Return the displaced copy, undoing both moves on errors and Ctrl+C."""
    previous = next_backup_path(target, state_root) if target.exists() else None
    had_receipt = (incoming / RECEIPT_NAME).is_file()
    try:
        if previous is not None:
            move_directory(target, previous)
        move_directory(incoming, target)
        if had_receipt and not (target / RECEIPT_NAME).is_file():
            raise ValueError("Activation lost the installation receipt")
        validate_backup(target, warn_legacy=False)
    except BaseException:
        if target.exists() and not incoming.exists():
            move_directory(target, incoming)
        if previous is not None and previous.exists() and not target.exists():
            move_directory(previous, target)
        raise
    return previous


def restore_backup(
    backup: Path,
    target: Path,
    *,
    dry_run: bool = False,
    state_root: Path | None = None,
) -> Path | None:
    source_repo = Path(__file__).resolve().parents[1]
    target = reject_unsafe_target(source_repo, target)
    state_root = state_root_for(target, state_root)
    if state_root == source_repo or source_repo in state_root.parents:
        raise ValueError("Installer state directory must not be inside the source repository")
    if state_root == target or target in state_root.parents:
        raise ValueError("Installer state directory must not be inside the installation target")
    backup = real_path(backup)
    if backup == source_repo or backup in source_repo.parents or source_repo in backup.parents:
        raise ValueError("A backup must be separate from the source repository")
    if backup == state_root or backup in state_root.parents:
        raise ValueError("Installer state must not be inside the backup")
    if backup == target or backup in target.parents or target in backup.parents:
        raise ValueError("Backup and install target must be separate directories")
    validate_backup(backup)
    return None if dry_run else activate(backup, target, state_root)


def install_payload(
    source: Path,
    target: Path,
    *,
    force: bool = False,
    dry_run: bool = False,
    state_root: Path | None = None,
    revision: tuple[str | None, list[str]] | None = None,
) -> tuple[list[Path], Path | None]:
    source = source.expanduser().resolve()
    target = reject_unsafe_target(source, target)
    state_root = state_root_for(target, state_root)
    if state_root == source or source in state_root.parents:
        raise ValueError("Installer state directory must not be inside the source repository")
    if state_root == target or target in state_root.parents:
        raise ValueError("Installer state directory must not be inside the installation target")
    files = payload_files(source)

    if dry_run:
        return files, None
    if target.exists() and not force:
        raise FileExistsError(f"Target already exists: {target}. Re-run with --force to replace it safely.")
    commit, dirty = revision if revision is not None else source_revision(source)
    if any(root == target or root in target.parents for root in host_skill_roots()):
        if dirty or not commit:
            raise RuntimeError(
                "A host Skill discovery directory requires a clean Git source. "
                "--allow-dirty is only for disposable test targets."
            )

    target.parent.mkdir(parents=True, exist_ok=True)
    staging_root = staging_root_for(state_root)
    staging_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="install-", dir=staging_root))
    try:
        for rel in files:
            destination = staging / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / rel, destination)
        write_receipt(staging, source, files, commit, len(dirty))

        require_dao_package(staging)
        validate_staging(staging)

        backup = activate(staging, target, state_root)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
        if staging_root.exists() and not any(staging_root.iterdir()):
            staging_root.rmdir()

    return files, backup


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install dao-skill without copying Git metadata, child projects, or runtime state."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="dao-skill source repository (defaults to this script's parent repository)",
    )
    parser.add_argument(
        "--target",
        type=Path,
        default=default_target(),
        help="installation directory (defaults to $CODEX_HOME/skills/dao-skill)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing installation after preserving it outside the discoverable skills directory",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        help="staging and backup root; required only when a custom target's parent is not writable",
    )
    parser.add_argument(
        "--restore-backup",
        type=Path,
        help="restore an opaque previous installation directory, including legacy backups",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="install a Git source with uncommitted or untracked changes (disposable test targets only)",
    )
    parser.add_argument("--dry-run", action="store_true", help="show the payload without writing files")
    parser.add_argument(
        "--verify",
        action="store_true",
        help=f"check --target against its {RECEIPT_NAME} receipt and print the installed source revision",
    )
    args = parser.parse_args()

    if args.verify:
        try:
            target = real_path(args.target)
            require_dao_package(target)
            summary, issues = verify_receipt(target)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"Verify failed: {exc}", file=sys.stderr)
            return 1
        if summary:
            print(summary)
        if issues:
            print("Install receipt check failed; reinstall instead of editing the installed copy:", file=sys.stderr)
            for issue in issues:
                print(f"- {issue}", file=sys.stderr)
            return 1
        print("Install receipt check passed.")
        return 0

    try:
        if args.restore_backup is not None:
            current_backup = restore_backup(
                args.restore_backup,
                args.target,
                dry_run=args.dry_run,
                state_root=args.state_dir,
            )
            target = args.target.expanduser().resolve()
            if args.dry_run:
                print(f"Dry run: backup {args.restore_backup.expanduser()} would replace {target}")
            else:
                print(f"Restored backup to {target}")
                if current_backup is not None:
                    print(f"Replaced installation preserved at {current_backup}")
                print("Start a new Codex or Claude Code session to reload the skill catalog.")
            return 0

        source = args.source.expanduser().resolve()
        commit, dirty = source_revision(source)
        if dirty and not args.dry_run and not args.allow_dirty:
            raise RuntimeError(
                f"Source {source} has {len(dirty)} uncommitted or untracked change(s); "
                "commit them so the installation maps to an exact commit "
                "(or pass --allow-dirty for a disposable test target):\n"
                + "\n".join(f"  {entry}" for entry in dirty[:10])
            )
        files, backup = install_payload(
            args.source,
            args.target,
            force=args.force,
            dry_run=args.dry_run,
            state_root=args.state_dir,
            revision=(commit, dirty),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Install failed: {exc}", file=sys.stderr)
        return 1

    revision = describe_revision(commit, len(dirty))
    target = args.target.expanduser().resolve()
    if args.dry_run:
        print(f"Dry run: {len(files)} files would be installed to {target}")
        print(f"Source: {source} @ {revision}")
        if dirty:
            print("A real install refuses this source until the changes are committed:")
            for entry in dirty[:10]:
                print(f"  {entry}")
        if target.exists():
            print("Existing installation detected; the real update requires --force and will preserve a backup.")
        for rel in files:
            print(f"- {rel.as_posix()}")
        return 0

    print(f"Installed {len(files)} files to {target}")
    print(f"Installed source revision: {revision}")
    print(f"Receipt: {target / RECEIPT_NAME}")
    if backup is not None:
        print(f"Previous installation preserved at {backup}")
    print("Start a new Codex or Claude Code session to reload the skill catalog.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
