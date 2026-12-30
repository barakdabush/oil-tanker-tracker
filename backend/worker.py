"""
Background worker to run periodic detection jobs separately from the main FastAPI app.
Run using: python worker.py

Running these CPU-heavy jobs in a separate process prevents them from blocking
the async event loop of the FastAPI server (which causes WebSocket disconnects).
"""
import asyncio
import logging
import sys
import os

# Ensure the backend directory is in the python path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app.services.cargo_detector import CargoDetector
from app.services.draft_history import DraftHistoryKeeper
from app.services.dark_fleet_detector import DarkFleetDetector
from app.services.draft_repair import DraftRepair
from app.services.late_call_drafts import LateCallDrafts
from app.services.ship_records import ShipRecordMarker
from app.services.speed_cleanup import SpeedCleanup
from app.services.sts_detector import STSDetector
from app.services.chokepoint_monitor import ChokepointMonitor
from app.services.passage_history import PassageHistory
from app.services.passage_monitor import PassageMonitor
from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder
from app.services.oil_price_fetcher import OilPriceFetcher
from app.services.macro_market_fetcher import MacroMarketFetcher
from app.services.oil_fundamentals_fetcher import OilFundamentalsFetcher
from app.services.portwatch_fetcher import PortWatchFetcher
from app.services.portwatch_port_fetcher import PortWatchPortFetcher
from app.services.oil_flow_estimator import OilFlowEstimator
from app.services.oil_on_water_estimator import OilOnWaterEstimator
from app.services.market_bars_fetcher import MarketBarsFetcher
from app.services.deep_forecast_tracker import DeepForecastTracker
from app.services.spike_forecaster import SpikeForecaster
from app.services.ofac_fetcher import OfacSanctionsFetcher
from app.services.uk_sanctions_fetcher import UkSanctionsFetcher
from app.services.vessel_registry_fetcher import VesselRegistryFetcher
from app.services.vessel_state_classifier import VesselStateClassifier
from app.services.port_wait_tracker import PortWaitTracker
from app.services.port_inbound import PortInboundRecorder
from app.services.port_presence import PortPresenceRecorder
from app.services.data_coverage import DataCoverageTracker
from app.services.fleet_movement import FleetMovementRecorder
from app.services.strait_risk_fetcher import StraitRiskFetcher
from app.services.news_fetcher import NewsFetcher
from app.services.news_embedder import NewsEmbedder
from app.services.news_llm_enricher import NewsLLMEnricher
from app.services.news_impact_analyzer import NewsImpactAnalyzer
from app.services.sentinel1_sar_detector import Sentinel1SARDetector
from app.services.gfw_identity_fetcher import GfwIdentityFetcher
from app.services.gfw_sar_fetcher import GfwSarFetcher
from app.services.schedule_evaluator import ScheduleEvaluator
from app.services.ml_model_trainer import MLModelTrainer
from app.services.vessel_dedup_audit import VesselDedupAuditWorker
from app.services.gnss_spoofing_detector import GNSSSpoofingDetector
from app.services.alert_rule_evaluator import AlertRuleEvaluator
from app.services.db_log_handler import setup_db_logging
from app.database import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("worker")

