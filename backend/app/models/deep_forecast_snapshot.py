"""Past predictions and outcomes of a removed price forecast. Kept as a record: nothing writes or reads it."""

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, func

from app.database import Base


class DeepForecastSnapshot(Base):
    __tablename__ = "deep_forecast_snapshots"

    symbol = Column(String(16), primary_key=True)
    as_of_date = Column(Date, primary_key=True)
    horizon = Column(String(8), primary_key=True)  # "1d" | "3d" | "5d" | "7d" | "10d"
    days = Column(Integer, nullable=False)
    model_name = Column(String(64), nullable=False, default="HAR-TFT + HAR-TCN Ensemble")
    data_cutoff = Column(String(16), nullable=True)

    spot_price_usd = Column(Float, nullable=False)
    predicted_price_usd = Column(Float, nullable=False)
    predicted_return_pct = Column(Float, nullable=False)
    band70_low_usd = Column(Float, nullable=False)
    band70_high_usd = Column(Float, nullable=False)
    band90_low_usd = Column(Float, nullable=False)
    band90_high_usd = Column(Float, nullable=False)
    direction = Column(String(16), nullable=False)
    conviction = Column(String(16), nullable=False)
    prob_up_pct = Column(Float, nullable=True)
    prob_down_pct = Column(Float, nullable=True)

    # Realized scoring (filled once target_date closes in market_bars_daily)
    target_date = Column(Date, nullable=True)
    actual_price_usd = Column(Float, nullable=True)
    actual_return_pct = Column(Float, nullable=True)
    hit_direction = Column(Boolean, nullable=True)
    in_band70 = Column(Boolean, nullable=True)
    in_band90 = Column(Boolean, nullable=True)
    abs_err_pct = Column(Float, nullable=True)
    scored_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
