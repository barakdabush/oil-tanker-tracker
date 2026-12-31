# Sanctions lists

A ship is shown as sanctioned when it is surely on the **US** or the **UK** list. When it is only possibly that
ship, it is "possibly sanctioned". We hold no other list (such as the EU's), so "not on the US or UK list" says no more
than that.

| List | File | Numbers | Dates it gives |
|---|---|---|---|
| US (OFAC SDN) | `sanctionslistservice.ofac.treas.gov` `SDN.CSV`, every 12 hours | IMO, MMSI, call sign | none, so we show when we last checked |
| UK Sanctions List | `sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv`, checked every 12 hours | IMO only | the date of the list, and the day each ship was put on it |

## One rule for both

`services/sanctions.py` checks every ship against each list with the same rules, and joins the answers: the surest
match comes first (then the US), the other one is in `also_listed`. `services/sanctions_lists.py` puts the tables together
in `LISTINGS`, which the checks of ships, the endpoint and the data checks all read. Each list keeps its own table,
because a fetcher deletes the ships that its own file no longer has.

- **IMO number:** a sure match, also after a new name. The name on the list can be an old one.
- **Another record of the same hull:** sure or possible, as sure as the records are joined.
- **MMSI:** only on the US list, and only sure when the IMO number, name or call sign matches too.

A ship that sends no IMO number, and never did, cannot be found on the UK list.

A ship counts as listed whatever the list imposes. That differs per ship, so the screen quotes the list
("shipping sanctions", "prohibition of port entry") and never says "asset freeze" by itself. When the list refers to
its column "Other information" for details, we do not repeat those.

## Sanctioned only on the map

The button shows ships that are surely on a list; "possibly sanctioned" ones are left out. The map loads at most 3,000
ships per view, so it also asks for `/api/vessels?sanctioned_only=true`, which filters before that limit. The replay
filters the ships it loaded (at most 250).

## The UK file

About 50 MB, with people and companies too; on 23 December 2026 it had 932 rows for 694 ships, of which 693 have an IMO
number. A ship has a row per name, so rows are joined by "Unique ID" and the "Primary Name" is kept.

- It is downloaded only when it changed (`ETag`), to a temporary file, and read row by row: about 0.5 MB of memory.
- **A bad file never replaces our copy.** It is refused, with an error in the log, when the report date or a column is
  missing, when it has fewer than 300 ships, or when it has less than 80% of the ships of our copy. The system page then shows
  the list as stale after a day. If so many ships really left the list, delete the `UK` row of `sanctions_list_copies`:
  the next check takes the file. Below 300 ships, lower `_MIN_SHIPS` as well.

## Ship-to-ship events

An event is marked (`sts_events.sanctioned_vessel`) when the meeting ends. As the UK list says when a ship was put on it,
earlier events **after that day** are marked as well, at each check of the list (`services/sts_sanction_marks.py`).
Events before that day stay unmarked. Old values are in `data_repair_undo`. The mark raises the confidence, as in the detector,
but never the status, so no count or chart jumps.

The US file has no such day, so events from before we held a US listing are not marked again.

## Licence

UK government information is normally published under the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), which asks for
this line: *Contains public sector information licensed under the Open Government Licence v3.0.* The file itself names no
licence and the start page of its site is closed, so this is **not confirmed for this list**.
