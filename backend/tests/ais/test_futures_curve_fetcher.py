"""Which futures contracts make the curve, and what its shape is called."""

from datetime import date

from app.services.futures_curve_fetcher import build_contract_schedule, classify_curve_structure


def test_build_contract_schedule_wti_and_brent():
    sched_cl = build_contract_schedule("CL=F", today=date(2026, 12, 2))
    assert len(sched_cl) == 6
    assert sched_cl[0]["contract"] == "CLF27.NYM"
    assert sched_cl[0]["months_out"] == 1
    assert sched_cl[-1]["contract"] == "CLZ27.NYM"
    assert sched_cl[-1]["months_out"] == 12

    sched_bz = build_contract_schedule("BZ=F", today=date(2026, 12, 2))
    assert sched_bz[0]["contract"] == "BZG27.NYM"
    assert sched_bz[-1]["contract"] == "BZF28.NYM"


def test_classify_curve_structure():
    assert classify_curve_structure(-12.0) == "Steep Backwardation"
    assert classify_curve_structure(-2.5) == "Backwardation"
    assert classify_curve_structure(0.3) == "Flat"
    assert classify_curve_structure(2.8) == "Contango"
    assert classify_curve_structure(7.5) == "Steep Contango"
