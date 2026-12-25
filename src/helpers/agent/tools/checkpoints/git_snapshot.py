"""
Isolated Shadow Bare-Git Workspace Checkpoints & Safe Rollback (workspace_checkpoint.py).

Stores pre-edit snapshots in ``.logs/.ayu/checkpoints/store/`` via ``GIT_DIR`` /
``GIT_WORK_TREE`` / ``GIT_INDEX_FILE`` so the user's own ``.git`` repository stays 100%
untouched. Maintains a SHA-256 agent-write ledger (``ledgers/<proj16>.json``) so safe
restores (including ``undo``) never silently clobber files edited manually by the user
after A.Y.U. wrote them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from core.config import AGENT_CHECKPOINTS_DIR, PROJECT_ROOT
from tools.registry.runtime_utils import load_tools_config_section

logger = logging.getLogger("AYU.Tools.Checkpoints")

_IS_WINDOWS = sys.platform == "win32"
_NULL_DEV = "NUL" if _IS_WINDOWS else "/dev/null"
_GIT_TIMEOUT = 30

CHECKPOINT_BASE = AGENT_CHECKPOINTS_DIR
_STORE_DIRNAME = "store"
_INDEXES_DIRNAME = "indexes"
_LEDGERS_DIRNAME = "ledgers"
_PROJECTS_DIRNAME = "projects"
_REFS_PREFIX = "refs/ayu/checkpoints"

DEFAULT_CHECKPOINT_EXCLUDES: tuple[str, ...] = (
    ".git/", ".venv/", "venv/", "__pycache__/", "node_modules/", ".pytest_cache/",
    ".logs/", ".cache/", ".config/models/", ".env", ".env.*",
    "*.pyc", "*.pyo", "*.pyd", "*.exe", "*.dll", "*.so", "*.dylib",
    "*.glb", "*.gltf", "*.onnx", "*.db", "*.db-wal", "*.db-shm", "*.sqlite",
)

_PROJECT_MARKERS = (".git", "src", "config.yaml", "pyproject.toml", "package.json")
_COMMIT_HASH_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SHORTSTAT_FIELDS = (
    ("files_changed", r"(\d+)\s+files?\s+changed"),
    ("insertions", r"(\d+)\s+insertions?\(\+\)"),
    ("deletions", r"(\d+)\s+deletions?\(-\)"),
)


def _normalize_dir(path_str: str) -> Path:
    try:
        return Path(path_str).expanduser().resolve()
    except OSError:
        return Path(os.path.abspath(path_str))


def _is_temp_scratch(abs_dir: Path) -> bool:
    tmp_root = Path(tempfile.gettempdir()).resolve()
    try:
        return abs_dir == tmp_root or tmp_root in abs_dir.parents
    except Exception:
        return False


def _project_hash(abs_dir: str) -> str:
    key = os.path.normcase(abs_dir)
    return hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()[:16]


def _isolated_git_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_")
    }
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = _NULL_DEV
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git_env(store: Path, work_dir: str, *, index_file: Path | None = None) -> dict[str, str]:
    env = _isolated_git_env()
    env["GIT_DIR"] = str(store)
    env["GIT_WORK_TREE"] = work_dir
    if index_file is not None:
        env["GIT_INDEX_FILE"] = str(index_file)
    return env


def _run_git(
    args: list[str],
    store: Path,
    work_dir: str,
    *,
    index_file: Path | None = None,
    timeout: int = _GIT_TIMEOUT,
    allowed_rc: set[int] | None = None,
) -> tuple[bool, str, str]:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=work_dir,
            env=_git_env(store, work_dir, index_file=index_file),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except Exception as exc:
        return False, "", str(exc)

    ok = res.returncode == 0
    stdout = res.stdout if "-z" in args else res.stdout.strip()
    stderr = res.stderr.strip()
    if not ok and res.returncode not in (allowed_rc or set()):
        logger.debug("[Checkpoints] git %s rc=%d stderr=%s", " ".join(args), res.returncode, stderr)
    return ok, stdout, stderr


def _sha256_file(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


class WorkspaceCheckpointStore:
    """Shadow bare-git checkpoint & SHA-256 agent-write ledger manager."""

    def __init__(
        self,
        *,
        base_dir: Path | None = None,
        enabled: bool = True,
        max_snapshots: int = 20,
        max_file_size_mb: int = 10,
        skip_temp_dirs: bool = True,
    ) -> None:
        self.base_dir = base_dir or CHECKPOINT_BASE
        self.enabled = enabled
        self.max_snapshots = max(1, int(max_snapshots))
        self.max_file_size_mb = max(0, int(max_file_size_mb))
        self.skip_temp_dirs = skip_temp_dirs
        self._git_ok: bool | None = None
        self._turn_done_dirs: set[str] = set()

    @property
    def store_path(self) -> Path:
        return self.base_dir / _STORE_DIRNAME

    def new_turn(self) -> None:
        self._turn_done_dirs.clear()

    def _has_git(self) -> bool:
        if self._git_ok is None:
            self._git_ok = shutil.which("git") is not None
        return self._git_ok

    def _store_ready(self) -> bool:
        return (self.store_path / "HEAD").is_file()

    def _ensure_store(self) -> str | None:
        if self._store_ready():
            return None
        if not self._has_git():
            return "git executable not found on PATH"
        store = self.store_path
        for sub in (store, store / _INDEXES_DIRNAME, store / _LEDGERS_DIRNAME, store / _PROJECTS_DIRNAME):
            sub.mkdir(parents=True, exist_ok=True)
        try:
            res = subprocess.run(
                ["git", "init", "--bare", str(store)],
                env=_isolated_git_env(),
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT,
                stdin=subprocess.DEVNULL,
            )
            if res.returncode != 0:
                return f"Shadow store init failed: {res.stderr.strip()}"
        except Exception as exc:
            return f"Shadow store init failed: {exc}"

        for k, v in (("core.autocrlf", "false"), ("core.longpaths", "true"), ("user.name", "AYU"), ("user.email", "ayu@local")):
            _run_git(["config", k, v], store, str(self.base_dir))
        (store / "info").mkdir(exist_ok=True)
        (store / "info" / "exclude").write_text("\n".join(DEFAULT_CHECKPOINT_EXCLUDES) + "\n", encoding="utf-8")
        return None

    def _refs_for(self, working_dir: str) -> tuple[str, Path, Path, str]:
        abs_dir = str(_normalize_dir(working_dir))
        dh = _project_hash(abs_dir)
        store = self.store_path
        return abs_dir, store / _INDEXES_DIRNAME / f"{dh}.index", store / _LEDGERS_DIRNAME / f"{dh}.json", f"{_REFS_PREFIX}/{dh}"

    def _load_ledger(self, ledger_path: Path) -> dict[str, Any]:
        try:
            if ledger_path.is_file():
                return json.loads(ledger_path.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    def _save_ledger(self, ledger_path: Path, data: dict[str, Any]) -> None:
        try:
            ledger_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = ledger_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, ledger_path)
        except Exception as exc:
            logger.debug("[Checkpoints] Ledger write notice: %s", exc)

    def resolve_project_root(self, file_path: str) -> str:
        p = _normalize_dir(file_path)
        cand = p if p.is_dir() else p.parent
        curr = cand
        while curr != curr.parent:
            if any((curr / marker).exists() for marker in _PROJECT_MARKERS):
                return str(curr)
            curr = curr.parent
        return str(cand)

    def _should_skip_dir(self, abs_dir: Path, *, allow_temp: bool = False) -> bool:
        """Return True if *abs_dir* should be skipped (temp scratch or filesystem root)."""
        if self.skip_temp_dirs and not allow_temp and _is_temp_scratch(abs_dir):
            return True
        if abs_dir in (Path("/"), Path.home(), Path(abs_dir.anchor)):
            return True
        return False

    def record_agent_write(
        self,
        file_path: str,
        *,
        working_dir: str | None = None,
        allow_temp: bool = False,
    ) -> None:
        if not self.enabled:
            return
        try:
            norm_p = _normalize_dir(file_path)
            wdir_raw = working_dir or self.resolve_project_root(str(norm_p))
            wdir_path = _normalize_dir(wdir_raw)
            if self._should_skip_dir(norm_p.parent, allow_temp=allow_temp) or self._should_skip_dir(
                wdir_path, allow_temp=allow_temp
            ):
                return
            digest = _sha256_file(norm_p)
            if digest is None:
                return
            _, _, ledger_path, _ = self._refs_for(str(wdir_path))
            ledger = self._load_ledger(ledger_path)
            ledger[os.path.normcase(str(norm_p))] = {"sha256": digest, "ts": time.time(), "path": str(norm_p)}
            self._save_ledger(ledger_path, ledger)
        except Exception as exc:
            logger.debug("[Checkpoints] record_agent_write notice: %s", exc)

    def ensure_checkpoint(
        self,
        working_dir: str,
        *,
        reason: str = "auto",
        force: bool = False,
        allow_temp: bool = False,
    ) -> str | None:
        """Capture a snapshot for *working_dir* once per turn (or always if ``force=True``). Returns commit hash or None."""
        if not self.enabled or not self._has_git():
            return None
        abs_path = _normalize_dir(working_dir)
        if not abs_path.is_dir():
            return None
        if self._should_skip_dir(abs_path, allow_temp=allow_temp):
            return None

        abs_str = str(abs_path)
        turn_key = os.path.normcase(abs_str)
        if not force and turn_key in self._turn_done_dirs:
            return None

        err = self._ensure_store()
        if err:
            logger.debug("[Checkpoints] %s", err)
            return None

        abs_str, idx_file, _, ref = self._refs_for(abs_str)
        store = self.store_path

        ok_add, _, _ = _run_git(["add", "-A"], store, abs_str, index_file=idx_file, timeout=_GIT_TIMEOUT * 2)
        if not ok_add:
            return None

        # Enforce max_file_size_mb: unstage oversized files before write-tree
        max_bytes = int(max(1.0, float(self.max_file_size_mb)) * 1024 * 1024)
        ok_ls, ls_out, _ = _run_git(
            ["ls-files", "--cached", "-z"], store, abs_str, index_file=idx_file
        )
        if ok_ls and ls_out:
            oversized: list[str] = []
            for rel_entry in ls_out.split("\0"):
                if not rel_entry:
                    continue
                try:
                    fp = Path(abs_str) / rel_entry
                    if fp.is_file() and fp.stat().st_size > max_bytes:
                        oversized.append(rel_entry)
                except OSError:
                    continue
            if oversized:
                _run_git(
                    ["rm", "--cached", "--ignore-unmatch", "--", *oversized],
                    store,
                    abs_str,
                    index_file=idx_file,
                )

        ok_tree, tree_sha, _ = _run_git(["write-tree"], store, abs_str, index_file=idx_file)
        if not ok_tree or not tree_sha:
            return None

        ok_parent, parent_sha, _ = _run_git(
            ["rev-parse", "--verify", f"{ref}^{{commit}}"], store, abs_str, allowed_rc={128}
        )
        if ok_parent and parent_sha:
            ok_pt, ptree, _ = _run_git(["rev-parse", f"{parent_sha}^{{tree}}"], store, abs_str)
            if ok_pt and ptree == tree_sha and not force:
                self._turn_done_dirs.add(turn_key)
                return parent_sha

        commit_args = ["commit-tree", tree_sha]
        if ok_parent and parent_sha:
            commit_args.extend(["-p", parent_sha])
        commit_args.extend(["-m", reason, "--no-gpg-sign"])
        ok_cm, new_sha, _ = _run_git(commit_args, store, abs_str)
        if not ok_cm or not new_sha:
            return None

        _run_git(["update-ref", ref, new_sha], store, abs_str)
        self._turn_done_dirs.add(turn_key)

        meta_path = store / _PROJECTS_DIRNAME / f"{_project_hash(abs_str)}.json"
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump({"workdir": abs_str, "last_touch": time.time()}, fh)

        return new_sha

    def list_checkpoints(self, working_dir: str) -> list[dict[str, Any]]:
        if not self._store_ready():
            return []
        abs_str, _, _, ref = self._refs_for(working_dir)
        ok, log_out, _ = _run_git(
            ["log", ref, "--format=%H|%h|%aI|%s", "-n", str(self.max_snapshots)],
            self.store_path,
            abs_str,
            allowed_rc={128, 129},
        )
        if not ok or not log_out:
            return []
        out: list[dict[str, Any]] = []
        for line in log_out.splitlines():
            parts = line.split("|", 3)
            if len(parts) != 4:
                continue
            item: dict[str, Any] = {
                "hash": parts[0],
                "short_hash": parts[1],
                "timestamp": parts[2],
                "reason": parts[3],
                "files_changed": 0,
            }
            ok_st, stat_out, _ = _run_git(
                ["diff", "--shortstat", f"{parts[0]}~1", parts[0]],
                self.store_path,
                abs_str,
                allowed_rc={128, 129},
            )
            if ok_st and stat_out:
                for key, pat in _SHORTSTAT_FIELDS:
                    m = re.search(pat, stat_out)
                    if m:
                        item[key] = int(m.group(1))
            out.append(item)
        return out

    def restore_checkpoint(
        self,
        working_dir: str,
        commit_hash: str | None = None,
        *,
        safe: bool = True,
        file_path: str | None = None,
        allow_temp: bool = False,
    ) -> dict[str, Any]:
        """Restore *working_dir* to *commit_hash* (or newest checkpoint if omitted).

        When ``safe=True`` (default), skips files the human operator manually edited after
        A.Y.U.'s last write according to the SHA-256 ledger.
        """
        if not self._store_ready():
            return {"success": False, "error": "No checkpoint store exists yet.", "output": "No checkpoint history found."}

        abs_str, idx_file, ledger_path, _ = self._refs_for(working_dir)
        target_hash = commit_hash
        if not target_hash:
            snaps = self.list_checkpoints(abs_str)
            if not snaps:
                return {"success": False, "error": "No checkpoints found for this workspace.", "output": "No undo checkpoints available for this workspace."}
            target_hash = snaps[0]["hash"]

        if not _COMMIT_HASH_RE.match(target_hash):
            return {"success": False, "error": f"Invalid checkpoint hash '{target_hash}'.", "output": f"Invalid hash '{target_hash}'."}

        ok_type, _, err = _run_git(["cat-file", "-t", target_hash], self.store_path, abs_str)
        if not ok_type:
            return {"success": False, "error": f"Checkpoint '{target_hash}' not found: {err}", "output": f"Checkpoint '{target_hash}' not found."}

        skipped_human: list[str] = []
        checkout_targets: list[str] = [file_path] if file_path else ["."]

        if safe and not file_path:
            _run_git(["add", "-A"], self.store_path, abs_str, index_file=idx_file)
            ok_names, names_z, _ = _run_git(
                ["diff", "--name-only", "-z", target_hash, "--cached"],
                self.store_path,
                abs_str,
                index_file=idx_file,
            )
            ledger = self._load_ledger(ledger_path)
            if ok_names and ledger:
                approved_rel: list[str] = []
                for rel in filter(None, names_z.split("\x00")):
                    ap = Path(abs_str) / rel
                    key = os.path.normcase(str(ap.resolve()))
                    rec = ledger.get(key)
                    rec_sha = rec.get("sha256") if isinstance(rec, dict) else None
                    cur_sha = _sha256_file(ap)
                    if rec_sha is not None and cur_sha in (None, rec_sha):
                        approved_rel.append(rel)
                    else:
                        skipped_human.append(rel)

                if not approved_rel:
                    return {
                        "success": True,
                        "restored_to": target_hash[:8],
                        "restored_files": [],
                        "skipped_user_edits": skipped_human,
                        "output": (
                            f"Nothing restored cleanly (preserved {len(skipped_human)} human-modified file(s)). "
                            "Use force/safe=False only if you intentionally want to overwrite manual edits."
                        ),
                    }
                # Delete agent-created files absent from target_hash, collect existing ones to checkout
                checkout_targets = []
                for rel in approved_rel:
                    ok_in, _, _ = _run_git(
                        ["cat-file", "-e", f"{target_hash}:{rel}"],
                        self.store_path,
                        abs_str,
                        allowed_rc={1, 128},
                    )
                    if ok_in:
                        checkout_targets.append(rel)
                    else:
                        target_p = Path(abs_str) / rel
                        if target_p.is_file() or target_p.is_symlink():
                            target_p.unlink(missing_ok=True)

        # Save a pre-rollback snapshot so user can undo an undo!
        self.ensure_checkpoint(
            abs_str,
            reason=f"pre-rollback (to {target_hash[:8]})",
            force=True,
            allow_temp=allow_temp,
        )

        if checkout_targets:
            ok_co, _, co_err = _run_git(
                ["checkout", target_hash, "--", *checkout_targets],
                self.store_path,
                abs_str,
                index_file=idx_file,
                timeout=_GIT_TIMEOUT * 2,
            )
            if not ok_co:
                return {"success": False, "error": f"Checkout failed: {co_err}", "output": f"Rollback failed: {co_err}"}

        return {
            "success": True,
            "restored_to": target_hash[:8],
            "directory": abs_str,
            "restored_files": checkout_targets,
            "skipped_user_edits": skipped_human,
            "output": (
                f"Restored workspace to checkpoint {target_hash[:8]} "
                + (f"(preserved {len(skipped_human)} manual edit(s))." if skipped_human else "cleanly.")
            ),
        }


_CHECKPOINT_STORE: WorkspaceCheckpointStore | None = None


def get_checkpoint_store() -> WorkspaceCheckpointStore:
    global _CHECKPOINT_STORE
    if _CHECKPOINT_STORE is None:
        cfg_kwargs: dict[str, Any] = {}
        cp = load_tools_config_section("checkpoints")
        if isinstance(cp, dict):
            if "enabled" in cp:
                cfg_kwargs["enabled"] = bool(cp["enabled"])
            if "max_snapshots" in cp:
                cfg_kwargs["max_snapshots"] = int(cp["max_snapshots"])
            if "max_file_size_mb" in cp:
                cfg_kwargs["max_file_size_mb"] = int(cp["max_file_size_mb"])
        _CHECKPOINT_STORE = WorkspaceCheckpointStore(**cfg_kwargs)
    return _CHECKPOINT_STORE


def execute_workspace_checkpoint(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tool entrypoint for ``workspace_checkpoint`` (``snapshot`` | ``list`` | ``restore``)."""
    ctx = context or {}
    ws = str(args.get("directory") or ctx.get("workspace_root") or PROJECT_ROOT)
    action = str(args.get("action") or "list").strip().lower()
    store = get_checkpoint_store()

    if action == "list":
        items = store.list_checkpoints(ws)
        return {
            "success": True,
            "checkpoints": items,
            "count": len(items),
            "output": json.dumps({"checkpoints": items}, indent=2) if items else "No checkpoints recorded yet for this workspace.",
        }
    if action in ("snapshot", "save", "capture"):
        reason = str(args.get("reason") or "manual snapshot").strip()
        sha = store.ensure_checkpoint(ws, reason=reason, force=True)
        if not sha:
            return {"success": False, "error": "Failed to capture snapshot.", "output": "Snapshot capture skipped or failed."}
        return {"success": True, "hash": sha, "short_hash": sha[:8], "output": f"Captured checkpoint {sha[:8]} ({reason})."}
    if action in ("restore", "rollback", "undo"):
        return store.restore_checkpoint(
            ws,
            commit_hash=args.get("hash") or args.get("commit_hash"),
            safe=bool(args.get("safe", True)),
            file_path=args.get("file_path"),
        )
    return {
        "success": False,
        "error": f"Unknown workspace_checkpoint action '{action}'.",
        "output": f"Unknown action '{action}'. Use 'list', 'snapshot', or 'restore'.",
    }


__all__ = [
    "DEFAULT_CHECKPOINT_EXCLUDES",
    "WorkspaceCheckpointStore",
    "get_checkpoint_store",
    "execute_workspace_checkpoint",
]

