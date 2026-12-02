"""
A.Y.U. Cognitive Engine v4.1 — Knob-Driven Parameter Compiler (P-18)
═════════════════════════════════════════════════════════════════════
Replaces uncalibrated heuristics with 3 user-facing controls:
  1. focus_strictness kappa_focus in [0.0, 1.0] (default: 0.60)
  2. hourly_budget_max B_max in {1..8} (default: 3)
  3. privacy_mode M_priv in {"STRICT_LOCAL", "PSEUDONYMIZED_CLOUD", "HYBRID"}

Compiles into deterministic internal mathematical parameters:
  - theta_base = 0.45 + 0.35 * kappa_focus
  - theta_single = min(0.95, max(0.75, theta_base + 0.10))  [P-18 Ordering Invariant]
  - c0 = 0.25 + 0.50 * kappa_focus
  - theta_topic = 0.15 + 0.25 * kappa_focus
  - alpha_annoy = 0.10 - 0.06 * kappa_focus
  - beta_miss = 0.10 + 0.15 * kappa_focus
  - s_floor = 0.10 + 0.08 * kappa_focus
  - tau_a_s = 2.0 * 3600.0 (unified seconds standard)
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Literal, Optional, Union

from brain.cognitive.utils import clamp

PrivacyMode = Literal["STRICT_LOCAL", "PSEUDONYMIZED_CLOUD", "HYBRID"]
PRIVACY_MODES = ("STRICT_LOCAL", "PSEUDONYMIZED_CLOUD", "HYBRID")


def _default_config_path() -> Path:
    from brain.cognitive.core.config import get_cognitive_config
    return get_cognitive_config().config_file or Path("config.json")


@dataclass(frozen=True)
class CompiledParams:
    """Deterministic mathematical parameters compiled from UserKnobs (v4.1)."""
    focus: float
    hourly_budget: int
    privacy_mode: str
    theta_base: float
    theta_single: float  # [P-18] theta_single - theta_base >= 0.10 invariant
    c0: float
    theta_topic: float
    alpha_annoy: float
    beta_miss: float
    s_floor: float
    gamma_inh: float = 0.70
    w_acc: float = 0.55
    tau_a_s: float = 7200.0  # 2.0 * 3600
    kappa_escalate: float = 0.25
    pi_min_digest: float = 0.20
    c_wait: float = 0.01

    # Aliases for backward compatibility with v3/v4 modules
    @property
    def focus_strictness(self) -> float:
        return self.focus

    @property
    def hourly_budget_max(self) -> int:
        return self.hourly_budget

    @property
    def c0_interruption(self) -> float:
        return self.c0

    @property
    def topic_switch_guard(self) -> float:
        return self.theta_topic

    @property
    def target_annoyance(self) -> float:
        return self.alpha_annoy

    @property
    def tau_a_hours(self) -> float:
        return self.tau_a_s / 3600.0


# Backward compatibility alias
Params = CompiledParams


def compile_knobs(
    focus: float = 0.60,
    hourly_budget: int = 3,
    privacy_mode: str = "HYBRID",
) -> CompiledParams:
    """
    Compiles knobs into mathematical parameters enforcing the ordering invariant:
    theta_single - theta_base >= 0.10 for all kappa in [0, 1].
    """
    if privacy_mode not in PRIVACY_MODES:
        raise ValueError(f"privacy_mode must be one of {PRIVACY_MODES}")
    if not (1 <= hourly_budget <= 8):
        raise ValueError("hourly_budget must be in 1..8")

    k = clamp(float(focus), 0.0, 1.0)
    tb = 0.45 + 0.35 * k
    return CompiledParams(
        focus=k,
        hourly_budget=hourly_budget,
        privacy_mode=privacy_mode,
        theta_base=tb,
        theta_single=min(0.95, max(0.75, tb + 0.10)),
        c0=0.25 + 0.50 * k,
        theta_topic=0.15 + 0.25 * k,
        alpha_annoy=0.10 - 0.06 * k,
        beta_miss=0.10 + 0.15 * k,
        s_floor=0.10 + 0.08 * k,
    )


@dataclass(frozen=True)
class UserKnobs:
    """
    User-facing controls that govern the cognitive engine behavior.
    """
    focus_strictness: float = 0.60
    hourly_budget_max: int = 3
    privacy_mode: str = "HYBRID"

    def __post_init__(self) -> None:
        object.__setattr__(self, "focus_strictness", clamp(self.focus_strictness, 0.0, 1.0))
        budget = max(1, min(8, self.hourly_budget_max))
        object.__setattr__(self, "hourly_budget_max", budget)
        mode = self.privacy_mode.upper().strip()
        if mode not in PRIVACY_MODES:
            mode = "HYBRID"
        object.__setattr__(self, "privacy_mode", mode)

    def compile_params(self) -> CompiledParams:
        """Compiles UserKnobs into a full CompiledParams structure."""
        return compile_knobs(
            focus=self.focus_strictness,
            hourly_budget=self.hourly_budget_max,
            privacy_mode=self.privacy_mode,
        )

    @property
    def c0_interruption(self) -> float:
        return self.compile_params().c0_interruption

    def to_dict(self) -> Dict[str, Any]:
        return {
            "focus_strictness": self.focus_strictness,
            "hourly_budget_max": self.hourly_budget_max,
            "privacy_mode": self.privacy_mode,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UserKnobs":
        return cls(
            focus_strictness=float(data.get("focus_strictness", 0.60)),
            hourly_budget_max=int(data.get("hourly_budget_max", 3)),
            privacy_mode=str(data.get("privacy_mode", "HYBRID")),
        )

    @classmethod
    def default_config_path(cls) -> Path:
        return _default_config_path()

    def save_to_file(self, filepath: Optional[Union[str, Path]] = None) -> Path:
        path = Path(filepath) if filepath else self.default_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)
        return path

    @classmethod
    def load_from_file(cls, filepath: Optional[Union[str, Path]] = None) -> "UserKnobs":
        path = Path(filepath) if filepath else cls.default_config_path()
        if not path.is_file():
            return cls()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return cls.from_dict(data)
        except Exception:
            return cls()
