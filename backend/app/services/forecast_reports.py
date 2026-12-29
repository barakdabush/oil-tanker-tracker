"""The shared, temporarily kept results behind the forecast pages (see ``heavy_reports``)."""

from __future__ import annotations

from typing import Any

from app.schemas.forecast import BottomLineForecastResponse, ForecastReplayResponse
from app.services.heavy_reports import SharedReports

bottom_line_reports: SharedReports[BottomLineForecastResponse] = SharedReports(ttl_seconds=600, max_entries=4)
replay_reports: SharedReports[ForecastReplayResponse] = SharedReports(ttl_seconds=300, max_entries=64)
# Its test period changes by one trading day per day
feature_importance_reports: SharedReports[dict[str, Any]] = SharedReports(ttl_seconds=3600, max_entries=16)
diagnostic_reports: SharedReports[dict[str, Any]] = SharedReports(ttl_seconds=600, max_entries=8)
