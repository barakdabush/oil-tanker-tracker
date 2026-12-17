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

## People not in the list yet (Hebrew)

Hebrew headlines name politicians with a title: "ח"כ שיקלי מודיע…", "השר גינזבורג מכחול לבן:".
While extracting, every Hebrew headline is scanned for a title (ח"כ, חבר/ת הכנסת, השר/ה,
שר/ת + ministry, סגן/ית השר) and the name after it (`discovery.py`). Hebrew has no capital
letters, so the name is a known first name + surname, or a single word (the surname); it
stops at verbs, common words, "from/to + a known party or person" and punctuation.

Names that are not known actors become **pending candidates** (`actor_candidates`), grouped
by surname, with the articles they appeared in. They are not used in statements. In the
Statements tab, "People to review" lists those seen at least twice:

- **Approve** (fix the Hebrew name, optionally add the English one): the person becomes an
  actor (origin `approved`) and the articles that named them are read again at once.
  They are matched by full name or with a title ("ח"כ סופר", "השר סופר"), never the bare
  surname, since many surnames are ordinary words. If another known person has the same
  surname, only the full name matches.
- **Decline**: hidden and never proposed again (API: `POST /candidates/{id}/reopen` undoes it).

Approved people live in the database like any other actor; edit them (party, role, more
names) with `PATCH /api/statements/actors/{slug}`.

## Manage people in the database (API)

The `actors` table is where people live. The pack files are the starting list: their
actors are copied in and kept in step with the file (`origin = pack`). Anything added or
changed through the API belongs to the database from then on (`origin = manual`, or
`approved` for a reviewed candidate) and the file no longer overwrites it.

| Call | Does |
|---|---|
| `GET /api/statements/actors?domain=…&include_removed=…` | everyone, with names matched, origin and counts |
| `GET /api/statements/actors/{slug}` | one actor |
| `POST /api/statements/actors` | add: `name`, `aliases` (names to match, any language), `domains`, optional `slug`, `actor_type`, `country`, `role`, `affiliations` |
| `PATCH /api/statements/actors/{slug}` | change only the fields sent |
| `DELETE /api/statements/actors/{slug}` | stop recognising them and drop their statements (row kept, inactive) |
| `POST /api/statements/actors/{slug}/reset` | back to the file version (undoes edits and removal) |

```bash
curl -X POST localhost:8000/api/statements/actors -H 'content-type: application/json' -d '{
  "name": "Eitan Ginzburg", "domains": ["israel_politics"], "role": "Communications minister (2021)",
  "aliases": ["איתן גינזבורג", "השר גינזבורג", "ח\"כ גינזבורג", "Eitan Ginzburg"],
  "affiliations": ["national-unity"]}'
```

After every change the stored headlines that mention the old or new names (up to 5,000,
newest first) are read again, so statements appear, change or disappear at once. A name
already used by another actor is refused (409). Adding someone who waits in "People to
review" resolves that candidate. Avoid a bare surname that is an ordinary word (סופר,
גולן): use the full name or the titled form ("ח"כ סופר").

## Clean data

- Headlines and summaries are decoded (`&nbsp;`, double-encoded `&amp;nbsp;`) before
  extraction, and a summary that only repeats the headline (Google News adds
  "headline + outlet") is dropped, so one headline is never stored twice.
- One row per statement: the same words by the same speaker about the same target merge
  into one row (`mention_count` grows) when they appear on the same day or again within
  3 days (`REPEAT_WINDOW` in `ingestor.py`, matched by `quote_key`). Said again later,
  they are a new row: a repeat over time, which flip detection needs.
- Scraps are not statements: one-word quotes, "report", "5 outlets compared", or only
  names and titles ("Iran FM Araghchi").
- Fixing the rules? Re-extract: `UPDATE statement_articles SET extracted_at = NULL` (and
  delete the statements) and the worker rebuilds them from the stored articles.

## Narrative and sentiment of each statement

Every statement gets two more labels, shown in the Statements tab and filterable
(`GET /api/statements?narrative=threat&sentiment=negative`):

- **Narrative**: what the statement does: threat, accusation, denial, criticism, warning,
  demand, promise, praise / support, reaching out, or plain statement. The speech verb
  decides first ("איים" → threat), otherwise words in the text ("חייבת להתפטר" → demand),
  skipping words right after a negation ("לא מתכוון להתפטר"). The rules are the
  `[narratives.*]` tables in `packs/_core.toml`; packs can add words or new narratives.
- **Sentiment**: the tone of the sentence itself, -1 negative … +1 positive. (Stance stays
  the speaker's attitude to the target.) Hebrew uses a small free local model,
  [DictaBERT sentiment](https://huggingface.co/dicta-il/dictabert-sentiment) (CC BY 4.0),
  run on CPU with onnxruntime: 185 MB, about 300 sentences a second, no GPU or PyTorch on
  the server. English, or no model installed: the tone word lists.

Installing the model is automatic: the deploy workflow builds it with
`ml/export_sentiment.py` (cached until that script changes) into the backend image, and
the worker scores new statements with it in a short-lived process when at least
`STATEMENTS_SENTIMENT_MIN_FREE_MB` (600) is free; it peaks at ~400 MB. That process is
the first the kernel kills if memory still runs out, and is capped at 1.5 GB of address
space, so it cannot take down the worker or the database. If
the model build fails, the deploy still goes ahead and sentiment uses the word lists.

The model is shrunk to 8-bit numbers with `reduce_range`. A plain 8-bit build overflows on
CPUs without VNNI instructions (many servers) and quietly gives wrong scores. To catch
that or any broken build, `sense.json` stores check sentences with their PyTorch scores.
The worker re-scores them before using the model and refuses a model that disagrees (log:
"Sentiment model refused"), keeping the word lists until the next restart.
`python -m app.statements.sense --check` runs the same check by hand.

By hand (local runs): `python ml/export_sentiment.py --out backend/models/sentiment-he`,
set `STATEMENTS_SENTIMENT_MODEL_DIR` to that folder. `python -m app.statements.sense
--rescore` recomputes all stored statements; `--text "..."` scores a sentence to try it.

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
