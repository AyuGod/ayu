"""
CLI entry point for standalone Cognitive Engine operations.
Usage:
    python -m brain.cognitive download-model --repo intfloat/multilingual-e5-small --dir .config/models/multilingual-e5-small
    python -m brain.cognitive reindex
    python -m brain.cognitive tui
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Cognitive Engine Adapter CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    dl = sub.add_parser("download-model", help="Download a local ONNX embedding model & tokenizer")
    dl.add_argument("--repo", default="intfloat/multilingual-e5-small")
    dl.add_argument("--dir", required=True)
    dl.add_argument("--onnx-file", default=None)

    sub.add_parser("reindex", help="Upgrade stored vector embeddings to active ONNX embedder")
    sub.add_parser("tui", help="Launch Cognitive TUI dashboard")

    args = parser.parse_args()
    if args.cmd == "download-model":
        from brain.cognitive.memory.embedder import download_onnx_model
        out = download_onnx_model(args.repo, Path(args.dir), onnx_filename=args.onnx_file)
        print(f"Downloaded ONNX embedder to: {out}")
    elif args.cmd == "reindex":
        from brain.cognitive.adapter import CognitiveAdapter
        ad = CognitiveAdapter.from_config()
        total = 0
        while True:
            n = ad.reindex_embeddings(batch_size=128)
            total += n
            if n == 0:
                break
        ad.close()
        print(f"Re-indexed {total} event embeddings.")
    elif args.cmd == "tui":
        from brain.cognitive.tui import main as tui_main
        tui_main()


if __name__ == "__main__":
    main()

