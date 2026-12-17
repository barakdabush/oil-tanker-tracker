from app.utils.dimensions import (
    PERSISTENCE_REQUIRED,
    DimensionGuard,
    dimensions_agree,
    dwt_fit,
    would_correct,
)

# SARA J (IMO 9438200): web sources ~100 m x ~18 m, 7,005 t; our record had 217 x 34.
DWT = 7005.0


def test_dwt_fit_identifies_the_sane_size():
    assert dwt_fit(100, 18, DWT) is True
    assert dwt_fit(100, None, DWT) is True
    assert dwt_fit(217, 34, DWT) is False


def test_dwt_fit_unknowable_without_dwt():
    assert dwt_fit(100, 18, None) is None


def test_agreeing_update_is_accepted_and_refines():
    g = DimensionGuard()
    assert g.evaluate(1, 100, 18, 102, 18.5, DWT).accept


def test_first_value_accepted():
    assert DimensionGuard().evaluate(1, None, None, 100, 18, DWT).reason == "first_value"


def test_single_conflicting_message_is_rejected_when_known_fits_deadweight():
    d = DimensionGuard().evaluate(1, 100, 18, 217, 34, DWT)
    assert not d.accept and d.reason == "known_fits_deadweight"


def test_wrong_known_size_is_corrected_by_deadweight():
    d = DimensionGuard().evaluate(1, 217, 34, 100, 18, DWT)
    assert d.accept and d.reason == "fits_deadweight"


def test_conflict_without_deadweight_needs_persistence():
    g = DimensionGuard()
    for _ in range(PERSISTENCE_REQUIRED - 1):
        assert not g.evaluate(1, 100, 18, 217, 34, None).accept
    assert g.evaluate(1, 100, 18, 217, 34, None).reason == "persistent_conflict"


def test_flip_flopping_values_never_accepted():
    g = DimensionGuard()
    for _ in range(5):
        assert not g.evaluate(1, 100, 18, 217, 34, None).accept
        assert g.evaluate(1, 100, 18, 100, 18, None).accept  # agreeing message resets the count


def test_missing_new_value_changes_nothing():
    assert not DimensionGuard().evaluate(1, 100, 18, None, None, DWT).accept


def test_would_correct_only_when_deadweight_backs_new_size():
    assert would_correct(217, 34, 100, None, DWT)
    assert not would_correct(100, 18, 217, None, DWT)
    assert not would_correct(217, 34, 100, None, None)
    assert not would_correct(100, 18, 102, None, DWT)


def test_dimensions_agree_tolerances():
    assert dimensions_agree(100, 18, 110, 19)
    assert not dimensions_agree(100, 18, 217, 34)
