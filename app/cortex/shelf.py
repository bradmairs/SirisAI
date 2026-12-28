"""Downloads that are stuck, subtitles, audiobooks, what's kept off the Wi-Fi and the NAS's backups, without the model
(4.124.0)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _day, _join, _Miss, _now, _rows, _rx, _some
from app.cortex.screens import loads

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_DL = r"(?:the |my |our |any )?(?:downloads?|films?|movies?|shows?|episodes?)"
_STUCK = _rx(rf"what(?:'s| is|'re| are) (?:stuck|not downloading|holding (?:up|back) {_DL})|(?:is|are) (?:there )?(?:anything|{_DL})(?: downloads?)? (?:stuck|stalled|failing|failed)(?: downloading)?|why (?:are|is|aren't|isn't) {_DL} (?:stuck|stalled|not (?:finishing|downloading|working)|finishing|downloading|working)|which {_DL} (?:is|are) (?:stuck|stalled)")
_WHY = _rx(r"why(?:'s| is|'s the|hasn't|isn't| hasn't| isn't) (?:the (?:film |movie |show )?)?(?P<t>.{2,60}?) (?:(?:still )?(?:stuck|stalled|not (?:here|downloading|downloaded|finished|on plex))(?: yet)?|(?:finished |been )?(?:downloaded|downloading|finished|here|on plex)(?: yet)?)")
_CLEAR = re.compile(r"^(?:please |can you |could you )*(?:clear|remove|delete|cancel|get rid of|bin) (?:the |that |my )?(?:stuck|stalled|failed) (?:download|one|film|movie|show|episode)(?: and (?:find|try|get|look for) another(?: (?:one|copy))?)?(?: please)?[?.!]*$", re.I)
_BY_HAND = "import it by hand"
_AS_GOOD = "as good or better"

_NO_SUBS = _rx(r"(?:what|which(?: (?:films|movies|shows|episodes|things))?)(?:'s| is| are|'re)? (?:still )?(?:missing|without|(?:doesn't|don't) have|needs?|got no) (?:any )?subtitles|(?:is|are) (?:there )?(?:any(?:thing)?|any (?:films|movies|shows|episodes)) (?:still )?(?:missing|without) subtitles|what subtitles (?:are|'re) (?:we |you )?missing|how many (?:films|movies|shows|episodes|things) (?:are )?(?:missing|don't have|need) subtitles")
_FIND_SUBS = re.compile(r"^(?:please |can you |could you )*(?:search|look|go) for (?:the |any |all (?:the )?)?(?:missing )?subtitles(?: (?:again|now|please))*[?.!]*$|^(?:please |can you )*(?:find|get|download) (?:the |all (?:the )?)?missing subtitles(?: (?:again|now|please))*[?.!]*$", re.I)

_BOOK = r"audio ?books?"
_BOOKS_GOING = _rx(rf"(?:what|which|any) {_BOOK} (?:are |is )?(?:being )?download(?:ing|ed)?(?: (?:now|at the moment|right now))?|(?:are|is) (?:there )?any {_BOOK} downloading|how(?:'s| is| are) (?:the |my )?{_BOOK}(?: downloads?)?(?: (?:going|coming along))?")
_HAVE_BOOK = _rx(rf"(?:do|have) (?:we|i) (?:have|got) (?:the |an? )?{_BOOK} (?:of |called |by )?(?P<t>.{{2,60}})|(?:do|have) (?:we|i) (?:have|got) (?P<t2>.{{2,60}}?) (?:as an?|on) {_BOOK}|is (?P<t3>.{{2,60}}?) (?:in|on) (?:listenarr|my {_BOOK}|the {_BOOK})")
_BOOKS = _rx(rf"(?:what|which) {_BOOK} (?:do|have) (?:we|i) (?:have|got)|(?:what are )?(?:the |my |our )?(?:newest|latest|new) {_BOOK}|how many {_BOOK} (?:do|have) (?:we|i) (?:have|got)|what {_BOOK} (?:are|is) new|what's new in {_BOOK}")

_TIDIED = _rx(r"what(?:'s| has| did|'d)? cleanuparr (?:been )?(?:do(?:ne|ing)?|removed?|cleaned(?: up)?|clean up|deleted?)(?: (?:lately|recently|today|this week|this month))?|has cleanuparr (?:done|removed|cleaned(?: up)?) anything(?: (?:lately|recently|today|this week|this month))?")
_BLOCKED = _rx(r"(?:what|who|which devices?)(?:'s| is| are|'re)? (?:being )?(?:blocked|banned|kept)(?: (?:from|off|on) (?:the |my |our )?(?:wi-?fi|network|internet))|(?:is|are) (?:there )?(?:any(?:thing|one)?|any devices?) blocked(?: (?:from|off|on) (?:the |my |our )?(?:wi-?fi|network|internet))?|(?:what|which) devices? (?:have (?:i|we|you) )?blocked(?: (?:from|off|on) (?:the |my |our )?(?:wi-?fi|network|internet))?")
_NAS_BACKUPS = _rx(r"(?:did|have|has|are|is|do) (?:the |my |our )?(?:nas(?:'s)?|synology(?:'s)?|hyper) ?backups? (?:run|work|working|done|ok(?:ay)?|finish|finished|been running|happen|current|up to date)(?: (?:last night|today|overnight|ok(?:ay)?))?|when (?:was|did) (?:the |my |our )?(?:last |latest )?(?:nas|synology|hyper) ?backups?(?: (?:last )?(?:run|happen|finish))?|how are (?:the |my )?(?:nas|synology) backups")


def _all(films: Any, shows: Any) -> list[dict[str, Any]]:
    if films is None and shows is None:
        raise _Miss
    return loads([{**r, "from": tool} for tool, part in (("radarr", films), ("sonarr", shows)) if part is not None for r in _rows(part)])


def _why(row: dict[str, Any]) -> str:
    return f"{row['called']}: {row['problem']}"


def _hint(rows: list[dict[str, Any]]) -> str:
    return " Say \"clear the stuck download\" and I'll remove it and look for another copy." if len(rows) == 1 and _BY_HAND not in rows[0]["problem"] and _AS_GOOD not in rows[0]["problem"] else ""


def _stuck(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(films: Any, shows: Any) -> str:
        rows = _all(films, shows)
        bad = [r for r in rows if r.get("problem")]
        if not bad:
            return f"Nothing's stuck. {_count(len(rows), 'download is', 'downloads are')} on the way." if rows else "Nothing's stuck, and nothing's downloading."
        return f"{_count(len(bad), 'download is', 'downloads are')} stuck. {'. '.join(_why(r) for r in bad[:4])}.{f' And {len(bad) - 4} more.' if len(bad) > 4 else ''}{_hint(bad)}"

    return Instant([("radarr_queue", {}), ("sonarr_queue", {})], say, optional=True)


def _why_not(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import screens

    owned = screens._owned(siris, m.group("t").strip())  # noqa: SLF001
    if not owned:
        return None
    row = owned[0]

    def say(queue: Any) -> str:
        mine = loads(screens._queued(_rows(queue), row))  # noqa: SLF001
        bad = [r for r in mine if r.get("problem")]
        if bad:
            return f"{bad[0]['called']} is stuck, because {bad[0]['problem']}.{_hint(bad)}"
        if mine:
            return f"It's on its way: {row['title']} is {screens._going(mine)}."  # noqa: SLF001
        if row["kind"] == "film" and not row.get("has_file"):
            return f"No copy of {row['title']} has been found yet" + ("." if row.get("monitored") is not False else ", and Radarr isn't looking for one: it's not being followed.")
        return f"{row['title']} is here." if row["kind"] == "film" else screens._so_far(siris, row)  # noqa: SLF001

    return Instant([("radarr_queue" if row["kind"] == "film" else "sonarr_queue", {})], say)


def _no_subs(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(films: Any, shows: Any) -> str:
        if films is None and shows is None:
            raise _Miss
        f, by_show = [str(r["title"]) for r in _rows(films or []) if r.get("title")], {}
        for r in _rows(shows or []):
            if r.get("series_title"):
                by_show[r["series_title"]] = by_show.get(r["series_title"], 0) + 1
        said = ([f"{_count(len(f), 'film')} ({_some(f, 3)})"] if f else []) + ([f"{_count(sum(by_show.values()), 'episode')} ({_some([f'{n} of {t}' for t, n in sorted(by_show.items(), key=lambda kv: -kv[1])], 3)})"] if by_show else [])
        return f"Missing subtitles: {_join(said)}. Say \"look for missing subtitles\" and I'll have Bazarr try again." if said else "Nothing's missing subtitles."

    return Instant([("bazarr_wanted_movies", {}), ("bazarr_wanted_episodes", {})], say, optional=True)


def _books_going(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = [r for r in _rows(found) if r.get("title") and str(r.get("status") or "").lower() != "completed"]
        if not rows:
            return "No audiobooks are downloading."
        said = [f"{r['title']}" + (f", stuck: {str(r['problem'])[:100].rstrip('.')}" if r.get("problem") else f", {r['progress_percent']:.0f}% done" if r.get("progress_percent") else "") for r in rows]
        return f"{_count(len(rows), 'audiobook')}: {'; '.join(said[:4])}."

    return Instant([("listenarr_queue", {})], say)


def _book(row: dict[str, Any]) -> str:
    return str(row["title"]) + (f" by {row['authors'][0]}" if row.get("authors") else "")


def _have_book(siris: "SirisAI", m: re.Match[str]) -> Instant:
    title = next(v for k in ("t", "t2", "t3") if (v := m.group(k))).strip(" ?.")

    def say(found: Any) -> str:
        rows = [b for b in found["books"] if b.get("title")]
        if not rows:
            return f"No, there's no audiobook of {title} in Listenarr."
        here, not_yet = [b for b in rows if b["here"]], [b for b in rows if not b["here"]]
        if here:
            return f"Yes, {_some([_book(b) for b in here], 4)}." + (f" {_some([str(b['title']) for b in not_yet], 3)} {'is' if len(not_yet) == 1 else 'are'} on the list but not here yet." if not_yet else "")
        return f"{_some([_book(b) for b in not_yet], 3)} {'is' if len(not_yet) == 1 else 'are'} on the list, but not here yet."

    return Instant([("listenarr_library", {"search": title})], say)


def _books(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = [b for b in found["books"] if b.get("title")]
        return f"{_count(found['count'], 'audiobook')}. The newest: {_some([_book(b) for b in rows if b['here']][:5] or [_book(b) for b in rows][:5])}." if rows else "There are no audiobooks in Listenarr yet."

    return Instant([("listenarr_library", {})], say)


def _reason(key: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).lower()


def _tidied(siris: "SirisAI", m: re.Match[str]) -> Instant:
    said = m.group(0).lower()
    days, when = (1, "in the last day") if "today" in said else (30, "in the last month") if "month" in said else (7, "in the last week")

    def say(found: Any) -> str:
        parts = []
        if found["removed"]:
            why = [f"{n} {_reason(k)}" for k, n in sorted(found["removed_because"].items(), key=lambda kv: -kv[1])]
            parts.append(f"removed {_count(found['removed'], 'bad download')}" + (f" ({_some(why, 3)})" if why else ""))
        if found["replacements_found"]:
            parts.append(f"found {_count(found['replacements_found'], 'replacement')}")
        if found["finished_and_tidied"]:
            parts.append(f"tidied away {_count(found['finished_and_tidied'], 'finished one')}")
        return f"{when[0].upper()}{when[1:]}, Cleanuparr {_join(parts)}." if parts else f"Cleanuparr hasn't had to remove anything {when}."

    return Instant([("cleanuparr_report", {"days": days})], say)


def _blocked(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        from app.cortex.premises import _devices

        rows = sorted({str(r["called"]) for r in _devices(siris, _rows(found))}, key=str.lower)
        return f"{_count(len(rows), 'device')} blocked: {_some(rows, 8)}. Say \"unblock\", its name and \"from the Wi-Fi\" to let one back on." if rows else "Nothing's blocked."

    return Instant([("unifi_list_clients", {"blocked": True})], say)


def _nas_backups(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.tools.get("synology_get_status") is None:
        return None
    asked_when = m.group(0).lower().startswith("when")   # NEXT_VERSION: "when" was answered with "Yes"

    def say(found: Any) -> str:
        from app.security import backups

        if found.get("backups_unread"):
            return f"I couldn't see the NAS's backups. {found['backups_unread']}"
        now = _now(siris)
        rows = backups.evaluate(found.get("backup_tasks") or [], datetime.now(UTC), siris.settings.backup_max_age_hours, now.tzinfo)  # type: ignore[arg-type]
        if not rows:
            return "The NAS has no Hyper Backup tasks."
        bad = [r for r in rows if not r["ok"]]
        if bad:
            return "Something needs a look: " + "; ".join(f"{r['name']}, {r['problem']}" for r in bad[:4]) + "."
        last = max((datetime.fromisoformat(r["last_run"]).astimezone(now.tzinfo) for r in rows if r["last_run"]), default=None)
        when = f" The last one finished {_day(last.date(), now.date())} at {last:%H:%M}." if last else ""
        return (f"Yes, {rows[0]['name']} is up to date." if len(rows) == 1 else f"Yes, all {len(rows)} NAS backups are up to date.").removeprefix("Yes, " if asked_when else "").replace("all ", "All ", asked_when) + when

    return Instant([("synology_get_status", {})], say)


def _only_nas(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Did the backups run?" when the NAS's are the ones there are."""
    return _nas_backups(siris, m) if siris.tools.get("server_backups_check") is None else None


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    if _FIND_SUBS.match(text) and siris.tools.get("bazarr_search_wanted_subtitles") is not None:
        return QuickPlan("bazarr_search_wanted_subtitles", {}, "Okay, Bazarr is looking for the missing subtitles.")
    if not _CLEAR.match(text):
        return None
    rows: list[dict[str, Any]] = []
    for name in ("radarr", "sonarr"):
        client = getattr(siris.tools.get(f"{name}_queue"), "_client", None)
        if client is not None:
            rows += [{**r, "from": name} for r in client.queue()]
    bad = [r for r in loads(rows) if r.get("problem")]
    if len(bad) != 1 or not bad[0].get("id"):
        return None
    row = bad[0]
    from app.homelab import trouble

    again = trouble.again(row["problem"])
    return QuickPlan(f"{row['from']}_remove_queue_item", {"queue_id": row["id"], "blocklist": again, "name": row["called"]},
                     f"Done, {row['called']} is gone{' and another copy is being looked for' if again else ''}.")


from app.cortex.everyday import _BACKUPS  # noqa: E402

SHAPES = [("stuck", _STUCK, _stuck), ("why not here", _WHY, _why_not), ("no subtitles", _NO_SUBS, _no_subs), ("audiobooks going", _BOOKS_GOING, _books_going), ("audiobook here", _HAVE_BOOK, _have_book),
          ("audiobooks", _BOOKS, _books), ("cleanuparr", _TIDIED, _tidied), ("blocked", _BLOCKED, _blocked), ("nas backups", _NAS_BACKUPS, _nas_backups), ("only nas backups", _BACKUPS, _only_nas)]
