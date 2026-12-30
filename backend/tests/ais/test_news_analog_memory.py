"""Which past news events count as similar to a headline."""

from datetime import datetime, timedelta, timezone

from app.services.news_analog_memory import HistoricalEventRecord, NewsAnalogMemory


def test_news_analog_memory_matches_only_similar_events_that_were_known():
    t0 = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    records = [
        # Past similar Hormuz tanker attack events (+2.0% to +2.8% over 24h)
        HistoricalEventRecord(
            id=1,
            headline="Oil tanker struck by missile near Strait of Hormuz",
            summary="Tanker caught fire in Strait of Hormuz causing shipping halt.",
            event_type="chokepoint_attack_blockade",
            chokepoints=("Strait of Hormuz",),
            entities=("Iran",),
            first_seen_at=t0,
            market_aligned_at=t0,
            effective_direction=0.85,
            returns={"4h": 0.011, "24h": 0.024, "3d": 0.031, "7d": 0.018},
        ),
        HistoricalEventRecord(
            id=2,
            headline="Tanker catches fire in Strait of Hormuz after drone attack",
            summary="Maritime incident disrupts crude transit through Hormuz.",
            event_type="chokepoint_attack_blockade",
            chokepoints=("Strait of Hormuz",),
            entities=("Iran",),
            first_seen_at=t0 + timedelta(days=5),
            market_aligned_at=t0 + timedelta(days=5),
            effective_direction=0.85,
            returns={"4h": 0.009, "24h": 0.020, "3d": 0.025, "7d": 0.012},
        ),
        # Unrelated OPEC hike (-2.5% over 24h)
        HistoricalEventRecord(
            id=3,
            headline="OPEC+ agrees to boost crude output and unwind voluntary cuts",
            summary="Producers plan to add barrels next quarter.",
            event_type="opec_production_decision",
            chokepoints=(),
            entities=("OPEC",),
            first_seen_at=t0 + timedelta(days=8),
            market_aligned_at=t0 + timedelta(days=8),
            effective_direction=-0.8,
            returns={"4h": -0.012, "24h": -0.025, "3d": -0.030, "7d": -0.022},
        ),
        # Target new Hormuz attack event (arrives at day 15)
        HistoricalEventRecord(
            id=4,
            headline="Oil tanker struck by drone in Strait of Hormuz",
            summary="Vessel on fire near Strait of Hormuz.",
            event_type="chokepoint_attack_blockade",
            chokepoints=("Strait of Hormuz",),
            entities=("Iran",),
            first_seen_at=t0 + timedelta(days=15),
            market_aligned_at=t0 + timedelta(days=15),
            effective_direction=0.85,
            returns={},
        ),
        # Future event at day 20 — MUST NEVER be leaked into target event #4's analogs
        HistoricalEventRecord(
            id=5,
            headline="Oil tanker struck by drone in Strait of Hormuz future leak test",
            summary="Future event that must be excluded.",
            event_type="chokepoint_attack_blockade",
            chokepoints=("Strait of Hormuz",),
            entities=("Iran",),
            first_seen_at=t0 + timedelta(days=20),
            market_aligned_at=t0 + timedelta(days=20),
            effective_direction=0.85,
            returns={"4h": -0.10, "24h": -0.15, "3d": -0.15, "7d": -0.15},
        ),
    ]

    memory = NewsAnalogMemory(records=records)
    similar = memory.history_for_event(
        records[3],
        symbol="BZ=F",
        reference_time=t0 + timedelta(days=15, hours=1),
    )

    assert similar.similarity_mode == "hybrid_tfidf_structured"
    matched_ids = [a.event_id for a in similar.analogs]
    assert 1 in matched_ids and 2 in matched_ids
    assert 5 not in matched_ids  # strict anti-leakage!


def test_news_analog_memory_dense_embedding_mode():
    t0 = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    past = HistoricalEventRecord(
        id=10,
        headline="Completely different wording about Gulf shipping",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=(),
        entities=(),
        first_seen_at=t0,
        market_aligned_at=t0,
        effective_direction=0.5,
        embedding=[1.0, 0.0, 0.0, 0.0, 0.5, 0.5, 0.0, 0.0],
        returns={"24h": 0.018},
    )
    target = HistoricalEventRecord(
        id=11,
        headline="Unrelated lexical terms",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=(),
        entities=(),
        first_seen_at=t0 + timedelta(days=10),
        market_aligned_at=t0 + timedelta(days=10),
        effective_direction=0.5,
        embedding=[0.98, 0.02, 0.0, 0.0, 0.48, 0.52, 0.0, 0.0],
        returns={},
    )
    memory = NewsAnalogMemory(records=[past, target])
    similar = memory.history_for_event(target, symbol="BZ=F", reference_time=t0 + timedelta(days=11))
    assert similar.similarity_mode == "dense_embedding"
    assert [a.event_id for a in similar.analogs] == [10]
    assert similar.analogs[0].similarity >= 0.70


