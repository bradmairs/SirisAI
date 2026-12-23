"""Your body measurements (NEXT_VERSION): waist, chest, arms and the rest, left and right, body fat and weight as typed in My
SETSTRA or SirisOS, and the goals set for them. SirisOS sends them with SirisGym's summary (`POST /siris/health/gym`,
app/health/gym.py): `body` has the lot; a SirisOS from before it still sends the last three days' `measurements`.

Chat and voice answer from them with the health_measurements tool, and the health overview, its insights and the month's
report take them into account: a waist going down while weight holds says something the scales don't. It's health data:
kept off cloud models when SIRISAI_HEALTH_PRIVATE is on. Guidance, never a diagnosis, and it doesn't change readiness."""

from __future__ import annotations

from datetime import date, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

# As SirisOS names them (app/gym/store.py BODY_PARTS there): what it's called, and its unit.
PARTS: dict[str, tuple[str, str]] = {
    "weight": ("weight", "kg"), "body_fat": ("body fat", "%"), "neck": ("neck", "cm"), "chest": ("chest", "cm"), "waist": ("waist", "cm"),
    "hips": ("hips", "cm"), "arm": ("arm", "cm"), "left_arm": ("left arm", "cm"), "right_arm": ("right arm", "cm"), "thigh": ("thigh", "cm"),
    "left_thigh": ("left thigh", "cm"), "right_thigh": ("right thigh", "cm"), "calf": ("calf", "cm"), "left_calf": ("left calf", "cm"),
    "right_calf": ("right calf", "cm"),
}
CHANGE_DAYS = 28     # a change is against the last one at least this long before, else the first there is
STALE_DAYS = 60      # older than this isn't news: only answered when asked
WAIST_CM = 1.0       # smaller than this is the tape, not you
WEIGHT_STEADY_KG = 0.7
SIDE_CM = 1.0


def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 400 else None


def _day(v: Any) -> str | None:
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        return None


def readings(summary: dict[str, Any] | None) -> dict[str, list[tuple[str, float]]]:
    """Each measurement's (day, value), oldest first, from what SirisOS last sent."""
    s = summary or {}
    found: dict[str, dict[str, float]] = {}
    sent = (s.get("body") or {}).get("parts") if isinstance(s.get("body"), dict) else None
    if isinstance(sent, dict):
        rows = [(part, p.get("date"), p.get("value")) for part, points in sent.items() for p in points or [] if isinstance(p, dict)]
    else:
        rows = [(part, m.get("date"), v) for m in s.get("measurements") or [] if isinstance(m, dict) for part, v in m.items()]
    for part, day, value in rows:
        if part in PARTS and (d := _day(day)) and (v := _number(value)) is not None:
            found.setdefault(part, {})[d] = v
    return {part: sorted(found[part].items()) for part in PARTS if part in found}


def _ago(on: date, day: str) -> int:
    return (on - date.fromisoformat(day)).days


def _change(points: list[tuple[str, float]]) -> dict[str, Any] | None:
    if len(points) < 2:
        return None
    day, value = points[-1]
    since = (date.fromisoformat(day) - timedelta(days=CHANGE_DAYS)).isoformat()
    was_day, was = next((p for p in reversed(points[:-1]) if p[0] <= since), points[0])
    return {"by": round(value - was, 1), "since": was_day}


def _goal(goal: Any, points: list[tuple[str, float]]) -> dict[str, Any] | None:
    if not isinstance(goal, dict) or (target := _number(goal.get("target"))) is None:
        return None
    out: dict[str, Any] = {"target": target, "set": _day(goal.get("set"))}
    if points:
        now = points[-1][1]
        start = next((v for d, v in reversed(points) if out["set"] and d <= out["set"]), points[0][1])
        out["to_go"] = round(target - now, 1)
        out["reached"] = now >= target if target > start else now <= target if target < start else now == target
    return out


def build(summary: dict[str, Any] | None, on: date) -> dict[str, Any] | None:
    """Each measurement at its latest, how it's changed, its goal, and arms, thighs or calves that differ side to side.
    None when nothing's been measured and there are no goals."""
    found = {part: kept for part, points in readings(summary).items() if (kept := [p for p in points if p[0] <= on.isoformat()])}
    sent = (summary or {}).get("body")
    goals = sent.get("goals") if isinstance(sent, dict) and isinstance(sent.get("goals"), dict) else {}
    parts = []
    for part, (label, unit) in PARTS.items():
        points = found.get(part) or []
        goal = _goal(goals.get(part), points)
        if points or goal:
            parts.append({"part": part, "label": label, "unit": unit, "value": points[-1][1] if points else None, "date": points[-1][0] if points else None,
                          "change": _change(points), "goal": goal})
    if not parts:
        return None
    sides = []
    for one in ("arm", "thigh", "calf"):
        left, right = dict(found.get(f"left_{one}") or []), dict(found.get(f"right_{one}") or [])
        if both := sorted(set(left) & set(right)):  # measured the same day, or it's two different months
            gap = round(right[both[-1]] - left[both[-1]], 1)
            if abs(gap) >= SIDE_CM:
                sides.append({"part": one, "bigger": "right" if gap > 0 else "left", "by": abs(gap), "date": both[-1]})
    days = [p["date"] for p in parts if p["date"]]
    return {"parts": parts, "sides": sides, "measured": max(days) if days else None}


