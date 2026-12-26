# Data checks

Small read-only queries that look for wrong data in the production database. They run in the
`incident-monitor` container. Results: `GET /api/system/data-checks`, the table `data_check_runs` (30 days),
and the log of the container.

## Add a check

1. Add an entry to `CHECKS` in `backend/app/services/data_checks/checks.py`:

   ```python
   DataCheck(
       "ports_without_country", HOURLY, WARNING,
       "A port has no country, so it is missing from the filter by country.",
       "SELECT id, name FROM ports WHERE country IS NULL",
   ),
   ```

   The query returns the **bad** rows; no rows means the check passed. Put the columns that tell which row is
   bad first: five rows are shown in the issue. The description goes into the issue, so use plain words.

2. Add a case with the same name to `CASES` in `backend/tests/data_checks/cases.py`: rows that must pass, rows
   that must be found, and how many. Without it `test_every_check_has_a_case` fails in CI.

Nothing else needs to know about the check.

The database also keeps data that the app never shows, such as STS events near a port. A problem there is a false
alarm. For STS events, wrap the query in `_of_shown_sts_events(query, "id")`.

## Schedule

| Group | When | Time limit | Use it for |
|---|---|---|---|
| `NEW_ROWS` | every 15 minutes | 5 s | large tables, only rows stored since the last run: the query must use `:since` and `:until` |
| `HOURLY` | every hour | 5 s | the state now |
| `NIGHTLY` | once, from 04:30 Israel time | 20 s | a whole day of positions, joins of whole tables, totals per day |

Never read the full history of `vessel_positions`: always say from when (`time > ...`). Only chunks of the
last 3 days are not compressed, and they are the only ones the present checks read.

Rows count as new 10 minutes after their own time, as some arrive late. Later ones are not checked.
After a stop of more than 6 hours, only the last 6 hours are checked.

A round is skipped, and logged, when less than `DATA_CHECKS_MIN_AVAILABLE_MB` (350) of memory is free or the
load is over 1.5 per processor. Skipped checks run in the next round; at night until 08:30.

## Issues

- An issue opens after two failed runs in a row, or after one if the check is `CRITICAL`. There is one per
  check, with the label `data-check`. That label does not start the auto-fix agent.
- A check that takes too long or crashes is `broken`. That is never a pass: two broken runs open an issue too.
- While it keeps failing, there is one comment a day.
- When it passes again, the issue closes: after one clean run, or four for `NEW_ROWS`, where one clean quarter
  of an hour says little.
- At most `INCIDENT_MAX_ISSUES_PER_DAY` new ones a day, counted apart from other incidents.

## Settings

| Setting | Default | |
|---|---|---|
| `DATA_CHECKS_OBSERVE_ONLY` | `true` | only store and log results. Set to `false` in the server's `.env` to open issues |
| `DATA_CHECKS_ENABLED` | `true` | `false` stops the checks |

When observing ends, a check that is failing at that moment gets its issue within 10 minutes.

## Run the tests

The queries need PostgreSQL 16 with PostGIS; without a server these tests are skipped, also in CI. They use
their own database, `data_checks_test`, which they drop and make again.

```bash
cd backend
TEST_DATABASE_URL=postgresql://admin:secret@localhost:5432/postgres python -m pytest tests/data_checks
```

In the first night after the STS meetings change (#288) goes live, `sts_recordings_not_joined` can fail once, while
old recordings are still being checked. That opens no issue.
