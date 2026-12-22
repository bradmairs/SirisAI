"""One question about a project at a time (4.74).

Brad (2026-12-22): ask once whether a project is finished when all its tasks are ticked, and ask about the idle ones one
at a time, so each is active or on hold. Until now the idle ones came three together in a push on Sundays, to be answered
in chat.

Each evening, with nothing about a project still waiting for an answer, there's one card: a project whose tasks are all
ticked (vault engine 3.64, `all_ticked`) first, else the one that has been idle longest. A tap answers it. "Still going"
is kept in the note, so that's never asked again; an idle project isn't asked about again for four weeks. A card nobody
answered in a week makes way for the next.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

SOURCE = "brain_project"                  # attention source
ASKED_KEY = "second_brain_projects_asked"  # {project: date last asked}
OPEN_KEY = "second_brain_project_open"    # {date, title}: the card that's waiting
WAIT = timedelta(days=7)


def _waiting(siris: "SirisAI", day: date) -> str | None:
    last = siris.state.get(OPEN_KEY) or {}
    if not last or date.fromisoformat(last["date"]) + WAIT <= day:
        return None
    return next((i["title"] for i in siris.attention.list("open") if i["source"] == SOURCE), None)


def ask_today(siris: "SirisAI", day: date) -> dict[str, Any]:
    from app.second_brain.jobs import _due_again

    if waiting := _waiting(siris, day):
        return {"waiting": waiting}
    found = siris.second_brain.insights(30)
    asked = dict(siris.state.get(ASKED_KEY) or {})
    done = next((p for p in found.get("all_ticked") or [] if _due_again(asked, p["title"], day)), None)
    idle = next((p for p in found.get("stale_projects") or [] if _due_again(asked, p["title"], day)), None)
    pick = done or idle
    siris.attention.supersede(SOURCE, "", "Not answered")
    siris.state.set(OPEN_KEY, {})
    if pick is None:
        return {"asked": None}
    title = pick["title"]
    if done:
        question = f"Is {title} finished?"
        count = pick.get("tasks") or 0
        body = ("Its one task is ticked." if count == 1 else f"All {count} of its tasks are ticked.") + \
            " Finished moves its note to the archive, where search still finds it. Still going, and I won't ask again."
        buttons = [action("finished", "Finished"), action("active", "Still going")]
    else:
        question = f"Is {title} active or on hold?"
        body = f"Nothing has been added to it in {pick['days_idle']} days."
        buttons = [action("active", "Active"), action("on_hold", "On hold")]
    siris.attention.raise_item(f"{SOURCE}:{title}", "suggestion", question, source=SOURCE, severity="info", body=body,
                               payload={"project": title}, actions=buttons)
    asked[title] = day.isoformat()
    siris.state.set(ASKED_KEY, asked)
    siris.state.set(OPEN_KEY, {"date": day.isoformat(), "title": title})
    return {"asked": title}


def _set(status: str, said: str) -> Any:
    def run(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
        return siris.second_brain.project_status(payload["project"], status), said
    return run


register_action(SOURCE, "finished", _set("done", "Finished, and in the archive"))
register_action(SOURCE, "active", _set("active", "Still active"))
register_action(SOURCE, "on_hold", _set("on-hold", "On hold"))
