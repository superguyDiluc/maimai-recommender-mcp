"""Core analytical and recommendation engines for `maimai-recommender-mcp`.

All engines operate exclusively on the internal Canonical Schema (`schema.py`),
`data.rating` (strictly official `ds` arithmetic), and `SQLiteStore`.
"""

from maimai_recommender_mcp.engine.peer_b50 import (
    PeerB50Engine,
    PeerFreqItem,
    format_peer_bucket,
    parse_peer_bucket,
)
from maimai_recommender_mcp.engine.talent_tree import (
    MAX_PERSONAL_BIAS,
    MIN_PERSONAL_BIAS,
    PersonalDiffResult,
    PlayerTalentProfile,
    TalentTreeEngine,
    is_utage_chart,
)
from maimai_recommender_mcp.engine.tier_recommender import (
    TierRecommenderEngine,
    format_tier_report_markdown,
)

__all__ = [
    "MAX_PERSONAL_BIAS",
    "MIN_PERSONAL_BIAS",
    "PeerB50Engine",
    "PeerFreqItem",
    "PersonalDiffResult",
    "PlayerTalentProfile",
    "TalentTreeEngine",
    "TierRecommenderEngine",
    "format_peer_bucket",
    "format_tier_report_markdown",
    "is_utage_chart",
    "parse_peer_bucket",
]
