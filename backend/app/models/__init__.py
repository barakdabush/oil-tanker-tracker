"""SQLAlchemy models for TimescaleDB with PostGIS support.

All models are re-exported here so existing imports like
``from app.models import Vessel`` continue to work.
"""

from app.models.vessel import Vessel, VesselDraftDay, VesselPosition, VesselStateHistory  # noqa: F401
from app.models.vessel_identity import VesselIdentity  # noqa: F401
from app.models.port import Port, PortDailyStat, PortInboundDaily, PortPresenceDaily, PortWatchPortDaily  # noqa: F401
from app.models.data_coverage import DataCoverageDaily  # noqa: F401
from app.models.cargo import CargoEvent, PortBerthing, PortCall, VoyageLeg  # noqa: F401
from app.models.alert import AISCoverageCell, AISGap, STSEvent, STSOpenMeeting, GNSSSpoofingEvent  # noqa: F401
from app.models.alert_rule import AlertRule, TriggeredAlert  # noqa: F401
from app.models.chokepoint import (  # noqa: F401
    Chokepoint,
    ChokepointHearingDaily,
    ChokepointPassage,
    ChokepointTransit,
    PortWatchChokepointDaily,
)
from app.models.global_oil_features import FleetMovementDaily, OilMarketSnapshot, OilPrice, StraitRiskDaily, OilMacroDaily, OilFundamentalsWeekly  # noqa: F401
from app.models.sanctions import OfacSanctionedVessel, SanctionsListCopy, UkSanctionedVessel  # noqa: F401
from app.models.system_log import SystemLog  # noqa: F401
from app.models.incident import Incident  # noqa: F401
from app.models.news import (  # noqa: F401
    OilPriceIntraday,
    NewsEvent,
    NewsArticle,
    NewsEventPriceImpact,
    NewsImpactPrior,
    AIMarketBriefing,
)
from app.models.satellite import SatelliteScene, SatelliteDetection, SatelliteImageDay  # noqa: F401
from app.models.schedule import UnlocodePort, VesselSchedule, VesselScheduleHistory  # noqa: F401
from app.models.ml_artifact import MLModelArtifact  # noqa: F401
from app.models.market_bars import MarketBarDaily  # noqa: F401
from app.models.deep_forecast_snapshot import DeepForecastSnapshot  # noqa: F401
from app.models.spike_forecast import SpikeForecast  # noqa: F401
from app.models.statements import Actor, ActorCandidate, ActorCandidateMention, Statement, StatementArticle, StatementChannel, StatementGdeltFile  # noqa: F401

__all__ = [
    "Vessel",
    "VesselDraftDay",
    "VesselPosition",
    "VesselStateHistory",
    "VesselIdentity",
    "Port",
    "PortDailyStat",
    "PortInboundDaily",
    "PortPresenceDaily",
    "DataCoverageDaily",
    "CargoEvent",
    "PortCall",
    "PortBerthing",
    "VoyageLeg",
    "AISGap",
    "STSEvent",
    "STSOpenMeeting",
    "GNSSSpoofingEvent",
    "AlertRule",
    "TriggeredAlert",
    "Chokepoint",
    "ChokepointHearingDaily",
    "ChokepointPassage",
    "ChokepointTransit",
    "PortWatchChokepointDaily",
    "PortWatchPortDaily",
    "OilMarketSnapshot",
    "OilPrice",
    "StraitRiskDaily",
    "OilMacroDaily",
    "OilFundamentalsWeekly",
    "OfacSanctionedVessel",
    "SanctionsListCopy",
    "UkSanctionedVessel",
    "SystemLog",
    "Incident",
    "OilPriceIntraday",
    "NewsEvent",
    "NewsArticle",
    "NewsEventPriceImpact",
    "NewsImpactPrior",
    "AIMarketBriefing",
    "SatelliteScene",
    "SatelliteDetection",
    "UnlocodePort",
    "VesselSchedule",
    "VesselScheduleHistory",
    "MLModelArtifact",
    "Actor",
    "Statement",
    "StatementArticle",
    "StatementChannel",
    "StatementGdeltFile",
    "ActorCandidate",
    "ActorCandidateMention",
]

from app.models.oil_on_water import OilFlowEstimate, OilOnWaterSnapshot  # noqa: F401
from app.models.data_check import DataCheckRun  # noqa: F401
from app.models.data_repair import DataRepair, DataRepairUndo  # noqa: F401