def test_news_analog_memory_skips_commentary_follow_ups_and_the_opposite_direction():
    t0 = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
    # 1. Valid distant high-match analog (30 days earlier, +4.0% move, dirty headline)
    strong_past = HistoricalEventRecord(
        id=101,
        headline="Iran threatens to close Strait of Hormuz &nbsp; | Videos - Hindustan Times",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=t0,
        market_aligned_at=t0,
        effective_direction=0.8,
        embedding=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": 0.04},
    )
    # 2. Commentary/explainer piece (20 days earlier) — MUST be excluded from analogs
    commentary_past = HistoricalEventRecord(
        id=102,
        headline="Are oil companies profiting from the Iran war? Experts explain - ABC News",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=t0 + timedelta(days=10),
        market_aligned_at=t0 + timedelta(days=10),
        effective_direction=0.8,
        embedding=[0.99, 0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": -0.05},
    )
    # 3. Recent follow-up only 3 days before target — MUST be excluded by 7-day cooldown
    recent_followup = HistoricalEventRecord(
        id=103,
        headline="Tehran repeats warning to shut Strait of Hormuz",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=t0 + timedelta(days=27),
        market_aligned_at=t0 + timedelta(days=27),
        effective_direction=0.8,
        embedding=[0.99, 0.01, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": -0.06},
    )
    # Target event at day 30
    target = HistoricalEventRecord(
        id=104,
        headline="Iran threatens to shut Hormuz forever if US launches new attack",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=t0 + timedelta(days=30),
        market_aligned_at=t0 + timedelta(days=30),
        effective_direction=0.8,
        embedding=[0.99, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={},
    )

    memory = NewsAnalogMemory(records=[strong_past, commentary_past, recent_followup, target])
    similar = memory.history_for_event(target, symbol="BZ=F", reference_time=t0 + timedelta(days=31))

    matched_ids = [a.event_id for a in similar.analogs]
    assert matched_ids == [101]
    assert 102 not in matched_ids  # commentary excluded
    assert 103 not in matched_ids  # 3-day-old follow-up blocked by 7-day cooldown
    assert similar.similarity_mode == "dense_embedding"
    # Display headline should be cleaned of &nbsp; and "| Videos - Hindustan Times"
    assert "&nbsp;" not in similar.analogs[0].headline
    assert "Hindustan Times" not in similar.analogs[0].headline

    # Verify opposite-direction penalty: bearish "reopen Hormuz" must rank same-direction
    # deal analog strictly above bullish "blockade Hormuz", and exclude "5 Essential Things to Know"
    reopen_target = HistoricalEventRecord(
        id=201,
        headline="Trump: US and China want Strait of Hormuz reopened",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Trump", "Iran"),
        first_seen_at=t0 + timedelta(days=40),
        market_aligned_at=t0 + timedelta(days=40),
        effective_direction=-0.75,
        embedding=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={},
    )
    bullish_blockade = HistoricalEventRecord(
        id=202,
        headline="Trump announces Strait of Hormuz blockade after Iran talks collapse",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Trump", "Iran"),
        first_seen_at=t0,
        market_aligned_at=t0,
        effective_direction=0.85,
        embedding=[0.99, 0.14, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": 0.05},
    )
    bearish_reopen = HistoricalEventRecord(
        id=203,
        headline="US and Iran discuss phased deal to reopen Hormuz",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=("Iran",),
        first_seen_at=t0 + timedelta(days=5),
        market_aligned_at=t0 + timedelta(days=5),
        effective_direction=-0.70,
        embedding=[0.95, 0.31, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": -0.03},
    )
    listicle = HistoricalEventRecord(
        id=204,
        headline="Strait of Hormuz: 5 Essential Things to Know",
        summary="",
        event_type="geopolitical_escalation",
        chokepoints=("Strait of Hormuz",),
        entities=(),
        first_seen_at=t0 + timedelta(days=10),
        market_aligned_at=t0 + timedelta(days=10),
        effective_direction=-0.5,
        embedding=[0.99, 0.10, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        returns={"24h": 0.02},
    )
    mem2 = NewsAnalogMemory(records=[bullish_blockade, bearish_reopen, listicle, reopen_target])
    similar2 = mem2.history_for_event(reopen_target, symbol="BZ=F", reference_time=t0 + timedelta(days=41))
    ids2 = [a.event_id for a in similar2.analogs]
    assert 204 not in ids2  # listicle excluded
    assert ids2[0] == 203   # same-direction reopen analog ranks #1 above opposite-direction blockade
