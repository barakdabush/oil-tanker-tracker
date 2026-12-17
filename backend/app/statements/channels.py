"""News channels for the Statements pipeline, configured in ``config/channels.toml``.

A channel = where to read (its *kind* + settings) and how to read it (``domains`` → which
topic packs, ``language``). Built-in kinds:

- ``rss``           any RSS/Atom feed (``url``)
- ``google_news``   a Google News search returned as RSS (``query``, optional ``region``)
- ``news_pipeline`` the articles the existing News Intel fetcher already stored
- ``gdelt``         the GDELT news archive, 15-minute files since 2015 (see ``gdelt.py``)

Adding a new kind in code (e.g. a Telegram channel or an API)::

    @register_kind("my_kind", required=("url",))
    async def fetch_my_kind(channel: ChannelConfig, client: httpx.AsyncClient, session) -> list[RawItem]:
        ...

then use ``kind = "my_kind"`` in channels.toml.
"""

from __future__ import annotations

import hashlib
import html
import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import quote_plus

import httpx

from app.statements.catalog import domain_packs

CHANNELS_FILE = Path(__file__).parent / "config" / "channels.toml"
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,63}$")
SUPPORTED_LANGUAGES = ("en", "he")


@dataclass
class RawItem:
    url: str
    title: str
    summary: str
    published_at: datetime
    source_name: str
    news_article_id: Optional[int] = None  # set by the news_pipeline kind


@dataclass
class ChannelConfig:
    key: str
    name: str
    kind: str
    domains: tuple[str, ...]
    language: str = "en"
    enabled: bool = True
    interval_minutes: int = 15
    settings: dict[str, Any] = field(default_factory=dict)  # kind-specific: url, query, region...


FetchFn = Callable[[ChannelConfig, httpx.AsyncClient, Any], Awaitable[list[RawItem]]]


@dataclass
class KindSpec:
    fetch: FetchFn
    required: tuple[str, ...]


KINDS: dict[str, KindSpec] = {}


def register_kind(name: str, required: tuple[str, ...] = ()):
    def deco(fn: FetchFn) -> FetchFn:
        KINDS[name] = KindSpec(fetch=fn, required=required)
        return fn
    return deco


class ChannelConfigError(ValueError):
    pass


