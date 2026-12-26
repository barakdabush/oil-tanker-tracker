"""Application configuration via environment variables."""

from datetime import date

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """App settings loaded from environment variables."""

    DATABASE_URL: str = "postgresql+asyncpg://admin:secret@localhost:5432/oil_monitor"
    DATABASE_URL_SYNC: str = "postgresql://admin:secret@localhost:5432/oil_monitor"
    AIS_API_KEY: str = "your_aisstream_api_key_here"
    EIA_API_KEY: str = "your_eia_api_key_here"

    # Forecast validation gate: a model is only shown if its stored backtest clears these limits.
    FORECAST_GATE_ENABLED: bool = True
    FORECAST_GATE_REPORT_PATH: str = "data/forecast_gate_report.json"  # output of scripts.pillar_backtest --out
    FORECAST_GATE_HORIZON: str = "5d"
    FORECAST_GATE_MIN_SAMPLES: int = 30
    FORECAST_GATE_MIN_SKILL_PCT: float = 0.0       # MAE improvement vs random walk must exceed this
    FORECAST_GATE_MAX_DM_P: float = 0.05           # Diebold-Mariano p-value must be below this
    FORECAST_GATE_MIN_COVERAGE_PCT: float = 55.0   # 1-sigma band coverage sanity range (nominal ~68%)
    FORECAST_GATE_MAX_COVERAGE_PCT: float = 82.0
    FORECAST_GATE_MAX_REPORT_AGE_DAYS: int = 45    # older reports count as unvalidated
    FORECAST_GATE_HIDE_UNVALIDATED: bool = True    # models with no/stale/thin backtest stay hidden until filled

    # AIS ingestion settings
    AIS_WS_URL: str = "wss://stream.aisstream.io/v0/stream"
    # aisstream coverage: "zones" | "global" | "global_trial" (see app/services/ais_coverage.py)
    AIS_COVERAGE_MODE: str = "zones"
    AIS_GLOBAL_TRIAL_MINUTES: float = 60.0
    AIS_GLOBAL_MAX_RSS_MB: float = 1000.0          # ingest process memory limit while global
    AIS_GLOBAL_MIN_HOST_AVAILABLE_MB: float = 250.0  # keep this much host RAM free while global
    AIS_GLOBAL_MAX_LOOP_LAG_MS: float = 2000.0     # event-loop lag = falling behind the feed
    OPENWATERS_ENABLED: bool = True
    OPENWATERS_WS_URL: str = "wss://ais.openwaters.io/v1/stream"
    OPENWATERS_API_KEY: str = ""
    OPENWATERS_VESSELS_URL: str = "https://ais.openwaters.io/v1/vessels"
    OPENWATERS_LIST_INTERVAL_SECONDS: int = 120
    HORMUZ_NOW_ENABLED: bool = True
    HORMUZ_NOW_SNAPSHOT_URL: str = "https://hormuz.now/api/snapshot?format=compact"
    HORMUZ_NOW_POLL_SECONDS: int = 60
    # Finnish coastal AIS network (Gulf of Finland / northern Baltic), open data, no key
    DIGITRAFFIC_ENABLED: bool = True
    DIGITRAFFIC_BASE_URL: str = "https://meri.digitraffic.fi"
    DIGITRAFFIC_POLL_SECONDS: int = 60
    # Norwegian Coastal Administration open AIS via BarentsWatch (free account + API client, scope "ais");
    # runs only when both are set
    BARENTSWATCH_CLIENT_ID: str = ""
    BARENTSWATCH_CLIENT_SECRET: str = ""
    BARENTSWATCH_LIVE_URL: str = "https://live.ais.barentswatch.no"
    BARENTSWATCH_POLL_SECONDS: int = 60
    AIS_TANKER_TYPES: list[int] = list(range(80, 90))  # AIS ship types 80-89
    MIN_TANKER_LENGTH_M: float = 60.0  # Exclude harbor launches/slop boats/small barges (<60m)
    MIN_TANKER_DWT: float = 3000.0     # Keep commercial tankers with ocean DWT even if AIS length is bad
    # Inland tank barges (e.g. Rhine: ~110 m x 11.45 m) are not seaborne oil flow. Excluded at read
    # time only (ingestion still stores them) when beam, length and DWT all fit inland dimensions.
    INLAND_BARGE_MAX_BEAM_M: float = 11.5
    # AIS sends the width in whole metres, so an 11.45 m barge arrives as 12 m. Some small sea-going
    # tankers are that wide too, but those have an IMO number.
    INLAND_BARGE_MAX_BEAM_WITHOUT_IMO_M: float = 12.0
    INLAND_BARGE_MAX_LENGTH_M: float = 135.0
    INLAND_BARGE_MAX_DWT: float = 8000.0

    # Open-source Satellite SAR vessel detection settings (Strait of Hormuz & chokepoints)
    SENTINEL1_ENABLED: bool = True
    CDSE_CLIENT_ID: str = ""  # Free Copernicus Data Space Ecosystem OAuth client ID
    CDSE_CLIENT_SECRET: str = ""  # Free Copernicus Data Space Ecosystem OAuth client secret
    # Rendered SAR/STS PNGs are cached on disk so restarts never re-spend Copernicus processing
    # units. Empty string disables. Mount a volume here to survive container recreation.
    SAR_DISK_CACHE_DIR: str = "/tmp/sar_png_cache"
    SAR_DISK_CACHE_MAX_MB: int = 512
    SENTINEL1_LOOKBACK_DAYS: int = 14
    SENTINEL1_RUN_INTERVAL_HOURS: int = 6
    # Stored 90-day static-clutter baseline: rebuilt (one costly Copernicus request per tile) only when older
    SENTINEL1_BASELINE_MAX_AGE_DAYS: int = 30
    SAR_CACHE_DIR: str = "/app/sar_cache"  # Docker volume ``sar_cache``; ~200 MB max for baselines
    GFW_SAR_ENABLED: bool = True
    GFW_API_TOKEN: str = ""  # Free Global Fishing Watch v3 API token
    GFW_SAR_LOOKBACK_DAYS: int = 14
    GFW_SAR_RUN_INTERVAL_HOURS: int = 12

    # Detection engine settings
    PORT_PROXIMITY_KM: float = 5.0
    STATIONARY_SPEED_KNOTS: float = 1.0
    DEPARTURE_SPEED_KNOTS: float = 3.0
    DRAFT_CHANGE_THRESHOLD_M: float = 0.5
    DARK_FLEET_SUSPICIOUS_MIN: int = 240
    DARK_FLEET_DARK_HOURS: int = 6
    DARK_FLEET_EXTENDED_HOURS: int = 24
    # Empirical AIS coverage grid (app/utils/ais_coverage_grid.py): a 1-degree cell is covered
    # when tanker positions arrived in >= this share of the hours in the window.
    AIS_COVERAGE_WINDOW_HOURS: int = 168
    AIS_COVERAGE_MIN_ACTIVE_SHARE: float = 0.5
    AIS_COVERAGE_REFRESH_MINUTES: int = 60
    STS_PROXIMITY_M: float = 50.0  # Hull-to-hull: AIS GPS error is ~10 m, so >50 m apart is not a transfer
    STS_MAX_POSITION_AGE_S: int = 300  # Both AIS fixes must be fresh and near-simultaneous
    # First day STS counts are comparable with today's: on 2026-12-06 the detector moved from
    # 250 m to 50 m proximity, and stored events keep no separation to re-test old ones against.
    # Forecast features ignore STS counts before this date.
    STS_SERIES_CONSISTENT_SINCE: date = date(2026, 12, 6)
    STS_MIN_DURATION_MIN: int = 30
    # Hull-size-aware "alongside" rule, used when both tankers report a heading.
    STS_MAX_HEADING_DIFF_DEG: float = 15.0
    STS_ALONGSIDE_GAP_M: float = 30.0  # Added to half the two beams (sideways)
    STS_ALONGSIDE_OFFSET_M: float = 20.0  # Added to half the longer hull (fore and aft)
    STS_HEADING_MAX_AGE_MIN: int = 35  # Positions are stored about every 30 minutes
    # Port areas: only large pairs that swing at anchor (jetty neighbours cannot swing).
    STS_ANCHORAGE_MIN_DWT: float = 60000.0
    STS_MIN_SWING_DEG: float = 20.0
    STS_MIN_SWING_SAMPLES: int = 4
    STS_JETTY_MAX_SWING_DEG: float = 5.0  # This little swing means tied to a jetty
    # Large or hull-alongside pairs survive this long without matching (swing, missed reports).
    STS_ENCOUNTER_GRACE_MIN: int = 60
    # Oil-transfer estimate
    # Repeat meetings of one pair are one event. In 28 days of live data the longest break within one
    # meeting was 33 h; after 41 h and 64 h the ships had been 31 km and 55 km apart.
    STS_REJOIN_MAX_GAP_HOURS: float = 36.0
    STS_REJOIN_MAX_APART_KM: float = 2.0  # Within one meeting they stayed within 1.4 km
    STS_REJOIN_MAX_SILENCE_HOURS: float = 24.0  # Unseen for longer, a ship could have left and come back
    STS_MIN_DRAFT_CHANGE_M: float = 1.0
    STS_SUPPLY_CRAFT_MAX_DWT: float = 12000.0  # Partners this small are usually bunker barges
    STS_ROLE_WINDOW_DAYS: int = 90  # Meetings this close in time show what a ship does for a living
    STS_SUPPLIER_MIN_PARTNERS: int = 3  # Different larger ships met; most tankers meet only one
    STS_SUPPLIER_SURE_PARTNERS: int = 6
    STS_STORAGE_MIN_DWT: float = 100000.0
    STS_STORAGE_SPOT_KM: float = 5.0  # Parked storage is visited at one spot, so fewer visitors are enough
    STS_STORAGE_SPOT_MIN_PARTNERS: int = 3
    STS_STORAGE_SPOT_MIN_DAYS: float = 5.0
    STS_VISIT_MIN_SIZE_RATIO: float = 10.0  # The smaller ship can carry a tenth of the larger at most
    STS_STORAGE_MIN_PARTNERS: int = 5  # Fewer small partners may just be barges refuelling it
    STS_DRAFT_LOOKBACK_HOURS: int = 72
    STS_DRAFT_FOLLOWUP_HOURS: int = 48
    STS_DRAFT_CONFIDENCE: float = 0.3
    STS_SANCTION_CONFIDENCE: float = 0.2
    STS_PORT_DISTANCE_KM: float = 20.0
    STS_UNLOCODE_PORT_DISTANCE_KM: float = 10.0  # Exclude harbor/pier encounters near any global UN/LOCODE port
    STS_SPOOFING_SINK_RADIUS_M: float = 100.0  # Co-location radius for concurrent GNSS spoofing-sink detection
    STS_SPOOFING_SINK_TIGHT_RADIUS_M: float = 75.0  # Tight radius for staggered/rolling spoofing sinks
    STS_SPOOFING_SINK_MIN_VESSELS: int = 3  # >=3 distinct tankers stacked concurrently in open water = spoofing sink
    STS_SPOOFING_SINK_WINDOW_MIN_VESSELS: int = 4  # >=4 distinct tankers within tight radius over window = spoofing sink
    STS_SPOOFING_SINK_WINDOW_HOURS: float = 6.0  # Time window for rolling spoofing-sink accumulation
    STS_SPOOFING_SINK_OVERLAP_PAD_S: int = 600  # Time-overlap pad (10 min = 1 scan cycle) for concurrent STS event clusters
    STS_TRACK_VERIFY_RADIUS_M: float = 2500.0  # Max distance from STS coordinate for clean despiked track confirmation (allows drifting STS + 30-min throttle)
    STS_TRACK_VERIFY_CONTEXT_HOURS: float = 6.0  # Track context window (+/- hours) for STS GNSS teleport verification
    CHOKEPOINT_MAX_CROSSING_GAP_HOURS: int = 720
    CHOKEPOINT_MAX_CROSSING_DISTANCE_KM: float = 2500.0
    CHOKEPOINT_MAX_IMPLIED_SPEED_KNOTS: float = 35.0
    CHOKEPOINT_TRANSIT_COOLDOWN_HOURS: int = 12

    # Tanker block coefficient for volume estimation
    BLOCK_COEFFICIENT: float = 0.85
    SEAWATER_DENSITY: float = 1.025  # tonnes/m³

    # Auto-incident pipeline (errors/anomalies -> GitHub issues)
    AUTO_INCIDENTS_ENABLED: bool = True
    GITHUB_INCIDENT_TOKEN: str = ""  # fine-grained PAT, this repo only, Issues: read & write
    GITHUB_REPO: str = "barakdabush/oil-tanker-tracker"
    INCIDENT_MIN_OCCURRENCES: int = 3  # log errors needed before opening an issue
    # Unused since warnings stopped opening incidents; kept so an existing .env entry still loads.
    INCIDENT_MIN_WARNING_OCCURRENCES: int = 5
    INCIDENT_MIN_ANOMALY_RUNS: int = 2  # consecutive detector runs an anomaly must persist
    INCIDENT_MAX_ISSUES_PER_DAY: int = 5
    INCIDENT_COMMENT_INTERVAL_HOURS: int = 6
    # Data checks (docs/data-checks.md). Observe only: results are stored and logged, no issue is opened
    DATA_CHECKS_ENABLED: bool = True
    DATA_CHECKS_OBSERVE_ONLY: bool = True
    DATA_CHECKS_MIN_AVAILABLE_MB: int = 350  # a check's connection can take up to 180 MB
    DASHBOARD_URL: str = ""  # e.g. http://<server-ip>:3000, linked from issues

    # News & Event Intelligence pipeline (free sources by default; LLM is strictly optional)
    NEWS_FETCH_ENABLED: bool = True
    NEWS_FETCH_INTERVAL_MINUTES: int = 15
    NEWS_LLM_ENABLED: bool = False
    NEWS_LLM_PROVIDER: str = "openai"  # "openai" | "gemini"
    NEWS_LLM_API_KEY: str = ""
    NEWS_LLM_MODEL: str = ""  # defaults to gpt-4o-mini (openai) or gemini-2.0-flash (gemini)
    NEWS_LLM_BASE_URL: str = ""  # optional custom OpenAI-compatible endpoint
    NEWS_LLM_MIN_RANK: float = 45.0
    NEWS_LLM_MAX_EVENTS_PER_DAY: int = 30
    NEWS_EMBEDDING_ENABLED: bool = False  # auto-activates if NEWS_LLM_ENABLED=true and key is set, or set true explicitly
    NEWS_EMBEDDING_PROVIDER: str = ""     # defaults to NEWS_LLM_PROVIDER ("openai" | "gemini")
    NEWS_EMBEDDING_API_KEY: str = ""      # defaults to NEWS_LLM_API_KEY
    NEWS_EMBEDDING_MODEL: str = ""        # defaults to text-embedding-3-small (openai) or gemini-embedding-001 (gemini)
    NEWS_EMBEDDING_BASE_URL: str = ""     # defaults to NEWS_LLM_BASE_URL or https://api.openai.com/v1
    NEWS_EMBEDDING_DIM: int = 512         # compact L2-normalized vector size for fast Postgres JSONB storage
    AGENT_BRIEFING_TOKEN: str = ""  # optional bearer token for POST /api/agent-intel/briefings
    ADMIN_DEBUG_TOKEN: str = ""     # required bearer token to enable /api/debug/* diagnostic endpoints

    class Config:
        env_file = ".env"
        # Tolerate retired keys (e.g. the removed STATEMENTS_* settings) left in a server's .env
        extra = "ignore"


settings = Settings()
