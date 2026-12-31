"""What the oil price really did after similar past events. History only: no weights, no shrinking, no forecast.

This is the only place where these figures are worked out. Every screen reads them from the API.
"""

from __future__ import annotations

import math
from datetime import datetime
from statistics import median
from typing import Iterable

from app.schemas.news import SimilarEventHistory

# With n separate draws, the lowest and highest of them hold the true median in 1 - 2^(1-n) of the cases:
# 94% with 5 and 97% with 6. So 6 is the smallest number at which our range means something (95%).
# We count start days, not headlines: ten headlines of one day saw one price move, not ten.
MIN_SIMILAR_EVENT_DAYS = 6


def summarize_similar_event_moves(moves: Iterable[tuple[datetime, float]]) -> SimilarEventHistory:
    """Plain median, lowest and highest price move of ``(start of the event, log return)`` pairs.

    Pass only events with a known outcome. Below the minimum the figures are None (unknown), never 0.
    """
    known_moves = list(moves)
    start_days = {started_at.date() for started_at, _ in known_moves}
    history = SimilarEventHistory(
        event_count=len(known_moves),
        event_day_count=len(start_days),
        min_event_days=MIN_SIMILAR_EVENT_DAYS,
    )
    if len(start_days) < MIN_SIMILAR_EVENT_DAYS:
        return history

    moves_pct = [(math.exp(log_return) - 1.0) * 100.0 for _, log_return in known_moves]
    history.median_pct = round(median(moves_pct), 2)
    history.lowest_pct = round(min(moves_pct), 2)
    history.highest_pct = round(max(moves_pct), 2)
    return history
