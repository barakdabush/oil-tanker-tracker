"""Trained models of removed price forecasts. Kept as a record: nothing writes or reads it."""

from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import Date, DateTime, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MLModelArtifact(Base):
    """Persisted trained ML risk model weights + verified out-of-sample metrics.

    Trained periodically by the background worker (Continuous Training) and loaded
    by the API server for fast (<10ms) live inference.
    """

    __tablename__ = "ml_model_artifacts"
    __table_args__ = (
        UniqueConstraint("symbol", "model_type", "horizon", name="uq_ml_model_artifact_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    model_type: Mapped[str] = mapped_column(String(32), nullable=False)  # "har_volatility" | "spike_radar"
    horizon: Mapped[str] = mapped_column(String(8), nullable=False)  # "3d" | "5d" | "7d"
    trained_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    data_cutoff_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    train_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    model_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
