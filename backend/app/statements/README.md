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
