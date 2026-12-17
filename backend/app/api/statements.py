"""Who-said-what Statements REST API.

- ``GET /api/statements``: Statements filtered by speaker, target, topic, text and time.
- ``GET /api/statements/actors``: Actor catalog with statement counts.
- ``GET /api/statements/summary``: KPI strip: volume, top speakers/targets/pairs, topics.
- ``GET /api/statements/anomalies``: Stance flips ("X said Z, then T"), new targets, bursts.
- ``POST /api/statements/refresh``: Run one extraction batch now (admin token).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db
from app.models.statements import Actor, Statement
from app.schemas.statements import (
    ActorItem,
    ActorRef,
    AnomalyItem,
    PairCount,
    SpeakerCount,
    StatementItem,
    StatementListResponse,
    StatementSummaryResponse,
    TopicCount,
)
from app.services.statement_anomalies import StatementPoint, detect_all
from app.services.statement_extractor import TOPIC_LIST
from app.services.statement_ingestor import StatementIngestor, statement_counts

router = APIRouter()

# History loaded for anomaly detection, so "new target" means new over this span.
ANOMALY_HISTORY_DAYS = 180


def _ref(a: Optional[Actor]) -> Optional[ActorRef]:
    return ActorRef(slug=a.slug, name=a.name, actor_type=a.actor_type) if a else None


async def _actor_map(db: AsyncSession) -> dict[int, Actor]:
    return {a.id: a for a in (await db.execute(select(Actor))).scalars().all()}


async def _actor_id(db: AsyncSession, slug: Optional[str]) -> Optional[int]:
    if not slug:
        return None
    aid = (await db.execute(select(Actor.id).where(Actor.slug == slug))).scalar()
    if aid is None:
        raise HTTPException(status_code=404, detail=f"Unknown actor '{slug}'")
    return aid


def _item(st: Statement, actors: dict[int, Actor]) -> StatementItem:
    return StatementItem(
        id=st.id,
        speaker=_ref(actors[st.speaker_id]),
        target=_ref(actors.get(st.target_id)) if st.target_id else None,
        said_at=st.said_at,
        quote=st.quote,
        context=st.context,
        is_direct_quote=st.is_direct_quote,
        verb=st.verb,
        topic=st.topic,
        stance=st.stance,
        confidence=st.confidence,
        extraction_method=st.extraction_method,
        source_name=st.source_name,
        source_url=st.source_url,
        mention_count=st.mention_count,
    )


@router.get("", response_model=StatementListResponse)
async def list_statements(
    speaker: Optional[str] = Query(None, description="Speaker actor slug"),
    target: Optional[str] = Query(None, description="Target actor slug"),
    about: Optional[str] = Query(None, description="Actor slug as speaker OR target"),
    topic: Optional[str] = Query(None),
    q: Optional[str] = Query(None, max_length=200, description="Text search in the quote"),
    days: int = Query(90, ge=1, le=3650),
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    direct_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """What did ``speaker`` say about ``target``? Newest first."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    conds = [Statement.said_at >= since, Statement.confidence >= min_confidence]
    speaker_id = await _actor_id(db, speaker)
    target_id = await _actor_id(db, target)
    about_id = await _actor_id(db, about)
    if speaker_id is not None:
        conds.append(Statement.speaker_id == speaker_id)
    if target_id is not None:
        conds.append(Statement.target_id == target_id)
    if about_id is not None:
        conds.append(or_(Statement.speaker_id == about_id, Statement.target_id == about_id))
    if topic:
        if topic not in TOPIC_LIST:
            raise HTTPException(status_code=400, detail=f"topic must be one of {TOPIC_LIST}")
        conds.append(Statement.topic == topic)
    if q:
        conds.append(Statement.quote.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    if direct_only:
        conds.append(Statement.is_direct_quote.is_(True))

    total = (await db.execute(select(func.count()).select_from(Statement).where(*conds))).scalar() or 0
    rows = (
        await db.execute(
            select(Statement).where(*conds).order_by(Statement.said_at.desc(), Statement.id.desc()).offset(offset).limit(limit)
        )
    ).scalars().all()
    actors = await _actor_map(db)
    return StatementListResponse(total=total, items=[_item(s, actors) for s in rows])


@router.get("/actors", response_model=list[ActorItem])
async def list_actors(
    active_only: bool = Query(False, description="Only actors with at least one statement"),
    db: AsyncSession = Depends(get_db),
):
    made = dict(
        (await db.execute(select(Statement.speaker_id, func.count()).group_by(Statement.speaker_id))).all()
    )
    about = dict(
        (
            await db.execute(
                select(Statement.target_id, func.count()).where(Statement.target_id.isnot(None)).group_by(Statement.target_id)
            )
        ).all()
    )
    last = dict(
        (await db.execute(select(Statement.speaker_id, func.max(Statement.said_at)).group_by(Statement.speaker_id))).all()
    )
    out = []
    for a in (await db.execute(select(Actor).order_by(Actor.name))).scalars().all():
        m, ab = made.get(a.id, 0), about.get(a.id, 0)
        if active_only and not (m or ab):
            continue
        out.append(
            ActorItem(
                slug=a.slug, name=a.name, actor_type=a.actor_type, country=a.country, role=a.role,
                statements_made=m, statements_about=ab, last_statement_at=last.get(a.id),
            )
        )
    out.sort(key=lambda x: -(x.statements_made + x.statements_about))
    return out


async def _anomalies(db: AsyncSession, days: int, actors: dict[int, Actor]) -> list[AnomalyItem]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    history_start = now - timedelta(days=max(ANOMALY_HISTORY_DAYS, days + 30))
    rows = (
        await db.execute(
            select(
                Statement.id, Statement.speaker_id, Statement.target_id, Statement.topic,
                Statement.said_at, Statement.stance,
            ).where(Statement.said_at >= history_start, Statement.confidence >= 0.4)
        )
    ).all()
    slug = {aid: a.slug for aid, a in actors.items()}
    by_slug = {a.slug: a for a in actors.values()}
    points = [
        StatementPoint(id=r.id, speaker=slug[r.speaker_id], target=slug.get(r.target_id) if r.target_id else None,
                       topic=r.topic, said_at=r.said_at, stance=r.stance)
        for r in rows
    ]
    found = detect_all(points, now=now, since=since)

    ids = {i for a in found for i in (a.before_id, a.after_id) if i}
    stmts = {}
    if ids:
        stmts = {s.id: s for s in (await db.execute(select(Statement).where(Statement.id.in_(ids)))).scalars().all()}
    return [
        AnomalyItem(
            kind=a.kind,
            speaker=_ref(by_slug.get(a.speaker)) if a.speaker else None,
            target=_ref(by_slug.get(a.target)) if a.target else None,
            detected_at=a.detected_at,
            severity=a.severity,
            description=a.description,
            topic=a.topic,
            stance_delta=a.stance_delta,
            before=_item(stmts[a.before_id], actors) if a.before_id in stmts else None,
            after=_item(stmts[a.after_id], actors) if a.after_id in stmts else None,
            statement_count=len(a.statement_ids),
        )
        for a in found
    ]


@router.get("/anomalies", response_model=list[AnomalyItem])
async def list_anomalies(
    days: int = Query(30, ge=1, le=365),
    kind: Optional[str] = Query(None, pattern="^(stance_flip|new_target|burst)$"),
    speaker: Optional[str] = Query(None),
    target: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Moments where what someone said is out of line with what they said before."""
    actors = await _actor_map(db)
    items = await _anomalies(db, days, actors)
    if kind:
        items = [a for a in items if a.kind == kind]
    if speaker:
        items = [a for a in items if a.speaker and a.speaker.slug == speaker]
    if target:
        items = [a for a in items if a.target and a.target.slug == target]
    return items[:limit]


@router.get("/summary", response_model=StatementSummaryResponse)
async def statements_summary(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    actors = await _actor_map(db)
    in_window = Statement.said_at >= since

    total = (await db.execute(select(func.count()).select_from(Statement).where(in_window))).scalar() or 0
    counts = await statement_counts(db)

    speakers = (
        await db.execute(
            select(Statement.speaker_id, func.count(), func.avg(Statement.stance))
            .where(in_window).group_by(Statement.speaker_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    targets = (
        await db.execute(
            select(Statement.target_id, func.count(), func.avg(Statement.stance))
            .where(in_window, Statement.target_id.isnot(None))
            .group_by(Statement.target_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    pairs = (
        await db.execute(
            select(Statement.speaker_id, Statement.target_id, func.count(), func.avg(Statement.stance))
            .where(in_window, Statement.target_id.isnot(None))
            .group_by(Statement.speaker_id, Statement.target_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    topics = (
        await db.execute(
            select(Statement.topic, func.count()).where(in_window).group_by(Statement.topic).order_by(func.count().desc())
        )
    ).all()
    anomalies = await _anomalies(db, min(days, 30), actors)

    return StatementSummaryResponse(
        days=days,
        total=total,
        last_24h=counts["last_24h"],
        pending_articles=counts["pending_articles"],
        anomalies=len(anomalies),
        top_speakers=[SpeakerCount(actor=_ref(actors[s]), count=c, avg_stance=round(float(a or 0), 3)) for s, c, a in speakers],
        top_targets=[SpeakerCount(actor=_ref(actors[t]), count=c, avg_stance=round(float(a or 0), 3)) for t, c, a in targets],
        top_pairs=[
            PairCount(speaker=_ref(actors[s]), target=_ref(actors[t]), count=c, avg_stance=round(float(a or 0), 3))
            for s, t, c, a in pairs
        ],
        topics=[TopicCount(topic=t, count=c) for t, c in topics],
    )


@router.post("/refresh", dependencies=[Depends(require_debug_token)])
async def refresh_statements(batches: int = Query(1, ge=1, le=20)):
    """Run the extractor over pending articles now (also runs every 15 min in the worker)."""
    return await StatementIngestor().run_once(max_batches=batches)
