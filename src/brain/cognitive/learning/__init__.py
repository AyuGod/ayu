"""
A.Y.U. Cognitive Engine v4.1 — Adaptive Learning Subpackage
══════════════════════════════════════════════════════════
Provides:
  - DualController: Two-way Lagrangian threshold control [P-33].
  - SplitHeadLearner: Split logistic heads with non-negative projection [P-32].
  - Receptivity-conditioned feedback routing [P-31].
  - Exploration propensity and randomized uplift review [P-30, P-34].
  - Contextual bandits & Thompson sampling.
"""

from brain.cognitive.learning.bandit import (
    BanditDecision,
    ContextualLinUCBBandit,
    ThompsonActionBandit,
    DelayArm,
)
from brain.cognitive.learning.db_flusher import AsyncBatchDatabaseFlusher
from brain.cognitive.learning.dual_ascent import (
    DualController,
    DualAscentCalibrator,
    FeedbackObservation,
)
from brain.cognitive.learning.propensity_log import PropensityLogger, PropensityRecord
from brain.cognitive.learning.shadow_mode import ShadowEvaluationHarness, ShadowDecision
from brain.cognitive.learning.feedback_router import (
    Labels,
    route_feedback,
    route_feedback_labels,
    delivery_propensity,
    select_uplift_cards,
    uplift_labels,
    FeatureSnapshot,
    SplitHeadLearner,
    required_n,
    net_value_lcb,
    wilson_upper,
)
from brain.cognitive.learning.uplift_review import select_daily_uplift_review_cards, UpliftReviewCard

__all__ = [
    "BanditDecision",
    "ContextualLinUCBBandit",
    "ThompsonActionBandit",
    "DelayArm",
    "AsyncBatchDatabaseFlusher",
    "DualController",
    "DualAscentCalibrator",
    "FeedbackObservation",
    "PropensityLogger",
    "PropensityRecord",
    "ShadowEvaluationHarness",
    "ShadowDecision",
    "Labels",
    "route_feedback",
    "route_feedback_labels",
    "delivery_propensity",
    "select_uplift_cards",
    "uplift_labels",
    "FeatureSnapshot",
    "SplitHeadLearner",
    "required_n",
    "net_value_lcb",
    "wilson_upper",
    "select_daily_uplift_review_cards",
    "UpliftReviewCard",
]
