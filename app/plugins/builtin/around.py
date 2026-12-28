"""Around the house by voice (4.98.0): phrases you teach it, announcements, quiet for a while, what's lent and borrowed, a stopwatch.

- **teach_phrase / taught_phrases / forget_phrase**: "when I say movie time, dim the lounge lights" (app/cortex/taught.py).
- **set_manner**: "bring Jarvis back", "talk plainly", "call me Alex" (app/cortex/manner.py).
- **announce**: "tell everyone dinner's ready", on every voice satellite, or in one room.
- **be_quiet**: "don't disturb me for an hour" (app/notify/quiet.py). Reminders and anything urgent still come through.
- **lend / lent_and_borrowed / returned**: "I lent the drill to Sam", "who has my drill?" (app/household/loans.py).
- **stopwatch**: "start a stopwatch", "how long has it been?".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.plugins.base import Tool, ToolPermission


class _Mine(Tool):
    def __init__(self, siris: Any) -> None:
        self._siris = siris


def _args(required: tuple[str, ...] = (), **properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _text(what: str) -> dict[str, str]:
    return {"type": "string", "description": what}


class TeachPhraseTool(_Mine):
    name = "teach_phrase"
    description = ("Teach SirisAI the user's own phrase: 'when I say movie time, dim the lounge lights' (phrase='movie time', means='dim the lounge "
                   "lights'), or their own name for a thing: 'when I say the big light I mean the lounge lamp' (is_name=true). Only when they ask for it.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("phrase", "means"), phrase=_text("What they'll say."), means=_text("What it means, in the user's words, as they'd ask for it."),
                       is_name={"type": "boolean", "description": "True when it's a name for a thing, used inside other sentences."})

    def run(self, phrase: str = "", means: str = "", is_name: bool = False, **kwargs: Any) -> Any:
        from app.cortex import taught

        return taught.teach(self._siris, phrase, means, name=bool(is_name))


class TaughtPhrasesTool(_Mine):
    name = "taught_phrases"
    description = "The user's own phrases and names that SirisAI has been taught, and what each means ('what phrases have I taught you?')."
    permission = ToolPermission.READ
    parameters = _args()

    def run(self, **kwargs: Any) -> Any:
        from app.cortex import taught

        return {"phrases": taught.every(self._siris)}


class ForgetPhraseTool(_Mine):
    name = "forget_phrase"
    description = "Forget a phrase or name the user taught SirisAI ('forget the phrase movie time')."
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("phrase",), phrase=_text("The phrase, as they say it."))

    def run(self, phrase: str = "", **kwargs: Any) -> Any:
        from app.cortex import taught

        return taught.forget(self._siris, phrase)


class SetMannerTool(_Mine):
    name = "set_manner"   # NEXT_VERSION
    description = ("Change how SirisAI talks to the user, only when they ask: its Jarvis personality on or off ('bring Jarvis back', 'talk plainly'), "
                   "or what it calls them ('call me Alex', 'stop calling me sir').")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(style={"type": "string", "enum": ["jarvis", "plain"]}, call_me=_text("A name, 'sir', or empty for nothing. Leave out to keep it."))

    def run(self, style: str = "", call_me: str | None = None, **kwargs: Any) -> Any:
        from app.cortex import manner

        return manner.change(self._siris, style, call_me)


class AnnounceTool(_Mine):
    name = "announce"
    description = ("Say something out loud on the voice satellites: every room, or one ('tell everyone dinner's ready', 'tell the kitchen I'm on my way'). "
                   "Only when the user asks for an announcement.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("message",), message=_text("What to say, as it should be heard."), room=_text("One room, e.g. 'kitchen'. Leave out for every room."))

    def __init__(self, siris: Any, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(siris)
        self._transport = transport   # for tests

    def run(self, message: str = "", room: str | None = None, **kwargs: Any) -> Any:
        from app.satellites import everywhere

        return everywhere.announce(self._siris, message, room, transport=self._transport)


class BeQuietTool(_Mine):
    name = "be_quiet"
    description = ("Hold notifications and spoken alerts for a while ('do not disturb for an hour', 'be quiet until 3'), or stop holding them (minutes=0). "
                   "Reminders and anything urgent still come through.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("minutes",), minutes={"type": "number", "description": "How long, in minutes. 0 ends it."})

    def run(self, minutes: float = 60, **kwargs: Any) -> Any:
        from app.notify import quiet

        return quiet.start(self._siris, timedelta(minutes=float(minutes))) if float(minutes) > 0 else quiet.stop(self._siris)


class LendTool(_Mine):
    name = "lend"
    description = "Keep track of a thing lent to someone, or borrowed from them ('I lent the drill to Sam', 'I borrowed Jo's ladder')."
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("what", "who"), what=_text("The thing, e.g. 'drill'."), who=_text("The other person."),
                       borrowed={"type": "boolean", "description": "True when the user borrowed it. Defaults to false: they lent it."})

    def run(self, what: str = "", who: str = "", borrowed: bool = False, **kwargs: Any) -> Any:
        from app.household import loans

        return loans.add(self._siris, what, who, borrowed=bool(borrowed))


class LentAndBorrowedTool(_Mine):
    name = "lent_and_borrowed"
    description = "What the user has lent out and borrowed, to or from whom, and since when ('who has my drill?', 'what have I lent out?')."
    permission = ToolPermission.READ
    parameters = _args()

    def run(self, **kwargs: Any) -> Any:
        from app.household import loans

        return {"things": loans.every(self._siris)}


class ReturnedTool(_Mine):
    name = "returned"
    description = "A thing that was lent or borrowed has gone back ('Sam gave the drill back')."
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("what",), what=_text("The thing."), who=_text("The other person, if said."))

    def run(self, what: str = "", who: str = "", **kwargs: Any) -> Any:
        from app.household import loans

        return loans.back(self._siris, what, who)


class StopwatchTool(_Mine):
    name = "stopwatch"
    description = "A stopwatch: start it, stop it, or see how long it's been going."
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(("action",), action={"type": "string", "enum": ["start", "stop", "check"], "description": "What to do."})
    KEY = "stopwatch"

    def run(self, action: str = "check", **kwargs: Any) -> Any:
        from app.cortex.jot import spoken

        now, started = datetime.now(UTC), self._siris.state.get(self.KEY)
        if action == "start":
            self._siris.state.set(self.KEY, now.isoformat())
            return {"message": "Started." if not started else "Started again from zero."}
        if not started:
            return {"message": "The stopwatch isn't running."}
        gone = spoken(now - datetime.fromisoformat(started))
        if action == "stop":
            self._siris.state.set(self.KEY, None)
            return {"message": f"Stopped at {gone}."}
        return {"message": f"{gone[0].upper()}{gone[1:]} so far."}


AROUND_TOOLS = (SetMannerTool, TeachPhraseTool, TaughtPhrasesTool, ForgetPhraseTool, BeQuietTool, LendTool, LentAndBorrowedTool, ReturnedTool, StopwatchTool)
