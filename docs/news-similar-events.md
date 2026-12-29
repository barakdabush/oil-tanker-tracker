# What the oil price did after similar news

Under each headline on the Dashboard and the News page we show what Brent (or WTI) did after similar past events. API
`/api/news/events`, field `prediction.horizons[...].history`, code `backend/app/services/similar_event_history.py`.

This is history, not a forecast: we have not shown that similar events tell where the price goes next.

| | |
|---|---|
| Similar events | the at most 12 closest matches, at least 7 days older than the headline, with a known price at the end of the window |
| Median, range | the middle, lowest and highest real price move. Every event counts the same, nothing is cut off or smoothed |
| Window | always 3 days in the headline figure. The details also show 4 hours, 24 hours and 7 days |
| Too few | no figure with events from fewer than 6 different days. With 6 separate moves the range holds the true median in 97% of the cases, with 5 in 94% |
| Unknown | an event without a known price is left out. Never 0 |

The API still has `expected_return_pct` and `confidence_pct`, which the forecast model uses. They are not a median and not a
chance: the first is weighted by similarity, scaled by volatility, cut off and pulled to the average of the category, the
second is a fixed formula of similarity and agreement. Do not show them to customers.

## Known limits

- Events a few days apart partly saw the same price move, so 6 days can hold fewer than 6 separate moves.
- A price is the closest one we have, at most 12 hours (4-hour window) or 72 hours (longer windows) from the exact time.
