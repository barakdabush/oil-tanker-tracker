"""How bullish or bearish the headlines are, in one number. It says what the news says, not where the price will go."""

from __future__ import annotations

import math
from typing import NamedTuple, Sequence

from app.models.news import NewsEvent

LABEL_LIMIT = 0.4  # A smaller sum of the headlines counts as mixed


class NewsPressure(NamedTuple):
    net: float
    score: int  # -100 (only bearish headlines) to +100 (only bullish headlines)
    label: str


def measure_news_pressure(events: Sequence[NewsEvent]) -> NewsPressure:
    """Sum of the direction of every headline, weighted by its importance."""
    net = round(sum((e.effective_direction or 0.0) * ((e.prior_rank_score or 0.0) / 100.0) for e in events), 2)
    if not events:
        label = "No headlines"
    elif net >= LABEL_LIMIT:
        label = "Mostly bullish headlines"
    elif net <= -LABEL_LIMIT:
        label = "Mostly bearish headlines"
    else:
        label = "Mixed headlines"
    return NewsPressure(net=net, score=round(math.tanh(net / 4.0) * 100.0), label=label)
