"""Worldwide AIS coverage switch for aisstream.io, with a self-protecting load guard.

Modes (settings.AIS_COVERAGE_MODE):
- ``zones``: subscribe to the chokepoint / corridor / terminal boxes only (default).
- ``global``: subscribe to the whole world.
- ``global_trial``: whole world for AIS_GLOBAL_TRIAL_MINUTES, then back to zones. Used to
  measure what a worldwide feed costs on the server before committing to it.

In either global mode the guard drops back to zones when the ingest process's memory, the
host's available memory, or event-loop lag cross their limits for several checks in a row.
Peak and average load while global are kept for /api/system/health (integer telemetry).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.config import settings

WORLD_BBOX = (-90.0, -180.0, 90.0, 180.0)  # (min_lat, min_lon, max_lat, max_lon)

REVERT_REASON_CODES = {
    None: 0,
    "trial_complete": 1,
    "process_memory": 2,
    "host_memory": 3,
    "loop_lag": 4,
}


@dataclass
class _Window:
    """Aggregates load samples taken while the global feed is on."""

    samples: int = 0
    seconds: float = 0.0
    msgs: int = 0
    tankers: int = 0
    peak_msgs_per_min: float = 0.0
    peak_rss_mb: float = 0.0
    min_host_available_mb: Optional[float] = None
    peak_loop_lag_ms: float = 0.0


@dataclass
class AISCoverageController:
    mode: str = "zones"
    trial_minutes: float = 60.0
    max_rss_mb: float = 1000.0
    min_host_available_mb: float = 250.0
    max_loop_lag_ms: float = 2000.0
    breach_checks: int = 3

    global_active: bool = field(init=False, default=False)
    revert_reason: Optional[str] = field(init=False, default=None)
    _global_started: Optional[float] = field(init=False, default=None)
    _breaches: int = field(init=False, default=0)
    _last: Optional[tuple[float, int, int]] = field(init=False, default=None)
    _rate_msgs_per_min: float = field(init=False, default=0.0)
    _rate_tankers_per_min: float = field(init=False, default=0.0)
    _rss_mb: float = field(init=False, default=0.0)
    _host_available_mb: float = field(init=False, default=0.0)
    _loop_lag_ms: float = field(init=False, default=0.0)
    _window: _Window = field(init=False, default_factory=_Window)

    def __post_init__(self) -> None:
        if self.mode not in ("zones", "global", "global_trial"):
            raise ValueError(f"unknown AIS coverage mode {self.mode!r}")
        self.global_active = self.mode != "zones"

    @classmethod
    def from_settings(cls) -> "AISCoverageController":
        return cls(
            mode=settings.AIS_COVERAGE_MODE,
            trial_minutes=settings.AIS_GLOBAL_TRIAL_MINUTES,
            max_rss_mb=settings.AIS_GLOBAL_MAX_RSS_MB,
            min_host_available_mb=settings.AIS_GLOBAL_MIN_HOST_AVAILABLE_MB,
            max_loop_lag_ms=settings.AIS_GLOBAL_MAX_LOOP_LAG_MS,
        )

    def subscription_boxes(self, zone_boxes: list[tuple[float, float, float, float]]):
        return [WORLD_BBOX] if self.global_active else list(zone_boxes)

    def sample(
        self,
        now: float,
        msgs_total: int,
        tankers_total: int,
        rss_mb: float,
        host_available_mb: float,
        loop_lag_ms: float,
    ) -> Optional[str]:
        """Record one load sample (monotonic seconds, cumulative counters).

        Returns the revert reason when this sample switches the feed back to zones.
        """
        self._rss_mb, self._host_available_mb, self._loop_lag_ms = rss_mb, host_available_mb, loop_lag_ms
        if self._last is not None and now > self._last[0]:
            dt = now - self._last[0]
            d_msgs = max(0, msgs_total - self._last[1])
            d_tankers = max(0, tankers_total - self._last[2])
            self._rate_msgs_per_min = d_msgs * 60.0 / dt
            self._rate_tankers_per_min = d_tankers * 60.0 / dt
            if self.global_active:
                w = self._window
                w.samples += 1
                w.seconds += dt
                w.msgs += d_msgs
                w.tankers += d_tankers
                w.peak_msgs_per_min = max(w.peak_msgs_per_min, self._rate_msgs_per_min)
        self._last = (now, msgs_total, tankers_total)

        if not self.global_active:
            return None
        if self._global_started is None:
            self._global_started = now
        w = self._window
        w.peak_rss_mb = max(w.peak_rss_mb, rss_mb)
        w.peak_loop_lag_ms = max(w.peak_loop_lag_ms, loop_lag_ms)
        if host_available_mb >= 0 and (
            w.min_host_available_mb is None or host_available_mb < w.min_host_available_mb
        ):
            w.min_host_available_mb = host_available_mb

        breach = None
        if rss_mb > self.max_rss_mb:
            breach = "process_memory"
        elif 0 <= host_available_mb < self.min_host_available_mb:
            breach = "host_memory"
        elif loop_lag_ms > self.max_loop_lag_ms:
            breach = "loop_lag"
        self._breaches = self._breaches + 1 if breach else 0
        if breach and self._breaches >= self.breach_checks:
            return self._revert(breach)
        if self.mode == "global_trial" and now - self._global_started >= self.trial_minutes * 60.0:
            return self._revert("trial_complete")
        return None

    def _revert(self, reason: str) -> str:
        self.global_active = False
        self.revert_reason = reason
        self._breaches = 0
        return reason

    def stats(self) -> dict[str, int]:
        """Integer telemetry (the health endpoint keeps only numeric scalars)."""
        w = self._window
        minutes = w.seconds / 60.0
        return {
            "ais_global_active": int(self.global_active),
            "ais_global_revert_code": REVERT_REASON_CODES.get(self.revert_reason, 0),
            "aisstream_msgs_per_min": round(self._rate_msgs_per_min),
            "aisstream_tanker_positions_per_min": round(self._rate_tankers_per_min),
            "ingest_rss_mb": round(self._rss_mb),
            "host_mem_available_mb": round(self._host_available_mb),
            "loop_lag_ms": round(self._loop_lag_ms),
            "global_minutes_run": round(minutes),
            "global_avg_msgs_per_min": round(w.msgs / minutes) if minutes else 0,
            "global_avg_tanker_positions_per_min": round(w.tankers / minutes) if minutes else 0,
            "global_peak_msgs_per_min": round(w.peak_msgs_per_min),
            "global_peak_rss_mb": round(w.peak_rss_mb),
            "global_min_host_available_mb": round(w.min_host_available_mb or 0),
            "global_peak_loop_lag_ms": round(w.peak_loop_lag_ms),
        }


def read_process_rss_mb() -> float:
    """Resident memory of this process (Linux /proc), 0 if unavailable."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def read_host_available_mb() -> float:
    """MemAvailable of the host (/proc/meminfo is the host's inside a plain Docker container)."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return -1.0  # unknown: the host-memory guard is skipped
