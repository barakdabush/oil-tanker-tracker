"""FastAPI application entrypoint with lifespan management."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import engine
from app.api import vessels, ports, alerts, alert_rules, analytics, chokepoints, global_oil_features, system, news, agent_intel, satellite, debug, forecast, schedules, data_quality
from app.services.db_log_handler import setup_db_logging
from app.services.sanctions import keep_checked_ships_fresh

# Ensure all models are registered with Base.metadata
import app.models  # noqa: F401

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: start background services."""
    logger.info("🚢 Oil Tanker Monitor starting up...")
    log_flush_task = setup_db_logging("backend")

    # Start background services
    sanctions_task = asyncio.create_task(keep_checked_ships_fresh())
    # WebSocket and AIS ingestion moved to websocket_app.py
    logger.info("🟢 API server background services started")

    yield

    sanctions_task.cancel()
    log_flush_task.cancel()
    await engine.dispose()
    logger.info("👋 Shutdown complete")


app = FastAPI(
    title="Oil Tanker Monitor API",
    description="Worldwide oil tanker tracking, cargo detection, and supply chain analytics",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(vessels.router, prefix="/api/vessels", tags=["Vessels"])
app.include_router(ports.router, prefix="/api/ports", tags=["Ports"])
app.include_router(alerts.router, prefix="/api/alerts", tags=["Alerts"])
app.include_router(alert_rules.router, prefix="/api/alerts", tags=["Alert Rules"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(chokepoints.router, prefix="/api/chokepoints", tags=["Chokepoints"])
app.include_router(global_oil_features.router, prefix="/api/global-oil-features", tags=["Global Oil Features"])
app.include_router(system.router, prefix="/api/system", tags=["System"])
app.include_router(news.router, prefix="/api/news", tags=["News Intelligence"])
app.include_router(agent_intel.router, prefix="/api/agent-intel", tags=["Agent Intelligence"])
app.include_router(satellite.router, prefix="/api/satellite", tags=["Satellite SAR"])
app.include_router(forecast.router, prefix="/api/forecast", tags=["Oil Price Forecast"])
app.include_router(schedules.router, prefix="/api/schedules", tags=["Schedules"])
app.include_router(data_quality.router, prefix="/api/data-quality", tags=["Data Quality"])
app.include_router(debug.router, prefix="/api/debug", tags=["Debug"])


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "service": "oil-tanker-monitor"}
