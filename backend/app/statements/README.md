# Statements: who said what about whom

Turns news headlines into rows of *speaker → target, when, verbatim quote, topic, tone*
and flags tone flips ("X said Z, then T"). Everything subject-specific is configuration.

```
config/channels.toml      where to read: one [[channel]] per news source
config/packs/_core.toml   language rules (speech verbs, tone words) for en / he
config/packs/<domain>.toml one subject area: its actors, topics, extra verbs and words
catalog.py   loads packs and builds the matcher for a set of domains
channels.py  channel kinds (rss, google_news, news_pipeline) + config validation
extractor.py rule-based extraction (+ validated optional LLM pass)
anomalies.py stance flips, new targets, bursts
ingestor.py  worker: sync config → fetch due channels → extract → store
```

## Add a news channel

Append to `config/channels.toml` and restart the worker:

```toml
[[channel]]
key = "kan_news"                 # unique, lowercase_with_underscores
name = "Kan News"
kind = "rss"                     # rss | google_news | news_pipeline
url = "https://example.com/feed.xml"
domains = ["israel_politics"]    # which packs to read it with
language = "he"                  # en | he
interval_minutes = 15
```

A Google News search needs no feed URL: `kind = "google_news"`, `query = '...'`,
`region = "IL"`. A broken channel shows its error in the Statements tab → News channels.

## Import past years (GDELT archive)

[GDELT](https://www.gdeltproject.org) publishes every news article it sees worldwide in
15-minute files, back to 2015. A `kind = "gdelt"` channel reads those files directly (no
search) and keeps the headlines that name an actor of its packs and look like speech (a
speech verb, a colon or a quote). `gdelt_israel_politics` in `channels.toml` is set up for
Israeli politics: English outlets placed in Israel/West Bank/Gaza or on `.il` sites, plus
Hebrew outlets from GDELT's translated stream (headlines stay in Hebrew).

    # in Docker: docker compose exec backend python -m app.statements.backfill ...
    python -m app.statements.backfill --channel gdelt_israel_politics --start 2021-05-01 --end 2021-06-01

- Every file read is recorded in `statement_gdelt_files`; stop it any time and run the
  same command again to resume. Files that failed to download are retried next run.
- About 1.7 GB is downloaded per day of archive (nothing is saved to disk); one month took
  about 25 minutes. Run several months back to back, newest first, rather than all 5 years
  at once.
- GDELT has headlines only (no article text) and the date is when GDELT saw the article,
  normally within 15 minutes of publication.
- People who mattered in past years must be in the pack to be recognised: add them (with
  their role at the time) before importing those years.
- `enabled = true` also reads new files as they appear (~1.7 GB a day of downloads).

## Add a subject area (domain)

Copy `config/packs/israel_politics.toml` to `config/packs/<new_key>.toml`, set `key`, `name`,
`[topics]` and the `[[actors]]`, then point channels at it via `domains`. Actors with the
same `slug` in several packs are merged (e.g. Netanyahu is in oil and Israeli politics).

## Add a new kind of source (code)

```python
from app.statements.channels import register_kind, RawItem

@register_kind("telegram", required=("channel",))
async def fetch_telegram(channel, client, session) -> list[RawItem]:
    ...
```

Then `kind = "telegram"` works in channels.toml. Run `pytest tests/test_statement_*.py`.

## Another language

Add `[verbs.<lang>]`, `[lexicon.<lang>]` and `connectors.<lang>` to `_core.toml`, add the
language code to `SUPPORTED_LANGUAGES` in channels.py, and give actors aliases in it.