def _part_text(p: dict[str, Any]) -> str:
    said = p["label"][0].upper() + p["label"][1:]
    said += f" {p['value']:g} {p['unit']} on {p['date']}" if p["value"] is not None else ": not measured yet"
    if (c := p["change"]) and c["by"]:
        said += f" ({c['by']:+g} since {c['since']})"
    if g := p["goal"]:
        said += f", goal {g['target']:g} {p['unit']}" + (" (reached)" if g.get("reached") else f" ({abs(g['to_go']):g} to go)" if g.get("to_go") else "")
    return said


def text(built: dict[str, Any] | None, part: str | None = None) -> str:
    if not built:
        return "No body measurements yet. They come from the Body tab in My SETSTRA, or Measure on SirisOS's SETSTRA page."
    parts = built["parts"]
    if part:
        want = part.lower().replace("_", " ").replace("thighs", "thigh").replace("calves", "calf").strip()
        want = want[:-1] if want.endswith("s") and want != "hips" else want
        # "arm" is both of them; "left arm" is that one.
        parts = [p for p in parts if want == p["label"] or want == p["label"].split()[-1]] or [p for p in parts if want in p["label"]]
        if not parts:
            return f"No {want} measurement yet. There's {', '.join(p['label'] for p in built['parts'])}."
    said = ". ".join(_part_text(p) for p in parts) + "."
    for s in built["sides"]:
        if any(p["label"].endswith(s["part"]) for p in parts):
            said += f" The {s['bigger']} {s['part']} is {s['by']:g} cm bigger."
    return said


def latest(siris: "SirisAI", on: date) -> dict[str, Any] | None:
    from app.health import gym

    return build(gym.latest(siris), on)


def _weight_near(weights: list[tuple[str, float]], day: str) -> float | None:
    near = [v for d, v in weights if abs(_ago(date.fromisoformat(day), d)) <= 4]
    return mean(near) if near else None


def findings(siris: "SirisAI", on: date) -> list[dict[str, Any]]:
    """What the tape says that the scales don't, as an insight. Nothing from an old measurement or a small change."""
    from app.health import gym

    summary = gym.latest(siris)
    points = [p for p in readings(summary).get("waist") or [] if p[0] <= on.isoformat()]
    change = _change(points)
    if not change or _ago(on, points[-1][0]) > STALE_DAYS or abs(change["by"]) < WAIST_CM:
        return []
    by, since, until = change["by"], change["since"], points[-1][0]
    weights = siris.health.series("weight_kg", (date.fromisoformat(since) - timedelta(days=4)).isoformat()) or readings(summary).get("weight") or []
    was, now = _weight_near(weights, since), _weight_near(weights, until)
    said = f"Your waist is {'down' if by < 0 else 'up'} {abs(by):g} cm since {since}"
    if was is None or now is None:
        said += "."
    elif abs(now - was) < WEIGHT_STEADY_KG:
        said += (" while your weight has held steady, which usually means less fat and more muscle." if by < 0
                 else " while your weight has held steady. One measurement can be off, so measure again before reading much into it.")
    else:
        said += f", with your weight {'down' if now < was else 'up'} {abs(now - was):.1f} kg."
    return [{"factor": "body:waist", "kind": "trend", "good": by < 0, "size": abs(by) / points[-1][1], "text": said}]


def overview_line(built: dict[str, Any] | None, on: date) -> str | None:
    """For the health overview in chat and by voice: the waist, or else what was measured last, while it's recent."""
    recent = [p for p in (built or {}).get("parts") or [] if p["date"] and p["part"] != "weight" and _ago(on, p["date"]) <= STALE_DAYS]
    if not recent:
        return None
    return _part_text(next((p for p in recent if p["part"] == "waist"), max(recent, key=lambda p: p["date"]))) + "."


def month_line(summary: dict[str, Any] | None, first: date, last: date) -> str | None:
    """The month's report: each measurement taken in it, at its latest."""
    got = []
    for part, points in readings(summary).items():
        inside = [v for d, v in points if first.isoformat() <= d <= last.isoformat()]
        if inside and part != "weight":  # weight has its own line, from Apple Health
            got.append(f"{PARTS[part][0]} {inside[-1]:g} {PARTS[part][1]}")
    return "- Measured " + ", ".join(got) if got else None
