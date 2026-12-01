"""Purged, embargoed expanding walk-forward splits."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ml.config import MAX_HORIZON


@dataclass
class Fold:
    test_year: int
    train_mask: np.ndarray
    val_mask: np.ndarray
    test_mask: np.ndarray


def walk_forward_folds(
    dates: np.ndarray,
    first_test_year: int,
    last_test_year: int,
    embargo: int = MAX_HORIZON,
    val_days: int = 252,
) -> list[Fold]:
    """Yearly expanding-window folds over rows tagged with ``dates`` (datetime64; panel rows allowed).

    Operates on *unique trading dates* so the embargo counts trading days, not rows:
      * test  = all dates in ``test_year``
      * gap   = ``embargo`` trading days dropped before the test start (labels of the last train
                rows reach up to ``embargo`` days ahead, so they never overlap the test period)
      * val   = the last ``val_days`` train dates (early stopping/tuning), separated from the
                remaining train by another ``embargo`` gap
    """
    dates = np.asarray(dates).astype("datetime64[D]")
    uniq = np.unique(dates)
    years = uniq.astype("datetime64[Y]").astype(int) + 1970
    folds: list[Fold] = []
    for y in range(first_test_year, last_test_year + 1):
        test_idx = np.where(years == y)[0]
        if len(test_idx) == 0:
            continue
        t0 = test_idx[0]
        train_last = t0 - embargo - 1
        if train_last < val_days + embargo + 100:
            continue
        val_first = train_last - val_days + 1
        fit_last = val_first - embargo - 1
        train_dates = uniq[: fit_last + 1]
        val_dates = uniq[val_first : train_last + 1]
        test_dates = uniq[test_idx]
        folds.append(
            Fold(
                test_year=y,
                train_mask=np.isin(dates, train_dates),
                val_mask=np.isin(dates, val_dates),
                test_mask=np.isin(dates, test_dates),
            )
        )
    return folds
