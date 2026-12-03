"""
Automated Structured Git Changelog Generator (generate_changelog.py).

Reads git commit history, cancels out reverted commits (including ``git revert``
chains and manual net-zero tree restorations), filters changelog-only noise,
categorizes surviving commits into structured sections, and atomically writes
``CHANGELOG.md``.

Usage:
    python scripts/generate_changelog.py
    python scripts/generate_changelog.py --dry-run
    python scripts/generate_changelog.py --check
    python scripts/generate_changelog.py --limit 100 --output CHANGELOG.md
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

_RECORD_SEP = "\x1e"
_FIELD_SEP = "\x1f"
_COMMIT_MARKER = "__AYU_COMMIT__:"

_REVERT_SHA_RE = re.compile(r"This reverts commit ([0-9a-fA-F]{7,40})\b")
_REVERT_SUBJECT_RE = re.compile(r'^Revert\s+"(.+)"$')
_CONVENTIONAL_RE = re.compile(r"^([a-zA-Z]+)(?:\(([^)]+)\))?(!)?:\s*(.+)$")

CATEGORY_ORDER: Tuple[str, ...] = (
    "Added",
    "Changed",
    "Fixed",
    "Removed",
    "Tests & CI",
    "Docs",
)


class ChangelogError(RuntimeError):
    """Raised when git history cannot be inspected or written safely."""


@dataclass
class FileChange:
    status: str
    path: str


@dataclass
class CommitRecord:
    sha: str
    short_sha: str
    date: str
    parents: List[str]
    tree: str
    subject: str
    body: str
    files: List[FileChange] = field(default_factory=list)
    category: str = "Changed"
    scope: Optional[str] = None

    @property
    def is_merge(self) -> bool:
        return len(self.parents) > 1


def _run_git(args: Sequence[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    git_bin = shutil.which("git")
    if not git_bin:
        raise ChangelogError("`git` executable not found on PATH.")

    proc = subprocess.run(
        [git_bin, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ChangelogError(f"git {' '.join(args)} failed: {err}")
    return proc


def _verify_git_repo(repo_root: Path) -> None:
    if not repo_root.exists():
        raise ChangelogError(f"Repository path does not exist: {repo_root}")
    proc = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_root, check=False)
    if proc.returncode != 0 or proc.stdout.strip().lower() != "true":
        raise ChangelogError(f"Not a git repository: {repo_root}")


def _has_commits(repo_root: Path) -> bool:
    proc = _run_git(["rev-parse", "--verify", "HEAD"], cwd=repo_root, check=False)
    return proc.returncode == 0


def _fetch_commits(
    repo_root: Path,
    *,
    rev_range: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[CommitRecord]:
    if not _has_commits(repo_root):
        return []

    fmt = f"%H{_FIELD_SEP}%h{_FIELD_SEP}%ad{_FIELD_SEP}%P{_FIELD_SEP}%T{_FIELD_SEP}%s{_FIELD_SEP}%b{_RECORD_SEP}"
    cmd: List[str] = ["log", "--date=short", f"--format={fmt}"]
    if limit is not None and limit > 0:
        cmd.extend(["-n", str(limit)])
    if rev_range:
        cmd.append(rev_range)

    meta_proc = _run_git(cmd, cwd=repo_root)
    raw_records = [r for r in meta_proc.stdout.split(_RECORD_SEP) if r.strip()]

    commits: List[CommitRecord] = []
    by_sha: Dict[str, CommitRecord] = {}
    for raw in raw_records:
        parts = raw.strip("\r\n").split(_FIELD_SEP, 6)
        if len(parts) < 6:
            continue
        sha, short_sha, date_str, parents_raw, tree, subject = parts[:6]
        body = parts[6].strip() if len(parts) > 6 else ""
        rec = CommitRecord(
            sha=sha.strip(),
            short_sha=short_sha.strip(),
            date=date_str.strip(),
            parents=[p for p in parents_raw.strip().split() if p],
            tree=tree.strip(),
            subject=subject.strip(),
            body=body,
        )
        commits.append(rec)
        by_sha[rec.sha] = rec

    if not commits:
        return commits

    # Fetch file statuses in one batched git call
    stat_cmd: List[str] = ["log", "--no-renames", "--name-status", f"--format={_COMMIT_MARKER}%H"]
    if limit is not None and limit > 0:
        stat_cmd.extend(["-n", str(limit)])
    if rev_range:
        stat_cmd.append(rev_range)

    stat_proc = _run_git(stat_cmd, cwd=repo_root)
    current_sha: Optional[str] = None
    for line in stat_proc.stdout.splitlines():
        if line.startswith(_COMMIT_MARKER):
            current_sha = line[len(_COMMIT_MARKER) :].strip()
            continue
        if not current_sha or not line.strip():
            continue
        tab_parts = line.split("\t", 1)
        if len(tab_parts) == 2 and current_sha in by_sha:
            status_code = tab_parts[0].strip()[:1] or "M"
            file_path = tab_parts[1].strip()
            by_sha[current_sha].files.append(FileChange(status=status_code, path=file_path))

    return commits


def _is_changelog_only(commit: CommitRecord) -> bool:
    if not commit.files:
        return False
    return all(Path(f.path).name.upper() == "CHANGELOG.MD" for f in commit.files)


def _resolve_sha_prefix(prefix: str, shas: Sequence[str]) -> Optional[str]:
    clean = prefix.strip().lower()
    matches = [s for s in shas if s.lower().startswith(clean)]
    if len(matches) == 1:
        return matches[0]
    return None


def _cancel_reverted_commits(commits_newest_first: List[CommitRecord]) -> List[CommitRecord]:
    """
    Filter out commits that were reverted or had zero net tree effect.

    Handles:
    1. Explicit ``git revert`` commits (``This reverts commit <sha>`` or ``Revert "<subject>"``),
       including revert chains (a revert of a revert restores the original commit).
    2. Manual net-zero undo blocks where a later commit restores the exact tree hash of
       an earlier commit's parent.
    """
    # Work in chronological order (oldest -> newest)
    chrono = list(reversed(commits_newest_first))
    shas = [c.sha for c in chrono]
    by_sha: Dict[str, CommitRecord] = {c.sha: c for c in chrono}

    # Map revert_commit_sha -> list of target_shas it reverts
    revert_targets: Dict[str, List[str]] = {}
    for idx, c in enumerate(chrono):
        targets: List[str] = []
        for m in _REVERT_SHA_RE.finditer(c.body):
            resolved = _resolve_sha_prefix(m.group(1), shas[:idx])
            if resolved:
                targets.append(resolved)

        if not targets:
            subj_m = _REVERT_SUBJECT_RE.match(c.subject)
            if subj_m:
                orig_subj = subj_m.group(1).strip()
                # Find the most recent prior commit with that exact subject
                for prev in reversed(chrono[:idx]):
                    if prev.subject == orig_subj:
                        targets.append(prev.sha)
                        break

        if targets:
            revert_targets[c.sha] = targets

    # Evaluate active state bottom-up in reverse-chronological order?
    # Better: walk chronologically; track whether each commit is currently active.
    # If R reverts T and R itself is not later reverted, both R and T become inactive.
    # Walk from newest to oldest: if a revert R is active, it deactivates its targets T (and R itself is hidden).
    # If R was deactivated by a newer R2 (revert of revert), R does NOT deactivate T!
    cancelled: Set[str] = set()
    for c in reversed(chrono):
        if c.sha in cancelled:
            continue
        rev_targets = revert_targets.get(c.sha)
        if rev_targets:
            cancelled.add(c.sha)
            for t_sha in rev_targets:
                cancelled.add(t_sha)

    surviving = [c for c in chrono if c.sha not in cancelled]

    # Pass 2: Manual net-zero tree restoration detection on surviving linear commits
    # If surviving[j].tree == parent_tree(surviving[i]) for i <= j, [i..j] had zero net effect.
    parent_trees: Dict[str, str] = {}
    for idx, c in enumerate(surviving):
        if c.parents and c.parents[0] in by_sha:
            parent_trees[c.sha] = by_sha[c.parents[0]].tree

    net_zero_cancelled: Set[str] = set()
    i = 0
    while i < len(surviving):
        c_i = surviving[i]
        p_tree = parent_trees.get(c_i.sha)
        if p_tree:
            matched_j: Optional[int] = None
            for j in range(len(surviving) - 1, i - 1, -1):
                if surviving[j].tree == p_tree:
                    matched_j = j
                    break
            if matched_j is not None:
                for k in range(i, matched_j + 1):
                    net_zero_cancelled.add(surviving[k].sha)
                i = matched_j + 1
                continue
        i += 1

    final_chrono = [c for c in surviving if c.sha not in net_zero_cancelled]
    return list(reversed(final_chrono))


def _categorize_commit(commit: CommitRecord) -> Tuple[str, Optional[str], str]:
    """Return ``(category, scope, clean_subject)`` for a commit."""
    subj = commit.subject.strip()
    scope: Optional[str] = None
    clean_subj = subj

    m = _CONVENTIONAL_RE.match(subj)
    if m:
        ctype = m.group(1).lower()
        scope = m.group(2)
        clean_subj = m.group(4).strip()
        conv_map = {
            "feat": "Added",
            "add": "Added",
            "fix": "Fixed",
            "bugfix": "Fixed",
            "hotfix": "Fixed",
            "remove": "Removed",
            "del": "Removed",
            "docs": "Docs",
            "doc": "Docs",
            "test": "Tests & CI",
            "tests": "Tests & CI",
            "ci": "Tests & CI",
            "refactor": "Changed",
            "perf": "Changed",
            "chore": "Changed",
            "build": "Changed",
            "style": "Changed",
        }
        return conv_map.get(ctype, "Changed"), scope, clean_subj

    low = subj.lower()
    if any(low.startswith(p) for p in ("remove ", "delete ", "drop ", "clean ")):
        return "Removed", None, clean_subj
    if any(low.startswith(p) for p in ("fix ", "resolve ", "patch ", "hotfix ")) or "race" in low or "crash" in low:
        return "Fixed", None, clean_subj
    if any(low.startswith(p) for p in ("add ", "create ", "introduce ", "implement ")):
        return "Added", None, clean_subj
    if any(w in low for w in ("docs", "readme", "changelog", "paper", "mathjax")):
        return "Docs", None, clean_subj
    if any(w in low for w in ("test", "ci ", "workflow", "lint")):
        return "Tests & CI", None, clean_subj
    return "Changed", None, clean_subj


def _format_commit_entry(commit: CommitRecord) -> List[str]:
    cat, scope, clean_subj = _categorize_commit(commit)
    commit.category = cat
    commit.scope = scope
    scope_prefix = f"**{scope}:** " if scope else ""
    lines = [f"- {scope_prefix}{clean_subj} (`{commit.short_sha}`)"]

    # Include first non-trailer body paragraph if concise
    if commit.body:
        body_lines = [
            ln.strip()
            for ln in commit.body.splitlines()
            if ln.strip() and not ln.strip().startswith(("Signed-off-by:", "Co-authored-by:", "This reverts commit "))
        ]
        if body_lines:
            summary = " ".join(body_lines)
            if len(summary) > 220:
                summary = summary[:217].rstrip() + "..."
            lines.append(f"  - {summary}")

    if commit.files:
        counts: Dict[str, int] = defaultdict(int)
        for f in commit.files:
            counts[f.status] += 1
        stat_parts = []
        for code, label in (("A", "added"), ("M", "modified"), ("D", "deleted")):
            if counts.get(code):
                stat_parts.append(f"{counts[code]} {label}")
        sample_paths = ", ".join(f"`{f.path}`" for f in commit.files[:5])
        if len(commit.files) > 5:
            sample_paths += f", +{len(commit.files) - 5} more"
        stat_str = ", ".join(stat_parts)
        lines.append(f"  - Files ({stat_str}): {sample_paths}")

    return lines


def render_changelog(commits: List[CommitRecord]) -> str:
    """Render surviving commits into structured Keep-a-Changelog Markdown."""
    header = [
        "# Changelog",
        "",
        "All notable changes to **A.Y.U.** are automatically generated from git history.",
        "Reverted and net-zero commits are automatically excluded.",
        "",
    ]

    if not commits:
        return "\n".join(header + ["_No surviving commits found._", ""])

    by_date: Dict[str, Dict[str, List[CommitRecord]]] = defaultdict(lambda: defaultdict(list))
    for c in commits:
        cat, _, _ = _categorize_commit(c)
        by_date[c.date][cat].append(c)

    out: List[str] = list(header)
    for date_str in sorted(by_date.keys(), reverse=True):
        out.append(f"## [{date_str}]")
        out.append("")
        cats = by_date[date_str]
        for cat in CATEGORY_ORDER:
            items = cats.get(cat)
            if not items:
                continue
            out.append(f"### {cat}")
            for c in items:
                out.extend(_format_commit_entry(c))
            out.append("")
        out.append("---")
        out.append("")

    return "\n".join(out).rstrip() + "\n"


def generate_changelog(
    repo_root: Path,
    *,
    rev_range: Optional[str] = None,
    limit: Optional[int] = None,
    include_merges: bool = False,
) -> str:
    """Inspect ``repo_root`` git history and return the rendered changelog Markdown."""
    _verify_git_repo(repo_root)
    raw_commits = _fetch_commits(repo_root, rev_range=rev_range, limit=limit)

    filtered: List[CommitRecord] = []
    for c in raw_commits:
        if not include_merges and c.is_merge:
            continue
        if _is_changelog_only(c):
            continue
        filtered.append(c)

    surviving = _cancel_reverted_commits(filtered)
    return render_changelog(surviving)


def _atomic_write(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".changelog_", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Auto-generate structured CHANGELOG.md from git commits.")
    parser.add_argument("--repo", default=".", help="Path to the git repository root (default: current directory).")
    parser.add_argument("--output", default="CHANGELOG.md", help="Output Markdown path relative to repo or absolute.")
    parser.add_argument("--range", dest="rev_range", default=None, help="Optional git revision range (e.g. HEAD~20..HEAD).")
    parser.add_argument("--limit", type=int, default=100, help="Maximum commits to inspect (default: 100).")
    parser.add_argument("--include-merges", action="store_true", help="Include merge commits.")
    parser.add_argument("--dry-run", action="store_true", help="Print generated changelog without writing to disk.")
    parser.add_argument("--check", action="store_true", help="Exit with code 1 if output file differs from generated changelog.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo).resolve()
    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = repo_root / out_path

    try:
        markdown = generate_changelog(
            repo_root,
            rev_range=args.rev_range,
            limit=args.limit,
            include_merges=args.include_merges,
        )
    except ChangelogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(markdown)
        return 0

    if args.check:
        existing = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
        if existing != markdown:
            print(f"Changelog out of date: {out_path}", file=sys.stderr)
            return 1
        print(f"Changelog up to date: {out_path}")
        return 0

    _atomic_write(out_path, markdown)
    print(f"Updated {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
