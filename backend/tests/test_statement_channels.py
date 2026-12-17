import pytest

from app.statements.catalog import domain_packs, get_catalog, load_packs
from app.statements.channels import (
    KINDS,
    ChannelConfigError,
    google_news_url,
    load_channels,
    parse_channels,
)
from app.statements.ingestor import statement_domains


def test_shipped_config_is_valid():
    channels = load_channels()
    assert {c.key for c in channels} >= {"oil_news_pipeline", "gnews_israel_politics_he"}
    packs = domain_packs()
    for c in channels:
        assert c.kind in KINDS
        assert all(d in packs for d in c.domains)


def test_every_pack_builds_a_catalog_with_unique_aliases_per_actor():
    load_packs.cache_clear()
    for key in domain_packs():
        cat = get_catalog((key,))
        assert cat.actors, key
        for a in cat.actors.values():
            assert len(a.aliases) == len(set(a.aliases)), a.slug


def test_new_rss_channel_needs_only_config():
    [ch] = parse_channels(
        """
        [[channel]]
        key = "kan_news"
        name = "Kan News"
        kind = "rss"
        url = "https://example.com/feed.xml"
        domains = ["israel_politics"]
        language = "he"
        interval_minutes = 30
        """
    )
    assert (ch.kind, ch.language, ch.domains, ch.interval_minutes) == ("rss", "he", ("israel_politics",), 30)
    assert ch.settings == {"url": "https://example.com/feed.xml"}


@pytest.mark.parametrize(
    "block, message",
    [
        ('key = "x_1"\nkind = "rss"\ndomains = ["israel_politics"]', "needs url"),
        ('key = "x_1"\nkind = "telegram"\ndomains = ["israel_politics"]', "unknown kind"),
        ('key = "x_1"\nkind = "rss"\nurl = "u"\ndomains = ["cooking"]', "domains must be"),
        ('key = "Bad Key"\nkind = "rss"\nurl = "u"\ndomains = ["israel_politics"]', "key must be"),
        ('key = "x_1"\nkind = "rss"\nurl = "u"\ndomains = ["israel_politics"]\nlanguage = "fr"', "language"),
    ],
)
def test_bad_channel_config_is_rejected_with_a_clear_message(block, message):
    with pytest.raises(ChannelConfigError, match=message):
        parse_channels("[[channel]]\n" + block)


def test_duplicate_channel_keys_are_rejected():
    block = '[[channel]]\nkey = "a_b"\nkind = "rss"\nurl = "u"\ndomains = ["israel_politics"]\n'
    with pytest.raises(ChannelConfigError, match="duplicate"):
        parse_channels(block + block)


def test_google_news_url_uses_language_and_region():
    url = google_news_url('נתניהו OR "בן גביר"', "he", "IL")
    assert url.startswith("https://news.google.com/rss/search?q=")
    assert url.endswith("&hl=he&gl=IL&ceid=IL:he")


def test_statement_domain_tagging():
    both = ["israel_politics", "oil_geopolitics"]
    assert statement_domains(both, ("israel_politics",), ()) == ["israel_politics"]
    assert statement_domains(both, ("israel_politics", "oil_geopolitics"), ()) == both
    assert statement_domains(["israel_politics"], ("oil_geopolitics",), ()) == ["israel_politics"]


# ── Offline feed fixture (invented headlines, see the XML comment) ────────

FIXTURE = __import__("pathlib").Path(__file__).parent / "fixtures" / "statements" / "local_test_il.xml"


def test_fixture_feed_end_to_end_without_network():
    from app.statements.channels import _items_from_feed
    from app.statements.extractor import extract_statements, detect_language

    items = _items_from_feed(FIXTURE.read_text(encoding="utf-8"), "Google News")
    assert len(items) == 7
    gn = items[-1]
    # Google News style: outlet moved to source, double-encoded &nbsp; and repeated headline dropped
    assert (gn.title, gn.source_name, gn.summary) == ("Liberman vows to expand enlistment", "The Jerusalem Post", "")

    cat = get_catalog(("israel_politics",))
    found = {
        (s.speaker, s.target)
        for it in items
        for s in extract_statements(it.title, it.summary, cat, detect_language(it.title))
    }
    assert found == {
        ("benjamin-netanyahu", "yair-lapid"),
        ("avigdor-liberman", "bezalel-smotrich"),
        ("yair-lapid", "benjamin-netanyahu"),
        ("idf", "itamar-ben-gvir"),
        ("isaac-herzog", "benny-gantz"),
        ("isaac-herzog", "yair-lapid"),
        ("avigdor-liberman", None),
    }
