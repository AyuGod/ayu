"""
src/dashboard.ts/.launcher/bootstrap.py
═══════════════════════════════════════════════════════════════════════════════
Pre-launch orchestration for `run_dts.py`:
- Default (`python run_dts.py`): Clean single main terminal; starts `whatsapp-mcp`,
  `run_mgc`, and `instagram-mcp` headlessly via `core.daemon_manager` and stops
  them cleanly on exit.
- Debug (`python run_dts.py --tabs`): Spawns 4 Windows Terminal tabs simultaneously
  (Tab 0: `run_dts.py`, Tab 1: WhatsApp-Bridge, Tab 2: MGC-Gateway, Tab 3: Instagram-MCP).
- Standalone (`python run_dts.py --no-services`): Runs DashTS only.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    _here = Path(__file__).resolve().parent
    _src = _here.parent
    for _p in (str(_here), str(_src)):
        if _p not in sys.path:
            sys.path.insert(0, _p)
    from global_shim import ensure_global_shims
    from wt_tabs import WindowLauncher

    from core.config import (
        DEFAULT_BOT_CALLSIGN,
        DEFAULT_USER_CALLSIGN,
        MODELS_DIR,
        PROJECT_ROOT,
        set_callsigns,
    )
    from core.daemon_manager import ProcessManager
else:
    from core.config import (
        DEFAULT_BOT_CALLSIGN,
        DEFAULT_USER_CALLSIGN,
        MODELS_DIR,
        PROJECT_ROOT,
        set_callsigns,
    )
    from core.daemon_manager import ProcessManager

    from .global_shim import ensure_global_shims
    from .wt_tabs import WindowLauncher

DEFAULT_SERVICES: tuple[str, ...] = ("whatsapp-mcp", "run_mgc", "instagram-mcp", "pc-monitor")

_ACTIVE_MANAGER: ProcessManager | None = None


def shutdown_headless_services() -> None:
    """Stop headless background services spawned by `run_dts.py`."""
    global _ACTIVE_MANAGER
    if _ACTIVE_MANAGER is not None:
        try:
            _ACTIVE_MANAGER.stop_managed_services(DEFAULT_SERVICES)
        except Exception:
            pass
        _ACTIVE_MANAGER = None


def bootstrap_dts_services(
    main_script: Path,
    argv: Sequence[str],
) -> bool:
    """
    Configure and start background services before `launch_dash()`.
    Returns `True` if a new 4-tab Windows Terminal window was spawned and the
    outer stub process should exit immediately.
    """
    global _ACTIVE_MANAGER

    try:
        ensure_global_shims()
    except Exception:
        pass

    no_services = "--no-services" in argv
    use_tabs = ("--tabs" in argv) and ("--no-tabs" not in argv)
    separate_windows = "--separate-windows" in argv
    use_wt = "--no-wt" not in argv
    clean_zombies = not ("--no-clean" in argv or "--keep-zombies" in argv or "--no-clean-zombies" in argv)
    in_wt_child = "--in-wt" in argv or os.environ.get("_DTS_TABS_SPAWNED") == "1"

    if no_services or os.environ.get("_DTS_CLEANED") == "1":
        return False

    if separate_windows:
        mgr = ProcessManager()
        results = WindowLauncher(manager=mgr).launch_all(
            force=True,
            use_wt=use_wt,
            use_tabs=False,
            clean_zombies=clean_zombies,
        )
        _ACTIVE_MANAGER = mgr
        atexit.register(shutdown_headless_services)
        for svc, (ok, msg) in results.items():
            print(f"[DashTS] Separate '{svc}': {'OK' if ok else 'ERR'} - {msg}", file=sys.stderr)
        return False

    if use_tabs and not in_wt_child:
        forwarded = [a for a in argv[1:] if a not in ("--in-wt", "--tabs", "--no-tabs", "--no-services")]
        spawned_window, statuses = WindowLauncher().launch_dts_stack(
            main_script.resolve(),
            extra_args=forwarded,
            services=DEFAULT_SERVICES,
            clean_zombies=clean_zombies,
        )
        for svc, st in statuses.items():
            print(f"[DashTS] Service '{svc}': {st}", file=sys.stderr)
        if spawned_window:
            print("[DashTS] Launched 4-tab Windows Terminal window (Tab 0: run_dts.py).", file=sys.stderr)
            return True
        os.environ["_DTS_TABS_SPAWNED"] = "1"
        return False

    if not use_tabs:
        mgr = ProcessManager()
        statuses = mgr.launch_headless_services(DEFAULT_SERVICES, clean_zombies=clean_zombies)
        _ACTIVE_MANAGER = mgr
        atexit.register(shutdown_headless_services)
        for svc, st in statuses.items():
            print(f"[DashTS] Headless '{svc}': {st}", file=sys.stderr)

    return False


# ── First-Run Onboarding, .env Initialization & Local Model Bootstrap ────────

_MEDIAPIPE_URLS: dict[str, str] = {
    "mediapipe/face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/"
        "face_landmarker/face_landmarker/float16/latest/face_landmarker.task"
    ),
    "mediapipe/hand_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/"
        "hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
    ),
}

_HF_SINGLE_FILE_MODELS: dict[str, tuple[str, str]] = {
    "silero_vad.onnx": ("onnx-community/silero-vad", "onnx/model.onnx"),
    "voxceleb_CAM2B_LM.onnx": ("Wespeaker/wespeaker-voxceleb-campplus-LM", "voxceleb_CAM++_LM.onnx"),
}

_EMBEDDER_REPO_ID = "intfloat/multilingual-e5-small"
_NLI_REPO_ID = "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli"


def ensure_env_initialized(project_root: Path | None = None) -> dict[str, Any]:
    """Ensure `.env` exists (copying `.env.example` if needed) and check LLM keys."""
    root = Path(project_root or PROJECT_ROOT)
    env_file = root / ".env"
    example_file = root / ".env.example"
    created = False

    if not env_file.is_file() and example_file.is_file():
        shutil.copy2(example_file, env_file)
        created = True

    from providers.base import read_env_var

    frontend_key = bool(read_env_var("GEMINI_API_KEY_MAIN", "").strip())

    configured_providers: list[str] = []
    try:
        from providers.catalog import get_catalog_provider, list_catalog_provider_names

        for name in list_catalog_provider_names():
            prov = get_catalog_provider(name)
            if prov and prov.is_configured():
                configured_providers.append(name)
    except Exception:
        pass

    return {
        "env_path": str(env_file),
        "env_exists": env_file.is_file(),
        "example_exists": example_file.is_file(),
        "created": created,
        "has_frontend_key": frontend_key,
        "has_llm_key": len(configured_providers) > 0,
        "configured_providers": configured_providers,
    }


def _download_hf_single_file(repo_id: str, filename: str, dest_path: Path) -> None:
    from huggingface_hub import hf_hub_download

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = dest_path.parent / "_hf_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        downloaded = hf_hub_download(repo_id=repo_id, filename=filename, local_dir=str(tmp_dir))
        shutil.move(str(downloaded), str(dest_path))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def ensure_all_models(
    *,
    models_dir: Path | None = None,
    download: bool = True,
    quiet: bool = False,
) -> dict[str, Any]:
    """Verify (and optionally download) all required local AI models under `.config/models/`."""
    mdir = Path(models_dir or MODELS_DIR)
    mdir.mkdir(parents=True, exist_ok=True)

    present: list[str] = []
    downloaded: list[str] = []
    missing: list[str] = []
    errors: dict[str, str] = {}

    def _log(msg: str) -> None:
        if not quiet:
            print(msg, flush=True)

    # 1. Cognitive ONNX Embedder (intfloat/multilingual-e5-small)
    embed_dir = mdir / "multilingual-e5-small"
    if (embed_dir / "model.onnx").is_file() and (embed_dir / "tokenizer.json").is_file():
        present.append("multilingual-e5-small")
    elif download:
        try:
            _log(f"[Models] Downloading {_EMBEDDER_REPO_ID} -> {embed_dir} ...")
            from brain.cognitive.memory.embedder import download_onnx_model

            download_onnx_model(
                _EMBEDDER_REPO_ID,
                embed_dir,
                query_prefix="query: ",
                passage_prefix="passage: ",
            )
            downloaded.append("multilingual-e5-small")
        except Exception as exc:
            missing.append("multilingual-e5-small")
            errors["multilingual-e5-small"] = str(exc)
    else:
        missing.append("multilingual-e5-small")

    # 2. Cognitive ONNX NLI Cross-Encoder (MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli)
    nli_dir = mdir / "multilingual-MiniLMv2-L6-mnli-xnli"
    nli_ready = (
        ((nli_dir / "onnx" / "model.onnx").is_file() and (nli_dir / "onnx" / "tokenizer.json").is_file())
        or ((nli_dir / "model.onnx").is_file() and (nli_dir / "tokenizer.json").is_file())
    )
    if nli_ready:
        present.append("multilingual-MiniLMv2-L6-mnli-xnli")
    elif download:
        try:
            _log(f"[Models] Downloading {_NLI_REPO_ID} -> {nli_dir} ...")
            from huggingface_hub import snapshot_download

            nli_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=_NLI_REPO_ID,
                local_dir=str(nli_dir),
                allow_patterns=["onnx/*"],
            )
            downloaded.append("multilingual-MiniLMv2-L6-mnli-xnli")
        except Exception as exc:
            missing.append("multilingual-MiniLMv2-L6-mnli-xnli")
            errors["multilingual-MiniLMv2-L6-mnli-xnli"] = str(exc)
    else:
        missing.append("multilingual-MiniLMv2-L6-mnli-xnli")

    # 3. HuggingFace single-file ONNX models (Silero VAD + WeSpeaker CAM++)
    for rel_path, (repo_id, remote_file) in _HF_SINGLE_FILE_MODELS.items():
        target = mdir / rel_path
        if target.is_file() and target.stat().st_size > 100_000:
            present.append(rel_path)
        elif download:
            try:
                _log(f"[Models] Downloading {repo_id}/{remote_file} -> {target.name} ...")
                _download_hf_single_file(repo_id, remote_file, target)
                downloaded.append(rel_path)
            except Exception as exc:
                missing.append(rel_path)
                errors[rel_path] = str(exc)
        else:
            missing.append(rel_path)

    # 4. MediaPipe Task Models (Face & Hand Landmarkers)
    for rel_path, url in _MEDIAPIPE_URLS.items():
        target = mdir / rel_path
        if target.is_file() and target.stat().st_size > 100_000:
            present.append(rel_path)
        elif download:
            try:
                _log(f"[Models] Downloading {target.name} ...")
                target.parent.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(url, target)
                downloaded.append(rel_path)
            except Exception as exc:
                missing.append(rel_path)
                errors[rel_path] = str(exc)
        else:
            missing.append(rel_path)

    return {
        "models_dir": str(mdir),
        "present": present,
        "downloaded": downloaded,
        "missing": missing,
        "errors": errors,
        "all_ready": len(missing) == 0,
    }


def has_enrolled_voiceprint(project_root: Path | None = None) -> bool:
    """Return True if at least one `.npz` speaker voiceprint exists."""
    root = project_root or PROJECT_ROOT
    vp_dir = root / "src" / "speech" / "filters" / ".voiceprints"
    if not vp_dir.is_dir():
        return False
    return any(vp_dir.glob("*.npz"))


def ensure_voice_enrolled(
    *,
    project_root: Path | None = None,
    launch_gui: bool = True,
    quiet: bool = False,
) -> dict[str, Any]:
    """Launch `src/speech/filters/enroll_gui.py` when no voiceprint is enrolled yet."""
    root = project_root or PROJECT_ROOT
    if has_enrolled_voiceprint(root):
        return {"enrolled": True, "launched": False}

    skip = os.environ.get("AYU_SKIP_VOICE_ENROLL", "").strip().lower() in ("1", "true", "yes")
    if not launch_gui or skip:
        return {"enrolled": False, "launched": False}

    if not quiet:
        print("[Voiceprint] No enrolled voiceprint found — launching Voice Enrollment GUI...")
    rc = 0
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "src.speech.filters.enroll_gui"],
            cwd=str(root),
            check=False,
        )
        rc = proc.returncode
    except Exception as exc:
        if not quiet:
            print(f"[Voiceprint] WARN: Could not launch enroll_gui: {exc}", file=sys.stderr)
        return {"enrolled": False, "launched": False, "error": str(exc)}

    return {
        "enrolled": has_enrolled_voiceprint(root),
        "launched": True,
        "returncode": rc,
    }


def _read_env_kv(env_path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    if not env_path.is_file():
        return vals
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def ensure_callsigns_configured(
    project_root: Path | None = None,
    *,
    force_prompt: bool = False,
    check_only: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """Ensure user and AI callsigns are configured; prompt interactively on first setup."""
    import json

    root = Path(project_root or PROJECT_ROOT)
    env_file = root / ".env"
    settings_file = root / ".config" / "config" / "user" / "app_settings.json"

    env_vals = _read_env_kv(env_file)
    settings: dict[str, Any] = {}
    if settings_file.is_file():
        try:
            loaded = json.loads(settings_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                settings = loaded
        except Exception:
            pass

    existing_user = (
        env_vals.get("AYU_USER_CALLSIGN")
        or str(settings.get("user_callsign") or settings.get("user_name") or "").strip()
    )
    existing_bot = (
        env_vals.get("AYU_BOT_CALLSIGN")
        or str(settings.get("bot_callsign") or settings.get("assistant_name") or "").strip()
    )

    needs_setup = force_prompt or not (existing_user and existing_bot)
    skip_prompt = os.environ.get("AYU_SKIP_CALLSIGN_PROMPT", "").strip().lower() in ("1", "true", "yes")
    is_tty = False
    try:
        is_tty = bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        is_tty = False

    user_val = existing_user or DEFAULT_USER_CALLSIGN
    bot_val = existing_bot or DEFAULT_BOT_CALLSIGN
    prompted = False
    updated = False

    if needs_setup and not check_only and not skip_prompt and is_tty:
        if not quiet:
            print("\n[Setup] Identity & Callsigns (press Enter to accept defaults):", flush=True)
        try:
            print(f"  How should the AI address you? [{user_val}]: ", end="", flush=True)
            raw_user = input().strip()
            print(f"  What would you like to name your AI? [{bot_val}]: ", end="", flush=True)
            raw_bot = input().strip()
            user_val = raw_user or user_val
            bot_val = raw_bot or bot_val
            prompted = True
            updated = True
        except (EOFError, KeyboardInterrupt):
            pass

    if updated or (not existing_user or not existing_bot):
        set_callsigns(
            user_callsign=user_val,
            bot_callsign=bot_val,
            persist_env=env_file.is_file() or updated,
            persist_settings=True,
            env_path=env_file,
            settings_path=settings_file,
        )
        if not quiet and updated:
            print(f"[Setup] Saved callsigns: User='{user_val}', AI='{bot_val}'")

    return {
        "user_callsign": user_val,
        "bot_callsign": bot_val,
        "prompted": prompted,
        "updated": updated,
    }


def run_onboarding_preflight(
    *,
    project_root: Path | None = None,
    download_models: bool = True,
    check_only: bool = False,
    enroll_voice: bool = True,
    force_callsigns: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """Run first-time `.env` initialization, callsign setup, model verification/download, and voice enrollment."""
    env_info = ensure_env_initialized(project_root)
    callsigns_info = ensure_callsigns_configured(
        project_root,
        force_prompt=force_callsigns,
        check_only=check_only,
        quiet=quiet,
    )
    model_info = ensure_all_models(download=(download_models and not check_only), quiet=quiet)

    if not quiet:
        if env_info["created"]:
            print(f"[Setup] Created {env_info['env_path']} from .env.example.")
        if not env_info.get("has_frontend_key"):
            print(
                "\n[Guide] GEMINI_API_KEY_MAIN is not set in .env (REQUIRED for Frontend Live AI voice/chat).\n"
                "  -> Open .env and paste your Gemini key into GEMINI_API_KEY_MAIN=...\n"
            )
        if not env_info["has_llm_key"]:
            print(
                "[Guide] No DevAgent/backend LLM provider key is configured yet in .env.\n"
                "  -> Add at least ONE for DevAgent tasks: GEMINI_API_KEY, CLOUDFLARE_API_KEY + CLOUDFLARE_ACCOUNT_ID, OPENROUTER_API_KEY, or GROQ_API_KEY.\n"
                "  -> Or paste a key in AYU chat anytime and say 'configure this provider' (uses configure_env).\n"
                "  -> Useful commands: `ayu doctor` | `ayu status` | `ayu models` | `ayu logs -f`\n"
            )
        if model_info["downloaded"]:
            print(f"[Models] Downloaded {len(model_info['downloaded'])} model(s): {', '.join(model_info['downloaded'])}")
        if model_info["errors"]:
            for name, err in model_info["errors"].items():
                print(f"[Models] WARN: Could not download {name}: {err}", file=sys.stderr)

    voice_info = ensure_voice_enrolled(
        project_root=project_root,
        launch_gui=(enroll_voice and not check_only and model_info.get("all_ready", True)),
        quiet=quiet,
    )

    return {"env": env_info, "callsigns": callsigns_info, "models": model_info, "voice": voice_info}


if __name__ == "__main__":
    _check_only = "--check-only" in sys.argv
    _no_models = "--no-models" in sys.argv
    _set_names = "--set-names" in sys.argv
    _res = run_onboarding_preflight(
        download_models=not _no_models,
        check_only=_check_only,
        force_callsigns=_set_names,
    )
    if _check_only and not _res["models"]["all_ready"]:
        sys.exit(1)