async def run_workers():
    logger.info("Starting background anomaly detection workers...")
    log_flush_task = setup_db_logging("scheduler")
    
    cargo_detector = CargoDetector()
    dark_fleet_detector = DarkFleetDetector()
    sts_detector = STSDetector()
    chokepoint_monitor = ChokepointMonitor()
    global_oil_feature_builder = GlobalOilFeatureBuilder()
    oil_price_fetcher = OilPriceFetcher()
    macro_market_fetcher = MacroMarketFetcher()
    oil_fundamentals_fetcher = OilFundamentalsFetcher()
    portwatch_fetcher = PortWatchFetcher()
    portwatch_port_fetcher = PortWatchPortFetcher()
    oil_on_water_estimator = OilOnWaterEstimator()
    oil_flow_estimator = OilFlowEstimator()
    market_bars_fetcher = MarketBarsFetcher()
    deep_forecast_tracker = DeepForecastTracker()
    spike_forecaster = SpikeForecaster()
    ofac_fetcher = OfacSanctionsFetcher()
    vessel_registry_fetcher = VesselRegistryFetcher()
    vessel_state_classifier = VesselStateClassifier()
    port_wait_tracker = PortWaitTracker()
    port_inbound_recorder = PortInboundRecorder()
    data_coverage_tracker = DataCoverageTracker()
    strait_risk_fetcher = StraitRiskFetcher()
    news_fetcher = NewsFetcher()
    news_embedder = NewsEmbedder()
    news_llm_enricher = NewsLLMEnricher()
    news_impact_analyzer = NewsImpactAnalyzer()
    sentinel1_sar_detector = Sentinel1SARDetector()
    gfw_sar_fetcher = GfwSarFetcher()
    schedule_evaluator = ScheduleEvaluator()
    ml_model_trainer = MLModelTrainer(interval_hours=4.0)
    vessel_dedup_audit = VesselDedupAuditWorker()
    gnss_spoofing_detector = GNSSSpoofingDetector()
    alert_rule_evaluator = AlertRuleEvaluator()

    # Create background tasks for the heavy jobs
    detector_task = asyncio.create_task(cargo_detector.run_periodic())
    dark_fleet_task = asyncio.create_task(dark_fleet_detector.run_periodic())
    sts_task = asyncio.create_task(sts_detector.run_periodic())
    chokepoint_task = asyncio.create_task(chokepoint_monitor.run_periodic())
    feature_task = asyncio.create_task(global_oil_feature_builder.run_periodic())
    oil_price_task = asyncio.create_task(oil_price_fetcher.run_periodic())
    macro_market_task = asyncio.create_task(macro_market_fetcher.run_periodic())
    fundamentals_task = asyncio.create_task(oil_fundamentals_fetcher.run_periodic())
    portwatch_task = asyncio.create_task(portwatch_fetcher.run_periodic())
    portwatch_port_task = asyncio.create_task(portwatch_port_fetcher.run_periodic())
    draft_history_task = asyncio.create_task(DraftHistoryKeeper().run_periodic())
    ship_records_task = asyncio.create_task(ShipRecordMarker().run_periodic())
    oil_on_water_task = asyncio.create_task(oil_on_water_estimator.run_periodic())
    oil_flow_task = asyncio.create_task(oil_flow_estimator.run_periodic())
    market_bars_task = asyncio.create_task(market_bars_fetcher.run_periodic())
    deep_forecast_task = asyncio.create_task(deep_forecast_tracker.run_periodic())
    spike_forecast_task = asyncio.create_task(spike_forecaster.run_periodic())
    ofac_task = asyncio.create_task(ofac_fetcher.run_periodic())
    uk_sanctions_task = asyncio.create_task(UkSanctionsFetcher().run_periodic())
    vessel_registry_task = asyncio.create_task(vessel_registry_fetcher.run_periodic())
    state_task = asyncio.create_task(vessel_state_classifier.run_periodic())
    port_wait_task = asyncio.create_task(port_wait_tracker.run_periodic())
    port_inbound_task = asyncio.create_task(port_inbound_recorder.run_periodic())
    port_presence_task = asyncio.create_task(PortPresenceRecorder().run_periodic())
    coverage_task = asyncio.create_task(data_coverage_tracker.run_periodic())
    strait_risk_task = asyncio.create_task(strait_risk_fetcher.run_periodic())
    news_fetch_task = asyncio.create_task(news_fetcher.run_periodic())
    news_embed_task = asyncio.create_task(news_embedder.run_periodic())
    news_llm_task = asyncio.create_task(news_llm_enricher.run_periodic())
    news_impact_task = asyncio.create_task(news_impact_analyzer.run_periodic())
    sentinel1_task = asyncio.create_task(sentinel1_sar_detector.run_periodic())
    gfw_sar_task = asyncio.create_task(gfw_sar_fetcher.run_periodic())
    gfw_identity_task = asyncio.create_task(GfwIdentityFetcher().run_periodic())
    schedule_task = asyncio.create_task(schedule_evaluator.run_periodic())
    ml_trainer_task = asyncio.create_task(ml_model_trainer.run_periodic())
    dedup_audit_task = asyncio.create_task(vessel_dedup_audit.run_periodic())
    gnss_spoofing_task = asyncio.create_task(gnss_spoofing_detector.run_periodic())
    alert_rules_task = asyncio.create_task(alert_rule_evaluator.run_periodic())
    speed_cleanup_task = asyncio.create_task(SpeedCleanup().run_once())
    draft_repair_task = asyncio.create_task(DraftRepair().run_once())
    late_call_drafts_task = asyncio.create_task(LateCallDrafts().run_periodic())
    passage_task = asyncio.create_task(PassageMonitor().run_periodic())
    passage_history_task = asyncio.create_task(PassageHistory().run_once())
    fleet_movement_task = asyncio.create_task(FleetMovementRecorder().run_periodic())

    logger.info("🟢 All detection services started. Awaiting events...")

    try:
        # Wait for all tasks to complete (they loop forever)
        await asyncio.gather(
            detector_task, dark_fleet_task, sts_task, chokepoint_task,
            feature_task, oil_price_task, macro_market_task, fundamentals_task, portwatch_task, portwatch_port_task, market_bars_task, deep_forecast_task, spike_forecast_task, ofac_task, uk_sanctions_task, log_flush_task,
            state_task, port_wait_task, strait_risk_task, news_fetch_task, news_embed_task, news_llm_task, news_impact_task,
            sentinel1_task, gfw_sar_task, gfw_identity_task, schedule_task, ml_trainer_task, dedup_audit_task, gnss_spoofing_task,
            coverage_task, oil_on_water_task, oil_flow_task, port_inbound_task, port_presence_task, alert_rules_task, vessel_registry_task, ship_records_task,
            speed_cleanup_task, draft_repair_task, late_call_drafts_task, draft_history_task, passage_task, passage_history_task, fleet_movement_task,
        )
    except asyncio.CancelledError:
        logger.info("Worker tasks cancelled.")
    finally:
        await engine.dispose()
        logger.info("Database engine disposed.")

if __name__ == "__main__":
    try:
        asyncio.run(run_workers())
    except KeyboardInterrupt:
        logger.info("Worker stopped by user.")
