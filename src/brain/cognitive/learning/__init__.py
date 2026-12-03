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
    DelayArm,
    ThompsonActionBandit,
)
from brain.cognitive.learning.db_flusher import AsyncBatchDatabaseFlusher
from brain.cognitive.learning.dual_ascent import (
    DualAscentCalibrator,
    DualController,
    FeedbackObservation,
)
from brain.cognitive.learning.feedback_router import (
    FeatureSnapshot,
    Labels,
    SplitHeadLearner,
    delivery_propensity,
    net_value_lcb,
    required_n,
    route_feedback,
    route_feedback_labels,
    select_uplift_cards,
    uplift_labels,
    wilson_upper,
)
from brain.cognitive.learning.propensity_log import PropensityLogger, PropensityRecord
from brain.cognitive.learning.shadow_mode import ShadowDecision, ShadowEvaluationHarness
from brain.cognitive.learning.uplift_review import (
    UpliftReviewCard,
    select_daily_uplift_review_cards,
)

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
