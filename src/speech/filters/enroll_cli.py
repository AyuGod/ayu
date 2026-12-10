"""
src/speech/filters/enroll_cli.py
═══════════════════════════════════════════════════════════════════════════════
Interactive Voice Enrollment CLI for A.Y.U.

Records microphone utterances and enrolls them as voiceprints via the
SpeechAddresseePipeline. Supports:

- Enrolling new voices by voice_id ("ayush", "mom", "roommate").
- Listing all enrolled voices.
- Testing verification against enrolled voices.
- Removing individual voices or resetting all.

Usage:
    python -m src.speech.filters.enroll_cli enroll --id ayush --samples 5
    python -m src.speech.filters.enroll_cli list
    python -m src.speech.filters.enroll_cli test
    python -m src.speech.filters.enroll_cli remove --id roommate
    python -m src.speech.filters.enroll_cli reset

Requires: sounddevice, numpy
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import numpy as np

# ── Audio Recording ───────────────────────────────────────────────────────────

_SAMPLE_RATE = 16000
_CHANNELS = 1
_DTYPE = "float32"


def _record_utterance(
    duration: float = 3.0,
    sample_rate: int = _SAMPLE_RATE,
    countdown: bool = True,
) -> np.ndarray:
    """
    Records a single utterance from the default microphone.
    Returns float32 numpy array at the specified sample rate.
    """
    try:
        import sounddevice as sd
    except ImportError:
        print("\n[ERROR] sounddevice is required for voice enrollment.")
        print("  Install with: pip install sounddevice")
        sys.exit(1)

    if countdown:
        print("  Recording in: ", end="", flush=True)
        for i in range(3, 0, -1):
            print(f"{i}...", end=" ", flush=True)
            time.sleep(1)
        print("NOW!", flush=True)
    else:
        print("  Recording...", flush=True)

    frames = int(duration * sample_rate)
    audio = sd.rec(
        frames=frames,
        samplerate=sample_rate,
        channels=_CHANNELS,
        dtype=_DTYPE,
        blocking=True,
    )

    # Flatten to 1D
    audio = audio.flatten()

    # Check if audio has any signal
    rms = np.sqrt(np.mean(audio ** 2))
    if rms < 0.005:
        print("  ⚠ WARNING: Very low audio level detected. Make sure your microphone is working.")

    print(f"  ✓ Recorded {duration:.1f}s ({len(audio)} samples, RMS={rms:.4f})")
    return audio


# ── CLI Commands ──────────────────────────────────────────────────────────────

def _get_pipeline():
    """Creates a fresh SpeechAddresseePipeline instance."""
    _root = Path(__file__).resolve().parents[3]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    from core.config import PROJECT_ROOT as project_root
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from src.speech.filters import SpeechAddresseePipeline
    return SpeechAddresseePipeline()


def cmd_enroll(args):
    """Enroll a voice with the given voice_id."""
    pipeline = _get_pipeline()
    voice_id = args.id
    num_samples = args.samples
    duration = args.duration

    print("\n╔══════════════════════════════════════════════════════╗")
    print(f"║  A.Y.U Voice Enrollment — ID: '{voice_id}'")
    print(f"║  Recording {num_samples} utterances of {duration:.1f}s each")
    print("╚══════════════════════════════════════════════════════╝\n")

    # Check if voice_id already exists
    existing = pipeline.speaker_verifier.list_voices()
    if voice_id in existing:
        print(f"  ℹ Voice '{voice_id}' is already enrolled ({pipeline.speaker_verifier.get_voice_info(voice_id)}).")
        response = input("  Overwrite? (y/n): ").strip().lower()
        if response != "y":
            print("  Cancelled.")
            return

    print("  TIPS for best enrollment:")
    print("  • Speak naturally — say different things each time.")
    print("  • Include commands, questions, and casual speech.")
    print("  • Vary your tone slightly (normal, quiet, emphatic).")
    print("  • Stay at your normal distance from the laptop.\n")

    suggested_prompts = [
        "Say a command:    'Find memory_cortex.py'",
        "Ask a question:   'What happened to the last build?'",
        "Use the name:     'Hey AYU, check the Z drive'",
        "Hindi/Hinglish:   'Dekho kya hua test mein'",
        "Quiet/casual:     'Show me the logs' (softer voice)",
    ]

    clips: list[np.ndarray] = []
    for i in range(num_samples):
        prompt = suggested_prompts[i] if i < len(suggested_prompts) else f"Say anything natural ({i+1}/{num_samples})"
        print(f"\n  [{i+1}/{num_samples}] {prompt}")
        clip = _record_utterance(duration=duration)
        clips.append(clip)

        if i < num_samples - 1:
            time.sleep(0.5)

    print(f"\n  Enrolling {len(clips)} samples for '{voice_id}'...")
    samples_input: list[np.ndarray | bytes] = list(clips)  # type-safe copy
    success = pipeline.enroll_user_voice(samples_input, voice_id=voice_id)

    if success:
        info = pipeline.speaker_verifier.get_voice_info(voice_id)
        print(f"\n  ✅ SUCCESS: Voice '{voice_id}' enrolled!")
        if info is not None:
            print(f"     Samples averaged: {info['samples_count']}")
            print(f"     Embedding dimension: {info['embedding_dim']}")
            print(f"     Stored at: {info['profile_path']}")

        # Verification self-test
        print("\n  Running self-verification test...")
        test_clip = _record_utterance(duration=2.0, countdown=False)
        is_match, similarity, matched_id = pipeline.speaker_verifier.verify_speaker(test_clip)
        if is_match:
            print(f"  ✅ Verified as '{matched_id}' (similarity={similarity:.3f})")
        else:
            print(f"  ⚠ Self-verification score low ({similarity:.3f}). Try re-enrolling with clearer audio.")
    else:
        print(f"\n  ❌ FAILED: Could not enroll voice '{voice_id}'. Check audio quality.")


def cmd_list(args):
    """List all enrolled voices."""
    pipeline = _get_pipeline()
    voices = pipeline.speaker_verifier.list_voices()

    print(f"\n  Enrolled Voices ({len(voices)}):")
    print(f"  {'─' * 50}")

    if not voices:
        print("  (none)")
        print("\n  Enroll a voice with:  python -m src.speech.filters.enroll_cli enroll --id <name>")
        return

    for vid in voices:
        info = pipeline.speaker_verifier.get_voice_info(vid)
        if info:
            print(f"  • {vid:<20} {info['samples_count']:>3} samples  dim={info['embedding_dim']}")
        else:
            print(f"  • {vid:<20} (metadata unavailable)")


def cmd_test(args):
    """Test voice verification against all enrolled voices."""
    pipeline = _get_pipeline()
    voices = pipeline.speaker_verifier.list_voices()

    if not voices:
        print("\n  No voices enrolled. Enroll first with:")
        print("    python -m src.speech.filters.enroll_cli enroll --id <name>")
        return

    print(f"\n  Enrolled voices: {', '.join(voices)}")
    print(f"  Threshold: {pipeline.speaker_verifier.threshold}")
    print(f"\n  Speak now for verification test ({args.duration:.1f}s)...")

    clip = _record_utterance(duration=args.duration)
    is_match, similarity, matched_id = pipeline.speaker_verifier.verify_speaker(clip)
    details = (
        pipeline.speaker_verifier.get_last_verification_details()
        if hasattr(pipeline.speaker_verifier, "get_last_verification_details")
        else {}
    )
    target_vid = matched_id or details.get("best_candidate_voice_id")
    v_th = pipeline.speaker_verifier.get_voice_threshold(target_vid)

    print("\n  ┌─────────────────────────────────────┐")
    if is_match:
        print(f"  │  ✅ MATCH: '{matched_id}'")
    else:
        print("  │  ❌ NO MATCH (unknown speaker)")
    print(f"  │  Similarity: {similarity:.3f}")
    print(f"  │  Threshold:  {v_th:.3f}")
    print("  └─────────────────────────────────────┘")


def cmd_remove(args):
    """Remove a specific enrolled voice."""
    pipeline = _get_pipeline()
    voice_id = args.id

    voices = pipeline.speaker_verifier.list_voices()
    if voice_id not in voices:
        print(f"\n  Voice '{voice_id}' not found. Enrolled: {voices}")
        return

    response = input(f"\n  Remove voice '{voice_id}'? This cannot be undone. (y/n): ").strip().lower()
    if response != "y":
        print("  Cancelled.")
        return

    success = pipeline.speaker_verifier.remove_voice(voice_id)
    if success:
        print(f"  ✅ Voice '{voice_id}' removed.")
    else:
        print(f"  ❌ Failed to remove voice '{voice_id}'.")


def cmd_reset(args):
    """Remove all enrolled voices."""
    pipeline = _get_pipeline()
    voices = pipeline.speaker_verifier.list_voices()

    if not voices:
        print("\n  No voices enrolled. Nothing to reset.")
        return

    print(f"\n  This will remove ALL {len(voices)} enrolled voices: {', '.join(voices)}")
    response = input("  Are you sure? (y/n): ").strip().lower()
    if response != "y":
        print("  Cancelled.")
        return

    pipeline.reset_enrollment()
    print(f"  ✅ All {len(voices)} voiceprints cleared.")


def cmd_calibrate(args):
    """Auto-calibrate thresholds from telemetry data."""
    pipeline = _get_pipeline()
    metrics = pipeline.get_metrics()

    print("\n  Calibration Metrics:")
    print(f"  {'─' * 40}")
    for key, value in metrics.items():
        print(f"  {key:<25} {value}")


def _load_audio_clips_from_dir(folder: Path, chunk_s: float = 2.5, sample_rate: int = _SAMPLE_RATE) -> list[np.ndarray]:
    """Loads .wav and .npy audio files from a directory and chunks long files."""
    import wave

    clips: list[np.ndarray] = []
    chunk_len = int(chunk_s * sample_rate)
    if not folder.is_dir():
        return clips
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        arr: np.ndarray | None = None
        if path.suffix.lower() == ".npy":
            arr = np.asarray(np.load(path), dtype=np.float32).reshape(-1)
        elif path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path), "rb") as wf:
                    ch = wf.getnchannels()
                    sw = wf.getsampwidth()
                    sr = wf.getframerate()
                    raw = wf.readframes(wf.getnframes())
                if sw == 2:
                    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                elif sw == 4:
                    pcm = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
                else:
                    continue
                if ch > 1:
                    pcm = pcm.reshape(-1, ch).mean(axis=1)
                if sr != sample_rate and len(pcm) > 1:
                    new_len = int(len(pcm) * sample_rate / sr)
                    pcm = np.interp(np.linspace(0, len(pcm) - 1, new_len), np.arange(len(pcm)), pcm).astype(np.float32)
                arr = pcm
            except Exception as e:
                print(f"  Skipped {path.name}: {e}")
        if arr is None or len(arr) < int(sample_rate * 0.4):
            continue
        if len(arr) <= chunk_len:
            clips.append(arr)
        else:
            for start in range(0, len(arr) - int(sample_rate * 0.8), chunk_len):
                clips.append(arr[start : start + chunk_len])
    return clips


def cmd_cohort_import(args):
    """Import non-owner .wav/.npy clips into the AS-Norm background cohort."""
    pipeline = _get_pipeline()
    sv = pipeline.speaker_verifier
    clips = _load_audio_clips_from_dir(Path(args.dir), chunk_s=args.chunk_s)
    if not clips:
        print(f"  No valid .wav/.npy clips found in {args.dir}")
        return
    added = sum(1 for c in clips if sv.add_cohort_sample(c))
    total = len(sv._cohort_embeddings) if sv._cohort_embeddings is not None else 0
    print(f"  Imported {added} cohort clip(s) -> total AS-Norm cohort size: {total}")


def cmd_cohort_record(args):
    """Record non-owner / TV / room audio clips into the AS-Norm cohort."""
    pipeline = _get_pipeline()
    sv = pipeline.speaker_verifier
    print(f"\n  Recording {args.count} non-owner clips ({args.duration}s each) for AS-Norm cohort...")
    added = 0
    for idx in range(args.count):
        input(f"  [{idx + 1}/{args.count}] Press ENTER and play TV/other voice... ")
        audio = _record_utterance(duration=args.duration, countdown=False)
        if sv.add_cohort_sample(audio):
            added += 1
            print(f"  Added sample {idx + 1}.")
        else:
            print(f"  Sample {idx + 1} skipped (too short/quiet).")
    total = len(sv._cohort_embeddings) if sv._cohort_embeddings is not None else 0
    print(f"  Done! Added {added} sample(s) -> total AS-Norm cohort size: {total}")


def cmd_qmf_fit(args):
    """Fit QMF logistic scorer weights on labeled owner and impostor audio folders."""
    from .speaker_verifier import QmfScorer, _estimate_signal_quality

    pipeline = _get_pipeline()
    sv = pipeline.speaker_verifier
    if args.voice_id not in sv.list_voices():
        print(f"  Voice '{args.voice_id}' is not enrolled. Enrolled: {sv.list_voices()}")
        return

    owner_clips = _load_audio_clips_from_dir(Path(args.owner_dir))
    impostor_clips = _load_audio_clips_from_dir(Path(args.impostor_dir))
    if len(owner_clips) < 2 or len(impostor_clips) < 2:
        print(f"  Need >= 2 owner and >= 2 impostor clips (got {len(owner_clips)} owner, {len(impostor_clips)} impostor).")
        return

    feats: list[np.ndarray] = []
    labels: list[float] = []
    for label, group in ((1.0, owner_clips), (0.0, impostor_clips)):
        for clip in group:
            sv.verify_speaker(clip)
            det = sv.get_last_verification_details()
            sim = float(det.get("best_similarity", 0.0))
            z = float(det.get("speaker_z") or 0.0)
            dur, snr = _estimate_signal_quality(clip)
            feats.append(QmfScorer.build_features(sim, z, dur, snr))
            labels.append(label)

    X = np.stack(feats)
    y = np.array(labels, dtype=np.float64)
    res = sv.qmf_scorer.fit(X, y)
    probs = np.array([sv.qmf_scorer.predict_proba(f[0], f[1], math.expm1(f[2]), f[3] * 20.0) for f in X])
    far = float(np.mean(probs[y == 0.0] >= sv.qmf_threshold))
    frr = float(np.mean(probs[y == 1.0] < sv.qmf_threshold))
    print(f"  QMF fitted on {res['n_samples']} clips (acc={res['accuracy']:.3f}, FAR={far:.3f}, FRR={frr:.3f})")


def cmd_gui(args):
    """Launch the modern voice enrollment and verification GUI."""
    from .enroll_gui import launch_enrollment_gui
    launch_enrollment_gui()


# ── Main Entry Point ──────────────────────────────────────────────────────────

def main():
    import os
    import subprocess

    if os.environ.get("AYU_VENV_REEXEC") != "1":
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            root = Path(__file__).resolve().parents[3]
            venv_py = root / ".venv" / "Scripts" / "python.exe"
            if venv_py.is_file() and Path(sys.executable).resolve() != venv_py.resolve():
                env = dict(os.environ)
                env["AYU_VENV_REEXEC"] = "1"
                sys.exit(subprocess.call([str(venv_py), "-m", "src.speech.filters.enroll_cli", *sys.argv[1:]], env=env))

    parser = argparse.ArgumentParser(
        description="A.Y.U Voice Enrollment CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  Enroll your voice:        %(prog)s enroll --id ayush --samples 5
  Enroll another person:    %(prog)s enroll --id mom --samples 3
  List all voices:          %(prog)s list
  Test verification:        %(prog)s test
  Remove a voice:           %(prog)s remove --id roommate
  Reset all voices:         %(prog)s reset
  View calibration metrics: %(prog)s calibrate
        """,
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # enroll
    p_enroll = subparsers.add_parser("enroll", help="Enroll a new voice")
    p_enroll.add_argument("--id", required=True, help="Voice ID (e.g. 'ayush', 'mom')")
    p_enroll.add_argument("--samples", type=int, default=5, help="Number of utterances to record (default: 5)")
    p_enroll.add_argument("--duration", type=float, default=3.0, help="Duration per utterance in seconds (default: 3.0)")
    p_enroll.set_defaults(func=cmd_enroll)

    # list
    p_list = subparsers.add_parser("list", help="List enrolled voices")
    p_list.set_defaults(func=cmd_list)

    # test
    p_test = subparsers.add_parser("test", help="Test voice verification")
    p_test.add_argument("--duration", type=float, default=3.0, help="Recording duration (default: 3.0)")
    p_test.set_defaults(func=cmd_test)

    # remove
    p_remove = subparsers.add_parser("remove", help="Remove a specific voice")
    p_remove.add_argument("--id", required=True, help="Voice ID to remove")
    p_remove.set_defaults(func=cmd_remove)

    # reset
    p_reset = subparsers.add_parser("reset", help="Remove all enrolled voices")
    p_reset.set_defaults(func=cmd_reset)

    # calibrate
    p_cal = subparsers.add_parser("calibrate", help="View calibration metrics")
    p_cal.set_defaults(func=cmd_calibrate)

    # cohort-import
    p_ci = subparsers.add_parser("cohort-import", help="Import non-owner .wav/.npy clips into AS-Norm cohort")
    p_ci.add_argument("--dir", required=True, help="Directory with non-owner audio files")
    p_ci.add_argument("--chunk-s", type=float, default=2.5, help="Chunk duration in seconds (default: 2.5)")
    p_ci.set_defaults(func=cmd_cohort_import)

    # cohort-record
    p_cr = subparsers.add_parser("cohort-record", help="Record non-owner/TV clips into AS-Norm cohort")
    p_cr.add_argument("--count", type=int, default=10, help="Number of clips to record (default: 10)")
    p_cr.add_argument("--duration", type=float, default=2.5, help="Seconds per clip (default: 2.5)")
    p_cr.set_defaults(func=cmd_cohort_record)

    # qmf-fit
    p_qf = subparsers.add_parser("qmf-fit", help="Fit QMF logistic scorer on owner vs impostor audio folders")
    p_qf.add_argument("--owner-dir", required=True, help="Directory with owner audio clips")
    p_qf.add_argument("--impostor-dir", required=True, help="Directory with impostor audio clips")
    p_qf.add_argument("--voice-id", default="Boss", help="Enrolled voice ID (default: Boss)")
    p_qf.set_defaults(func=cmd_qmf_fit)

    # gui
    p_gui = subparsers.add_parser("gui", help="Launch the Voice Enrollment Studio GUI")
    p_gui.set_defaults(func=cmd_gui)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

