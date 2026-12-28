"""How rested you feel against the scores (4.63): does readiness, or the hours you slept, match how you actually feel?

Brad rates each morning 1 to 5 (How rested you feel, 4.49). Over the last 90 mornings this pairs each rating with that
morning's readiness and last night's sleep, and learns:

- how closely readiness and hours slept follow how you feel (a correlation, with at least 8 rated mornings);
- the sleep you usually had on mornings you felt rested (4 or 5) and on mornings you felt tired (1 or 2), and from that
  the hours you seem to need, against the sleep target set in Health (a suggestion; it never changes the target);
- readiness on rested mornings against tired ones, so a readiness score can be read in your own terms.

These are patterns in your ratings, not a diagnosis. SirisOS shows it under Health → Sleep, and chat reads it in the
sleep plan.
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import mean, median
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

DAYS = 90
MIN_PAIRS = 8
MIN_EACH = 3
# NEXT_VERSION: what it takes to say more than "so far": a target to change, or which score to go by.
SURE_MORNINGS, SURE_RESTED, SURE_GAP = 20, 8, 0.25


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mx, my = mean(xs), mean(ys)
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    if sx == 0 or sy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def strength(r: float | None) -> str | None:
    if r is None:
        return None
    a = abs(r)
    word = "closely" if a >= 0.6 else "fairly well" if a >= 0.4 else "a little" if a >= 0.2 else "hardly at all"
    return word if r >= 0 or a < 0.2 else f"the wrong way ({word})"


def learn(days: dict[str, dict[str, float]], readiness: dict[str, float], target_h: float) -> dict[str, Any]:
    """From each day's figures (`rested` 1-5, `sleep_hours`) and the kept readiness by day."""
    from app.health.sleep_factors import clear_of_chance

    rated = sorted((d, float(m["rested"])) for d, m in days.items() if (m or {}).get("rested") is not None)
    with_ready = [(r, readiness[d]) for d, r in rated if d in readiness]
    with_sleep = [(r, float(days[d]["sleep_hours"])) for d, r in rated if (days.get(d) or {}).get("sleep_hours") is not None]
    r_ready = pearson([a for a, _ in with_ready], [b for _, b in with_ready]) if len(with_ready) >= MIN_PAIRS else None
    r_sleep = pearson([a for a, _ in with_sleep], [b for _, b in with_sleep]) if len(with_sleep) >= MIN_PAIRS else None
    good_sleep = [h for r, h in with_sleep if r >= 4]
    bad_sleep = [h for r, h in with_sleep if r <= 2]
    good_ready = [s for r, s in with_ready if r >= 4]
    bad_ready = [s for r, s in with_ready if r <= 2]
    rested_h = round(median(good_sleep), 2) if len(good_sleep) >= MIN_EACH else None
    tired_h = round(median(bad_sleep), 2) if len(bad_sleep) >= MIN_EACH else None
    suggested = None
    if rested_h is not None and len(good_sleep) >= SURE_RESTED and clear_of_chance(good_sleep, [h for r, h in with_sleep if r < 4]) and abs(round(rested_h * 4) / 4 - target_h) >= 0.25:
        suggested = max(6.5, min(9.0, round(rested_h * 4) / 4))
    out = {
        "mornings": len(rated), "days": DAYS,
        "readiness_match": round(r_ready, 2) if r_ready is not None else None,
        "sleep_match": round(r_sleep, 2) if r_sleep is not None else None,
        "rested_sleep_h": rested_h, "tired_sleep_h": tired_h,
        "rested_readiness": round(mean(good_ready)) if len(good_ready) >= MIN_EACH else None,
        "tired_readiness": round(mean(bad_ready)) if len(bad_ready) >= MIN_EACH else None,
        "target_h": target_h, "suggested_target_h": suggested,
        "better_guide": None,
    }
    if r_ready is not None and r_sleep is not None and min(len(with_ready), len(with_sleep)) >= SURE_MORNINGS and abs(r_ready - r_sleep) >= SURE_GAP:
        out["better_guide"] = "readiness" if r_ready > r_sleep else "sleep"
    out["text"] = _text(out)
    return out


def _h(v: float) -> str:
    hours, minutes = int(v), round((v - int(v)) * 60)
    if minutes == 60:
        hours, minutes = hours + 1, 0
    return f"{hours} h {minutes:02d}" if minutes else f"{hours} h"


def _text(o: dict[str, Any]) -> str:
    if o["mornings"] < MIN_PAIRS:
        left = MIN_PAIRS - o["mornings"]
        return (f"Rate how rested you feel each morning and SirisAI learns how your scores line up with it: "
                f"{left} more morning{'s' if left != 1 else ''} to go.")
    bits = []
    if o["readiness_match"] is not None:
        bits.append(f"readiness follows how rested you feel {strength(o['readiness_match'])}")
    if o["sleep_match"] is not None:
        bits.append(f"hours slept follow it {strength(o['sleep_match'])}")
    text = f"Over {o['mornings']} rated mornings, " + (" and ".join(bits) if bits else "there's not enough to compare yet") + "."
    if o["rested_sleep_h"] is not None:
        text += f" You felt rested after about {_h(o['rested_sleep_h'])} of sleep"
        text += f", and tired after {_h(o['tired_sleep_h'])}." if o["tired_sleep_h"] is not None else "."
    if o["rested_readiness"] is not None and o["tired_readiness"] is not None:
        text += f" Readiness averaged {o['rested_readiness']} on rested mornings and {o['tired_readiness']} on tired ones."
    if o["suggested_target_h"] is not None:
        text += (f" Your sleep target is {o['target_h']:g} h; {o['suggested_target_h']:g} h looks closer to what you need"
                 " (you can change it under Sleep debt).")
    if o["better_guide"] == "sleep":
        text += " Lately your hours slept say more about how you'll feel than readiness does."
    elif o["better_guide"] == "readiness":
        text += " Readiness is the better guide to how you'll feel."
    return text + " A pattern in your ratings, not a diagnosis."


def build(siris: "SirisAI", on: date | None = None) -> dict[str, Any]:
    from app.health import overview, sleep_debt

    on = on or overview.today(siris)
    data = siris.health.days((on - timedelta(days=DAYS)).isoformat(), on.isoformat())
    ready = {r["date"]: float(r["score"]) for r in overview.recent_readiness(siris, on, DAYS + 1) if r.get("score") is not None}
    return learn(data, ready, sleep_debt.rule(siris).target_h)
