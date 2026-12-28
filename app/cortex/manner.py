"""Changing the personality by asking (NEXT_VERSION): "bring Jarvis back", "talk plainly", "call me Alex", "stop calling me sir".

They're the two settings on the Settings page (persona_style, persona), so the Settings page shows the change, and
"undo that" puts it back.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex import voiced

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_JARVIS = re.compile(r"^(?:(?:please )?(?:bring|turn|switch|put) (?:the )?(?:jarvis|butler)(?: (?:personality|voice|mode|act))? back(?: on)?|(?:please )?bring back (?:the )?(?:jarvis|butler)(?: personality)?|"
                     r"(?:be|talk like|speak like|act like|sound like|go back to being) (?:more like )?(?:jarvis|a butler)(?: again)?|jarvis (?:mode|personality)(?: on)?|(?:turn|switch) on (?:the )?(?:jarvis|butler) (?:mode|personality))$", re.I)
_PLAIN = re.compile(r"^(?:(?:just )?(?:talk|speak|answer|reply)(?: to me)? (?:plainly|normally|plain english)|(?:stop|quit) (?:being|talking like|acting like|sounding like) (?:jarvis|a butler)|(?:drop|lose) the (?:butler|jarvis)(?: act| personality| voice)?|"
                    r"(?:turn|switch) off (?:the )?(?:jarvis|butler)(?: (?:mode|personality))?|(?:jarvis|butler) (?:mode|personality) off|no more (?:jarvis|butler))$", re.I)
_NO_SIR = re.compile(r"^(?:(?:please )?(?:stop|quit) calling me (?:sir|that)|(?:please )?(?:don't|do not) call me (?:sir|that)(?: any ?more)?|you (?:don't have|don't need) to call me sir|(?:less|no more) sir)$", re.I)
_NAME = re.compile(r"^(?:(?:please |just |you can (?:just )?)?(?:call|address) me (?:as )?)(?P<n>[a-z][\w'-]{1,19})(?: (?:from now on|instead|again|please))?$", re.I)
_NOT_A_NAME = set("back when if later tomorrow tonight today now again crazy an a the at on in by when once maybe old lazy silly mad stupid something anything that this "
                  "it soon first ambulance taxi cab uber sometime monday tuesday wednesday thursday friday saturday sunday".split())
_SAID = re.compile(r"\s*(?:Please )?(?:Call me [\w'-]+|Don't call me sir)\.?", re.I)


def change(siris: "SirisAI", style: str = "", call_me: str | None = None) -> dict[str, Any]:
    """`call_me`: a name, "sir", or "" for nothing."""
    from app.core import settings_overrides

    style = (style or "").strip().lower()
    if style not in ("", "jarvis", "plain"):
        raise ValueError("The personality is jarvis or plain.")
    changes: dict[str, Any] = {}
    if style and style != (siris.settings.persona_style or "").strip().lower():
        changes["persona_style"] = style
    if call_me is not None:
        call_me = call_me.strip()
        if call_me and not re.fullmatch(r"[A-Za-z][\w'-]{1,19}", call_me):
            raise ValueError("That isn't a name I can use.")
        own = _SAID.sub("", siris.settings.persona or "").strip()
        line = "Don't call me sir." if not call_me else "" if call_me.lower() == "sir" else f"Call me {call_me}."
        if (whole := f"{own} {line}".strip()) != (siris.settings.persona or ""):
            changes["persona"] = whole
    if changes:
        settings_overrides.update(siris, changes)
    return {"personality": siris.settings.persona_style, "calls_them": voiced.called(siris.settings), "changed": bool(changes)}


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    from app.core.user_context import get_turn_role
    from app.cortex.quick import QuickPlan

    if siris.tools.get("set_manner") is None or get_turn_role() != "adult":
        return None
    text = text.strip(" .!?")
    if _JARVIS.match(text):
        return QuickPlan("set_manner", {"style": "jarvis"}, "I never really left. The usual service is resumed." if voiced.on(siris.settings) else "I'm back, and at your service.")
    if _PLAIN.match(text):
        return QuickPlan("set_manner", {"style": "plain"}, "Okay, plain answers from now on. Say \"bring Jarvis back\" if you miss it.")
    if _NO_SIR.match(text):
        return QuickPlan("set_manner", {"call_me": ""}, "Okay, I won't call you that.")
    if (m := _NAME.match(text)) and (name := m.group("n")).lower() not in _NOT_A_NAME:
        name = "sir" if name.lower() == "sir" else name[0].upper() + name[1:]
        return QuickPlan("set_manner", {"call_me": name}, f"Okay, I'll call you {name}.")
    return None


__all__ = ["change", "command"]