def parse_channels(text: str) -> list[ChannelConfig]:
    """Parse and validate channels.toml content. Raises ChannelConfigError with a clear message."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ChannelConfigError(f"channels.toml: {e}") from e
    packs = domain_packs()
    out: list[ChannelConfig] = []
    seen: set[str] = set()
    for i, ch in enumerate(raw.get("channel", [])):
        where = f"channel #{i + 1} ({ch.get('key', '?')})"
        key = ch.get("key", "")
        if not _KEY_RE.match(key):
            raise ChannelConfigError(f"{where}: key must be lowercase letters, digits and _")
        if key in seen:
            raise ChannelConfigError(f"{where}: duplicate key")
        seen.add(key)
        kind = ch.get("kind")
        if kind not in KINDS:
            raise ChannelConfigError(f"{where}: unknown kind {kind!r}; known kinds: {sorted(KINDS)}")
        missing = [f for f in KINDS[kind].required if not ch.get(f)]
        if missing:
            raise ChannelConfigError(f"{where}: kind {kind!r} needs {', '.join(missing)}")
        domains = tuple(ch.get("domains") or ())
        bad = [d for d in domains if d not in packs]
        if not domains or bad:
            raise ChannelConfigError(f"{where}: domains must be pack keys from {sorted(packs)}, got {list(domains)}")
        lang = ch.get("language", "en")
        if lang not in SUPPORTED_LANGUAGES:
            raise ChannelConfigError(f"{where}: language must be one of {SUPPORTED_LANGUAGES}")
        known = {"key", "name", "kind", "domains", "language", "enabled", "interval_minutes"}
        out.append(
            ChannelConfig(
                key=key,
                name=ch.get("name", key),
                kind=kind,
                domains=domains,
                language=lang,
                enabled=bool(ch.get("enabled", True)),
                interval_minutes=max(1, int(ch.get("interval_minutes", 15))),
                settings={k: v for k, v in ch.items() if k not in known},
            )
        )
    return out


def load_channels(path: Path = CHANNELS_FILE) -> list[ChannelConfig]:
    return parse_channels(path.read_text(encoding="utf-8"))


def url_hash(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


# ── Built-in kinds ──────────────────────────────────────────────────────────

_USER_AGENT = "Mozilla/5.0 (compatible; StatementsBot/1.0)"


async def _get_feed(client: httpx.AsyncClient, url: str) -> str:
    resp = await client.get(url, headers={"User-Agent": _USER_AGENT}, follow_redirects=True)
    resp.raise_for_status()
    return resp.text


def _clean_text(text: str) -> str:
    for _ in range(2):
        text = html.unescape(text or "")
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _clean_for_compare(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()[:120]


def _items_from_feed(xml_text: str, default_source: str) -> list[RawItem]:
    from app.services.news_fetcher import parse_rss_xml

    out = []
    for it in parse_rss_xml(xml_text, default_source, 2):
        # Feeds double-encode entities ("&amp;nbsp;"), which would make copies of one headline differ.
        title, summary = _clean_text(it.title), _clean_text(it.summary)
        source = default_source
        # Google News titles end with " - <Outlet>"
        if " - " in title and default_source.startswith("Google News"):
            head, _, outlet = title.rpartition(" - ")
            if head and 0 < len(outlet) <= 60:
                # The outlet name is not part of the headline ("- The Times of Israel" is no actor).
                title, source = head.strip(), outlet.strip()
        if summary and _clean_for_compare(summary).startswith(_clean_for_compare(title)):
            summary = ""  # Google News repeats the headline as the summary
        out.append(RawItem(url=it.url, title=title, summary=summary, published_at=it.published_at, source_name=source))
    return out


@register_kind("rss", required=("url",))
async def fetch_rss(channel: ChannelConfig, client: httpx.AsyncClient, session) -> list[RawItem]:
    return _items_from_feed(await _get_feed(client, channel.settings["url"]), channel.name)


def google_news_url(query: str, language: str, region: Optional[str]) -> str:
    region = (region or "US").upper()
    return (
        f"https://news.google.com/rss/search?q={quote_plus(query)}"
        f"&hl={language}&gl={region}&ceid={region}:{language}"
    )


@register_kind("google_news", required=("query",))
async def fetch_google_news(channel: ChannelConfig, client: httpx.AsyncClient, session) -> list[RawItem]:
    url = google_news_url(channel.settings["query"], channel.language, channel.settings.get("region"))
    return _items_from_feed(await _get_feed(client, url), "Google News")


@register_kind("news_pipeline")
async def fetch_news_pipeline(channel: ChannelConfig, client: httpx.AsyncClient, session) -> list[RawItem]:
    """Articles already stored by the News Intel fetcher, newer than what this channel has."""
    from sqlalchemy import func, select

    from app.models.news import NewsArticle
    from app.models.statements import StatementArticle

    last_id = (
        await session.execute(
            select(func.max(StatementArticle.news_article_id)).where(StatementArticle.channel_key == channel.key)
        )
    ).scalar() or 0
    rows = (
        await session.execute(
            select(NewsArticle).where(NewsArticle.id > last_id).order_by(NewsArticle.id).limit(5000)
        )
    ).scalars().all()
    return [
        RawItem(url=a.url, title=a.title, summary=a.summary or "", published_at=a.published_at,
                source_name=a.source, news_article_id=a.id)
        for a in rows
    ]


# Kinds defined in their own modules register themselves on import.
from app.statements import gdelt as _gdelt  # noqa: E402,F401
