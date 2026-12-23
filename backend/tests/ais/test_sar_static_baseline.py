"""Stored Sentinel-1 static-clutter baseline: built once per orbit/tile, reused, never billed per pass."""

import io
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import numpy as np
import pytest
import tifffile

from app.services import sentinel1_sar_detector as s1
from app.services.sar_static_baseline import (
    BASELINE_LOOKBACK_DAYS,
    SarBaselineStore,
    baseline_cache_key,
)

MORNING_PASS = datetime(2026, 12, 3, 2, 6, 39, tzinfo=timezone.utc)  # DESCENDING over Hormuz
AFTERNOON_PASS = datetime(2026, 12, 4, 14, 24, 20, tzinfo=timezone.utc)  # ASCENDING over Hormuz


def _tiff_bytes(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    tifffile.imwrite(buf, arr)
    return buf.getvalue()


SCENE_TIFF = _tiff_bytes(np.ones((4, 4, 3), dtype=np.float32))
BASELINE_TIFF = _tiff_bytes(np.full((4, 4, 2), 0.05, dtype=np.float32))
EMPTY_BASELINE_TIFF = _tiff_bytes(np.zeros((4, 4, 2), dtype=np.float32))


def _is_baseline_request(payload: dict) -> bool:
    return 'mosaicking: "ORBIT"' in payload["evalscript"]


class _RecordingCdse:
    """Fake Process API: 3-band pass tiles, 2-band baseline mosaics (or a canned baseline response)."""

    def __init__(self, baseline_response: tuple[int, bytes] = (200, BASELINE_TIFF)) -> None:
        self.payloads: list[dict] = []
        self.baseline_response = baseline_response

    @property
    def baseline_requests(self) -> list[dict]:
        return [p for p in self.payloads if _is_baseline_request(p)]

    async def post(self, url, headers=None, json=None):
        self.payloads.append(json)
        request = httpx.Request("POST", url)
        if _is_baseline_request(json):
            status, body = self.baseline_response
            return httpx.Response(status, content=body, request=request)
        return httpx.Response(200, content=SCENE_TIFF, request=request)


@pytest.fixture
def detector(tmp_path):
    det = s1.Sentinel1SARDetector()
    det.baseline_store = SarBaselineStore(tmp_path, max_age_days=30)
    return det


@pytest.mark.asyncio
async def test_baseline_is_built_once_then_reused_for_later_passes(detector, tmp_path):
    cdse = _RecordingCdse()
    first = await detector._fetch_sar_tile(cdse, "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)

    assert first is not None and first.shape == (4, 4, 5)
    assert np.allclose(first[:, :, 3:], 0.05)
    assert len(cdse.baseline_requests) == 1
    baseline_filter = cdse.baseline_requests[0]["input"]["data"][0]["dataFilter"]
    assert baseline_filter["orbitDirection"] == "DESCENDING"
    # Window ends at midnight before the pass, so the pass never masks its own ships.
    window_to = datetime.fromisoformat(baseline_filter["timeRange"]["to"].replace("Z", "+00:00"))
    window_from = datetime.fromisoformat(baseline_filter["timeRange"]["from"].replace("Z", "+00:00"))
    assert window_to == datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert window_to - window_from == timedelta(days=BASELINE_LOOKBACK_DAYS)
    assert len(list(tmp_path.glob("descending_*.npz"))) == 1

    # A later pass on the same orbit only pays for its own (single-acquisition) tile.
    cdse_later = _RecordingCdse()
    later = await detector._fetch_sar_tile(
        cdse_later, "tok", s1.HORMUZ_BBOX, MORNING_PASS + timedelta(days=6), width=4, height=4
    )
    assert later is not None and later.shape == (4, 4, 5)
    assert np.allclose(later[:, :, 3:], 0.05)
    assert len(cdse_later.payloads) == 1 and not cdse_later.baseline_requests


@pytest.mark.asyncio
async def test_baseline_rebuilt_when_stale_or_newer_than_the_pass(detector):
    await detector._fetch_sar_tile(_RecordingCdse(), "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)

    stale = _RecordingCdse()
    await detector._fetch_sar_tile(
        stale, "tok", s1.HORMUZ_BBOX, MORNING_PASS + timedelta(days=31), width=4, height=4
    )
    assert len(stale.baseline_requests) == 1

    # Reprocessing an older pass must not use a baseline that already contains that pass.
    older = _RecordingCdse()
    await detector._fetch_sar_tile(
        older, "tok", s1.HORMUZ_BBOX, MORNING_PASS - timedelta(days=2), width=4, height=4
    )
    assert len(older.baseline_requests) == 1


@pytest.mark.asyncio
async def test_each_orbit_direction_has_its_own_baseline(detector):
    await detector._fetch_sar_tile(_RecordingCdse(), "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)
    afternoon = _RecordingCdse()
    await detector._fetch_sar_tile(afternoon, "tok", s1.HORMUZ_BBOX, AFTERNOON_PASS, width=4, height=4)
    assert len(afternoon.baseline_requests) == 1
    assert afternoon.baseline_requests[0]["input"]["data"][0]["dataFilter"]["orbitDirection"] == "ASCENDING"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "baseline_response",
    [(200, EMPTY_BASELINE_TIFF), (400, b"Bad Request")],
    ids=["no-prior-passes", "http-error"],
)
async def test_unusable_baseline_falls_back_to_pass_only_and_is_not_stored(detector, tmp_path, baseline_response):
    cdse = _RecordingCdse(baseline_response=baseline_response)
    tile = await detector._fetch_sar_tile(cdse, "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)
    assert tile is not None and tile.shape == (4, 4, 3)
    assert not list(tmp_path.glob("*.npz"))


@pytest.mark.asyncio
async def test_rate_limited_pass_skips_the_baseline_request(detector):
    detector._post_process_tiff = AsyncMock(return_value=(True, None))
    tile = await detector._fetch_sar_tile(object(), "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)
    assert tile is None
    assert detector._post_process_tiff.await_count == 1


def test_store_keeps_only_newest_baselines_per_key(tmp_path):
    store = SarBaselineStore(tmp_path, max_age_days=30)
    key = baseline_cache_key("DESCENDING", s1.HORMUZ_BBOX, 4, 4)
    plane = np.full((4, 4), 0.1, dtype=np.float32)
    for day in (1, 10, 20):
        store.save(key, datetime(2026, 11, day, tzinfo=timezone.utc), plane, plane)

    kept = sorted(p.name for p in tmp_path.glob(f"{key}__*.npz"))
    assert kept == [f"{key}__20261110.npz", f"{key}__20261120.npz"]
    vv, _vh = store.find(key, datetime(2026, 11, 25, tzinfo=timezone.utc))
    assert np.allclose(vv, 0.1)


def test_store_survives_unwritable_cache_dir(tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    store = SarBaselineStore(blocker / "baselines", max_age_days=30)
    plane = np.zeros((2, 2), dtype=np.float32)
    assert store.save("k", datetime(2026, 11, 1, tzinfo=timezone.utc), plane, plane) is None
    assert store.find("k", datetime(2026, 11, 2, tzinfo=timezone.utc)) is None


@pytest.mark.asyncio
async def test_baseline_with_wrong_raster_size_is_not_stored(detector, tmp_path):
    cdse = _RecordingCdse(baseline_response=(200, _tiff_bytes(np.full((3, 5, 2), 0.05, dtype=np.float32))))
    tile = await detector._fetch_sar_tile(cdse, "tok", s1.HORMUZ_BBOX, MORNING_PASS, width=4, height=4)
    assert tile is not None and tile.shape == (4, 4, 3)
    assert not list(tmp_path.glob("*.npz"))


# ── Quota blocks must not lose passes ──────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    """Just enough of AsyncSession for run_once: pending passes, processed times, get, commit."""

    def __init__(self, scenes):
        self.scenes = {s.scene_id: s for s in scenes}
        self._results = [list(scenes), []]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, _query):
        return _Rows(self._results.pop(0) if self._results else [])

    async def get(self, _model, scene_id):
        return self.scenes.get(scene_id)

    async def commit(self):
        pass


def _pending_pass(scene_id: str, acquired_at: datetime):
    return s1.SatelliteScene(scene_id=scene_id, acquired_at=acquired_at, status="cataloged")


@pytest.fixture
def quota_reset():
    s1._set_process_backoff(0.0, "upstream_unavailable")
    yield
    s1._set_process_backoff(0.0, "upstream_unavailable")


@pytest.mark.asyncio
async def test_quota_403_leaves_pass_cataloged_and_stops_the_cycle(detector, monkeypatch, quota_reset):
    passes = [
        _pending_pass("S1_NEWEST", MORNING_PASS + timedelta(days=6)),
        _pending_pass("S1_OLDER", MORNING_PASS),
    ]
    session = _FakeSession(passes)
    monkeypatch.setattr(s1, "async_session", lambda: session)
    monkeypatch.setattr(s1.settings, "CDSE_CLIENT_ID", "id")
    monkeypatch.setattr(s1.settings, "CDSE_CLIENT_SECRET", "secret")
    detector._catalog_hormuz_scenes = AsyncMock(return_value=[])
    detector._get_cdse_token = AsyncMock(return_value="tok")

    async def quota_refused(scene, token):
        s1._set_process_backoff(3600.0, "quota_exceeded")  # what a Process API 403 does
        raise httpx.HTTPStatusError(
            "403", request=httpx.Request("POST", s1.CDSE_PROCESS_URL), response=httpx.Response(403)
        )

    detector._process_scene = AsyncMock(side_effect=quota_refused)
    result = await detector.run_once()

    assert result["processed"] == 0
    assert detector._process_scene.await_count == 1  # stopped: no more billed attempts this cycle
    assert [p.status for p in passes] == ["cataloged", "cataloged"]  # both retried next cycle


@pytest.mark.asyncio
async def test_pass_with_no_usable_tile_is_retryable_not_final(detector, monkeypatch, quota_reset):
    monkeypatch.setattr(s1.asyncio, "sleep", AsyncMock())  # skip the 2.5 s spacing between tiles
    detector._fetch_sar_tile = AsyncMock(return_value=None)  # every tile rate-limited
    with pytest.raises(s1.SarImageryUnavailable):
        await detector._process_scene(_pending_pass("S1_RATE_LIMITED", MORNING_PASS), "tok")
