"""Market analytics API endpoints — ML-ready snapshots and oil prices."""

from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, desc, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db
from app.models.global_oil_features import FleetMovementDaily, OilMarketSnapshot, OilPrice, StraitRiskDaily
from app.schemas.global_oil_features import FleetMovementDay, MarketSnapshotResponse
from app.services.fleet_movement import coverage_steps
from app.services.global_oil_feature_builder import GlobalOilFeatureBuilder
from app.services.method_changes import barges_hidden_from
from app.services.portwatch_fetcher import PRICE_MODEL_PORTIDS

router = APIRouter()


@router.get("/fleet-movement", response_model=list[FleetMovementDay])
async def get_fleet_movement(
    days: int = Query(90, ge=1, le=730, description="Number of days of history to return"),
    db: AsyncSession = Depends(get_db),
):
    """How many tankers sail and how fast, per finished day, newest first. No screen or forecast uses it yet."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    query = select(FleetMovementDaily).where(FleetMovementDaily.day >= since).order_by(FleetMovementDaily.day.desc())
    rows = (await db.execute(query)).scalars().all()
    steps = coverage_steps({row.day: row.ships_heard for row in rows})
    names = FleetMovementDay.model_fields.keys() - {"is_coverage_step"}
    return [
        FleetMovementDay(is_coverage_step=row.day in steps, **{name: getattr(row, name) for name in names}) for row in rows
    ]


@router.get("/snapshots", response_model=list[MarketSnapshotResponse])
async def get_global_oil_snapshots(
    days: int = Query(90, ge=1, le=730, description="Number of days of history to return"),
    db: AsyncSession = Depends(get_db),
):
    """Get joined market snapshots + oil prices for ML analysis.

    Returns daily rows with fleet/market features, PortWatch strait tankers,
    Straits.live/GDELT risk signals, and Brent/WTI prices.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date()

    # Fetch snapshots, oil prices, PortWatch satellite-AIS counts, and external risk signals
    # separately and full-outer-merge by date so multi-month history is available.
    snap_rows = (
        await db.execute(
            select(OilMarketSnapshot).where(OilMarketSnapshot.snapshot_date >= cutoff)
        )
    ).scalars().all()
    price_rows = (
        await db.execute(
            select(OilPrice).where(OilPrice.price_date >= cutoff)
        )
    ).scalars().all()
    pw_rows = (
        await db.execute(
            text("""
                SELECT
                    date,
                    SUM(n_tanker) FILTER (WHERE portname ILIKE '%Cape of Good Hope%') AS pw_cape_tankers,
                    SUM(n_tanker) FILTER (
                        WHERE portname NOT ILIKE '%Hormuz%'
                          AND portname NOT ILIKE '%Mandeb%'
                    ) AS pw_other_tankers,
                    SUM(n_tanker) FILTER (WHERE portname ILIKE '%Hormuz%') AS pw_hormuz_tankers,
                    SUM(capacity_tanker) FILTER (WHERE portname ILIKE '%Hormuz%') AS pw_hormuz_cap_tanker,
                    SUM(n_tanker) FILTER (WHERE portname ILIKE '%Mandeb%') AS pw_bab_tankers,
                    SUM(n_tanker) FILTER (WHERE portname ILIKE '%Suez%') AS pw_suez_tankers
                FROM portwatch_chokepoint_daily
                WHERE date >= :cutoff AND portid = ANY(:portids)
                GROUP BY date
            """),
            {"cutoff": cutoff, "portids": list(PRICE_MODEL_PORTIDS)},
        )
    ).all()
    risk_rows = (
        await db.execute(
            select(StraitRiskDaily).where(StraitRiskDaily.date >= cutoff)
        )
    ).scalars().all()

    snaps_by_date = {s.snapshot_date: s for s in snap_rows}
    prices_by_date = {p.price_date: p for p in price_rows}
    pw_by_date = {r.date: r for r in pw_rows}
    risk_by_date = {r.date: r for r in risk_rows}
    all_dates = sorted(
        set(snaps_by_date.keys())
        | set(prices_by_date.keys())
        | set(pw_by_date.keys())
        | set(risk_by_date.keys()),
        reverse=True,
    )

    no_barges_from = await barges_hidden_from(db, datetime.now(timezone.utc) - timedelta(days=days))
    out: list[MarketSnapshotResponse] = []
    for d in all_dates:
        s = snaps_by_date.get(d)
        p = prices_by_date.get(d)
        pw = pw_by_date.get(d)
        rk = risk_by_date.get(d)
        pw_cape = (
            s.portwatch_cape_tankers
            if s and s.portwatch_cape_tankers is not None
            else (int(pw.pw_cape_tankers) if pw and pw.pw_cape_tankers is not None else None)
        )
        pw_other = (
            s.portwatch_other_straits_tankers
            if s and s.portwatch_other_straits_tankers is not None
            else (int(pw.pw_other_tankers) if pw and pw.pw_other_tankers is not None else None)
        )
        out.append(
            MarketSnapshotResponse(
                snapshot_date=d,
                is_first_day_without_barges=d == no_barges_from,
                total_active_vessels=s.total_active_vessels if s else None,
                vessels_in_transit=s.vessels_in_transit if s else None,
                vessels_at_port=s.vessels_at_port if s else None,
                avg_fleet_speed=s.avg_fleet_speed if s else None,
                vessels_idle_gt_48h=s.vessels_idle_gt_48h if s else None,
                dark_vessels_count=s.dark_vessels_count if s else None,
                new_ais_gaps_24h=s.new_ais_gaps_24h if s else None,
                resolved_gaps_24h=s.resolved_gaps_24h if s else None,
                avg_gap_duration_hours=s.avg_gap_duration_hours if s else None,
                sts_events_24h=s.sts_events_24h if s else None,
                sts_confirmed_24h=s.sts_confirmed_24h if s else None,
                chokepoint_transits_24h=s.chokepoint_transits_24h if s else None,
                strait_of_hormuz_transits=s.strait_of_hormuz_transits if s else None,
                cape_of_good_hope_transits=s.cape_of_good_hope_transits if s else None,
                bab_el_mandeb_transits=s.bab_el_mandeb_transits if s else None,
                suez_canal_transits=s.suez_canal_transits if s else None,
                strait_of_malacca_transits=s.strait_of_malacca_transits if s else None,
                panama_canal_transits=s.panama_canal_transits if s else None,
                turkish_straits_transits=s.turkish_straits_transits if s else None,
                danish_straits_transits=s.danish_straits_transits if s else None,
                other_straits_transits=s.other_straits_transits if s else None,
                other_straits_traffic_share_pct=s.other_straits_traffic_share_pct if s else None,
                avg_chokepoint_transit_min=s.avg_chokepoint_transit_min if s else None,
                cape_of_good_hope_avg_transit_min=s.cape_of_good_hope_avg_transit_min if s else None,
                other_straits_avg_transit_min=s.other_straits_avg_transit_min if s else None,
                hormuz_bab_avg_transit_min=s.hormuz_bab_avg_transit_min if s else None,
                portwatch_cape_tankers=pw_cape,
                portwatch_other_straits_tankers=pw_other,
                portwatch_hormuz_tankers=int(pw.pw_hormuz_tankers) if pw and pw.pw_hormuz_tankers is not None else None,
                portwatch_hormuz_capacity_tanker=round(float(pw.pw_hormuz_cap_tanker), 1) if pw and pw.pw_hormuz_cap_tanker is not None else None,
                portwatch_bab_el_mandeb_tankers=int(pw.pw_bab_tankers) if pw and pw.pw_bab_tankers is not None else None,
                portwatch_suez_tankers=int(pw.pw_suez_tankers) if pw and pw.pw_suez_tankers is not None else None,
                hormuz_crisis_pressure=rk.hormuz_crisis_pressure if rk else None,
                hormuz_escalation_prob=rk.hormuz_escalation_prob if rk else None,
                hormuz_stranded_vessels=rk.hormuz_stranded_vessels if rk else None,
                hormuz_incidents_count=rk.hormuz_incidents_count if rk else None,
                gdelt_strait_risk_vol=rk.gdelt_strait_risk_vol if rk else None,
                gdelt_strait_tone=rk.gdelt_strait_tone if rk else None,
                cargo_events_24h=s.cargo_events_24h if s else None,
                estimated_volume_barrels_24h=s.estimated_volume_barrels_24h if s else None,
                anchored_waiting_count=s.anchored_waiting_count if s else None,
                avg_port_wait_hours=s.avg_port_wait_hours if s else None,
                port_congestion_pct=s.port_congestion_pct if s else None,
                floating_storage_count=s.floating_storage_count if s else None,
                in_transit_laden_count=s.in_transit_laden_count if s else None,
                in_transit_ballast_count=s.in_transit_ballast_count if s else None,
                news_event_count_24h=getattr(s, "news_event_count_24h", None) if s else None,
                news_max_rank_24h=getattr(s, "news_max_rank_24h", None) if s else None,
                news_net_impact_1d=getattr(s, "news_net_impact_1d", None) if s else None,
                news_net_impact_7d=getattr(s, "news_net_impact_7d", None) if s else None,
                news_supply_risk_score=getattr(s, "news_supply_risk_score", None) if s else None,
                news_sanctions_pressure_7d=getattr(s, "news_sanctions_pressure_7d", None) if s else None,
                news_opec_signal_7d=getattr(s, "news_opec_signal_7d", None) if s else None,
                news_hormuz_x_transit_drop=getattr(s, "news_hormuz_x_transit_drop", None) if s else None,
                news_sanctions_x_dark_fleet=getattr(s, "news_sanctions_x_dark_fleet", None) if s else None,
                brent_close_usd=p.brent_close_usd if p else None,
                wti_close_usd=p.wti_close_usd if p else None,
            )
        )
    return out


@router.post("/recalculate", dependencies=[Depends(require_debug_token)])
async def recalculate_global_oil_snapshots(
    days: int = Query(90, ge=1, le=730, description="Recalculate existing snapshots within the last N days"),
    db: AsyncSession = Depends(get_db),
):
    """Recalculate market feature snapshots for existing dates within the last N days (plus yesterday & today)."""
    now_utc = datetime.now(timezone.utc)
    cutoff = (now_utc - timedelta(days=days)).date()
    today = now_utc.date()
    yesterday = today - timedelta(days=1)

    existing_dates = (
        await db.execute(
            select(OilMarketSnapshot.snapshot_date)
            .where(OilMarketSnapshot.snapshot_date >= cutoff)
            .order_by(OilMarketSnapshot.snapshot_date.asc())
        )
    ).scalars().all()

    dates_to_recalc = sorted(set(existing_dates) | {yesterday, today})
    builder = GlobalOilFeatureBuilder()
    for target_date in dates_to_recalc:
        await builder.aggregate(target_date=target_date)

    return {"recalculated_days": len(dates_to_recalc)}
