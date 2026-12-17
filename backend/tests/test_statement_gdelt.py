"""GDELT archive channel: file naming, row filtering, headline extraction."""

import io
import zipfile
from datetime import datetime, timezone

from app.statements.catalog import get_catalog
from app.statements.channels import load_channels
from app.statements.extractor import extract_statements
from app.statements.gdelt import (
    GdeltFilter,
    channel_filter,
    file_slots,
    file_url,
    floor_slot,
    may_hold_statement,
    parse_gkg,
    parse_gkg_rows,
)

UTC = timezone.utc
CAT = get_catalog(("israel_politics",))


def _row(url, title, source="example.com", date="20210505120000", locations="", translation="", collection="1"):
    row = [""] * 27
    row[0], row[1], row[2], row[3], row[4] = "id", date, collection, source, url
    row[9], row[25] = locations, translation
    row[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>"
    return row


IL_LOC = "1#Israel#IS#IS#31.5#34.75#IS"
US_LOC = "2#Ohio, United States#US#USOH#40#-82#OH"


def test_file_slots_and_urls():
    start, end = datetime(2021, 5, 1, tzinfo=UTC), datetime(2021, 5, 2, tzinfo=UTC)
    slots = file_slots(start, end)
    assert len(slots) == 96 and slots[0] == datetime(2021, 5, 1, 23, 45, tzinfo=UTC) and slots[-1] == start
    assert floor_slot(datetime(2021, 5, 1, 10, 29, 59, tzinfo=UTC)) == datetime(2021, 5, 1, 10, 15, tzinfo=UTC)
    assert file_url(slots[-1], "en").endswith("/20210501000000.gkg.csv.zip")
    assert file_url(slots[-1], "he").endswith("/20210501000000.translation.gkg.csv.zip")


def test_english_rows_need_an_israeli_place_or_outlet():
    flt = GdeltFilter(CAT, countries=frozenset({"IS"}), source_suffixes=(".il",))
    rows = [
        _row("https://a.com/1", "Lapid says Netanyahu must go", locations=IL_LOC),
        _row("https://b.com/2", "Bennett says school board vote is final", locations=US_LOC),  # a different Bennett
        _row("https://c.co.il/3", "Gantz says coalition talks continue", source="c.co.il"),
        _row("https://a.com/1", "Lapid says Netanyahu must go", locations=IL_LOC),  # duplicate URL
        _row("https://d.com/4", "Lapid says Netanyahu must go", locations=IL_LOC, collection="2"),  # not a web article
    ]
    n, items = parse_gkg_rows(rows, "en", flt)
    assert n == 5
    assert [i.url for i in items] == ["https://a.com/1", "https://c.co.il/3"]
    assert items[0].published_at == datetime(2021, 5, 5, 12, tzinfo=UTC)


def test_hebrew_stream_keeps_hebrew_sources_and_unescapes_titles():
    flt = GdeltFilter(CAT)
    title = "&#x5D2;&#x5D3;&#x5E2;&#x5D5;&#x5DF; &#x5E1;&#x5E2;&#x5E8; &#x5D4;&#x5DE;&#x5DC;&#x5D9;&#x5E5; &#x5E2;&#x5DC; &#x5D9;&#x5D0;&#x5D9;&#x5E8; &#x5DC;&#x5E4;&#x5D9;&#x5D3;"
    rows = [
        _row("https://www.inn.co.il/1", title, source="inn.co.il", translation="srclc:heb;eng:GT-HEB 1.0.1"),
        _row("https://it.example/2", "Netanyahu: «nessun accordo»", translation="srclc:ita;eng:GT-ITA 1.0.1"),
    ]
    _, items = parse_gkg_rows(rows, "he", flt)
    assert [i.title for i in items] == ["גדעון סער המליץ על יאיר לפיד"]
    found = extract_statements(items[0].title, "", CAT)
    assert [(s.speaker, s.target) for s in found] == [("gideon-saar", "yair-lapid")]


def test_storage_filter_wants_an_actor_and_a_sign_of_speech():
    assert may_hold_statement("Lapid says Netanyahu must go", CAT)
    assert may_hold_statement('השר: "נתניהו מבין שעליו לרדת מהבמה"', CAT)
    assert not may_hold_statement("Israel to open its borders to tour groups", CAT)  # no speech
    assert not may_hold_statement("Cabinet says the budget passed", CAT)  # no known actor
    assert not may_hold_statement('ח"כ נתניהו בכנסת היום', CAT)  # gershayim is not a quote


def test_parse_gkg_reads_zipped_file():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr("x.gkg.csv", "\t".join(_row("https://a.com/1", "Lapid says Netanyahu must go", locations=IL_LOC)) + "\n")
    n, items = parse_gkg(data.getvalue(), "en", GdeltFilter(CAT))
    assert n == 1 and len(items) == 1


def test_gdelt_channel_config():
    ch = next(c for c in load_channels() if c.key == "gdelt_israel_politics")
    assert ch.kind == "gdelt" and not ch.enabled and ch.settings["streams"] == ["en", "he"]
    flt = channel_filter(ch)
    assert "IS" in flt.countries and flt.source_suffixes == (".il",)


import pytest  # noqa: E402


@pytest.mark.parametrize(
    "headline, expected",
    [
        # Real GDELT headlines from May 2021
        ("Israel: Under a thousand COVID patients - Israel National News", []),
        ("Israel: Jewish and Arab mobs spread violence", []),
        ('ארה"ב: האינפלציה עלתה באפריל בקצב המהיר מזה כמעט 13 שנה', []),
        ("Palestine and Israel: Education International condemns all acts of violence against children", []),
        ("Palestinian rapper living in Israel says he's 'scared for his life' amid violence", []),
        ('צה"ל תקף מעל 130 יעדים ברצועה', []),
        ('כחלק מהתקיפה הנרחבת: צה"ל תקף 9 בתים נוספים של מפקדים בחמאס', []),
        ("IDF says 4,000 rockets were fired from Gaza towards Israel since conflict reignited", [("idf", None)]),
        ("ביידן: שוחחתי עם נתניהו, מקווה שהעימות ייגמר בקרוב", [("joe-biden", "benjamin-netanyahu")]),
        ("Donald Trump Blames 'Biden's Weakness,' Lack of Israel Support for Escalating Violence", [("donald-trump", "joe-biden")]),
        ("Hamas Gaza chief threatens to renew fighting if Israel 'violates' Al-Aqsa", [("hamas", "israel")]),
        ("נתניהו על בנט: 'ממשלת ריפוי? איזו התנשאות, איזו שנאה'", [("benjamin-netanyahu", "naftali-bennett")]),
        ('ליברמן נגד גנץ: "מלחמה על תיק? ייתכן שהוא בונה אליבי"', [("avigdor-liberman", "benny-gantz")]),
        ("Lapid attacks Netanyahu over coalition talks", [("yair-lapid", "benjamin-netanyahu")]),
    ],
)
def test_may_2021_headlines(headline, expected):
    assert [(s.speaker, s.target) for s in extract_statements(headline, "", CAT)] == expected


@pytest.mark.parametrize(
    "headline, expected",
    [
        ("U.N. chief says Israel, Gaza fighting 'utterly appalling'", []),
        ("Israel's Iron Dome gets heavy funding by US, Biden urged to review assistance", []),
        ("Biden needs to tell Democrats that Hamas is the bad guy", []),
        ("Biden Fails to Condemn Antisemitic Attacks by Pro-Palestinian Activists Nationwide", []),
        ("Houthis endangering lives of over a million Yemenis in Marib, says Netanyahu", [("benjamin-netanyahu", None)]),
        ("Biden urged Netanyahu to de-escalate", [("joe-biden", "benjamin-netanyahu")]),
    ],
)
def test_not_statements_by_the_named_actor(headline, expected):
    assert [(s.speaker, s.target) for s in extract_statements(headline, "", CAT)] == expected


@pytest.mark.parametrize(
    "headline, expected",
    [
        ("Israel accused of manipulating media with false information to trick Hamas", []),
        ("Israeli Military Accused of Using Media to Trick Hamas Militants in Gaza", []),
        # Netanyahu is the speaker, but the rules only see "says Israel": better nothing than Israel.
        ('Netanyahu defends Gaza strikes, says Israel will do "whatever it takes to restore order"', []),
        ("Netanyahu accused Lapid of lying", [("benjamin-netanyahu", "yair-lapid")]),
    ],
)
def test_passive_and_trailing_names(headline, expected):
    assert [(s.speaker, s.target) for s in extract_statements(headline, "", CAT)] == expected


@pytest.mark.parametrize(
    "text, sign",
    [
        ("Netanyahu Says No Iran Nuke Deal", -1),
        ("Israel PM vows 'very powerful' response if Hamas breaks ceasefire", -1),
        ("No breakthrough on ceasefire with Israel", -1),
        ("Biden backs ceasefire talks", 1),
        ("ליברמן: לא יהיה הסכם עם החמאס", -1),
        ("גנץ: תומך בהסכם", 1),
    ],
)
def test_negated_friendly_words_count_as_hostile(text, sign):
    from app.statements.extractor import detect_language, score_stance

    stance = score_stance(text, CAT, 0.0, detect_language(text))
    assert (stance > 0) - (stance < 0) == sign


def test_hebrew_headline_with_unknown_titled_politician_is_kept():
    assert may_hold_statement('ח"כ רזבוזוב: "הופכים כל אבן כדי להקים ממשלה"', CAT)
    assert not may_hold_statement("שר הביטחון העביר מידע מסווג", CAT)  # a post, no name
