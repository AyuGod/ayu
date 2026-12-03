# A.Y.U. Brain (`src/brain/`)

The `src/brain/` package houses A.Y.U.'s cognitive reasoning engine, proactive awareness & affect subsystem, computer vision pipeline, and persistent memory/vault architecture.

## Subpackages

| Subpackage | Purpose | Documentation |
|---|---|---|
| `src/brain/cognitive/` | 7-layer cognitive cascade (`core`, `sensory`, `attention`, `arbitration`, `execution`, `security`, `learning`, `daemon`, `memory`) | [Cognitive Engine Wiki](https://github.com/AyuGod/ayu/wiki/Cognitive-Engine) · [`docs/AYU_COGNITIVE_PAPER.md`](../../docs/AYU_COGNITIVE_PAPER.md) |
| `src/brain/awareness/` | Proactive awareness (`proactive/`), PAD affect & drives, social policy, signal producers, and `vision/` | [Proactive Awareness & Affect Wiki](https://github.com/AyuGod/ayu/wiki/Proactive-Awareness-and-Affect) · [`awareness/README.md`](awareness/README.md) |
| `src/brain/memory/` | SQLite WAL `MemoryManager`, `VaultManager` (`vault/memory.db`, `vault/raw/`), schema migrations, and daily routine tracking | [Memory System & Vault Wiki](https://github.com/AyuGod/ayu/wiki/Memory-System-and-Vault) |
