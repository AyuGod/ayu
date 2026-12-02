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
import sys
import time
from pathlib import Path
from typing import List, Optional, Union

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
    from src.core.config import PROJECT_ROOT as project_root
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

    print(f"\n╔══════════════════════════════════════════════════════╗")
    print(f"║  A.Y.U Voice Enrollment — ID: '{voice_id}'")
    print(f"║  Recording {num_samples} utterances of {duration:.1f}s each")
    print(f"╚══════════════════════════════════════════════════════╝\n")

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

    clips: List[np.ndarray] = []
    for i in range(num_samples):
        prompt = suggested_prompts[i] if i < len(suggested_prompts) else f"Say anything natural ({i+1}/{num_samples})"
        print(f"\n  [{i+1}/{num_samples}] {prompt}")
        clip = _record_utterance(duration=duration)
        clips.append(clip)

        if i < num_samples - 1:
            time.sleep(0.5)

    print(f"\n  Enrolling {len(clips)} samples for '{voice_id}'...")
    samples_input: List[Union[np.ndarray, bytes]] = list(clips)  # type-safe copy
    success = pipeline.enroll_user_voice(samples_input, voice_id=voice_id)

    if success:
        info = pipeline.speaker_verifier.get_voice_info(voice_id)
        print(f"\n  ✅ SUCCESS: Voice '{voice_id}' enrolled!")
        if info is not None:
            print(f"     Samples averaged: {info['samples_count']}")
            print(f"     Embedding dimension: {info['embedding_dim']}")
            print(f"     Stored at: {info['profile_path']}")

        # Verification self-test
        print(f"\n  Running self-verification test...")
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
        print(f"\n  Enroll a voice with:  python -m src.speech.filters.enroll_cli enroll --id <name>")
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

    print(f"\n  ┌─────────────────────────────────────┐")
    if is_match:
        print(f"  │  ✅ MATCH: '{matched_id}'")
    else:
        print(f"  │  ❌ NO MATCH (unknown speaker)")
    print(f"  │  Similarity: {similarity:.3f}")
    print(f"  │  Threshold:  {v_th:.3f}")
    print(f"  └─────────────────────────────────────┘")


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

    print(f"\n  Calibration Metrics:")
    print(f"  {'─' * 40}")
    for key, value in metrics.items():
        print(f"  {key:<25} {value}")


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

    # gui
    p_gui = subparsers.add_parser("gui", help="Launch the Voice Enrollment Studio GUI")
    p_gui.set_defaults(func=cmd_gui)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

