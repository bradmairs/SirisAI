"""Effort in the gym, set by set (4.28).

SirisGym (SirisOS 6.96+) records the time each set is ticked done, and sends
the session here when it's saved: each set's exercise, weight, reps, RPE and
time. The Apple Watch workout started with it (a Shortcut can start it as the
workout starts) comes in through Health Auto Export's Workouts automation
with its heart rate over time (turn on heart-rate data there).

The two are linked by time: the Watch workout that overlaps the session most
(from 20 minutes before it starts to 5 minutes after it ends). Each set is
then aligned with the heart rate around it:

- **the set**: from its estimated start (about 4 s a rep, at least 20 s, or
  its seconds for a timed set, never before the previous set ended) to 20 s
  after it was ticked, when heart rate peaks;
- **the rest after it**: to the next set's start, and how far heart rate came
  back down during it (recovery: the peak less the lowest point, in bpm).

Per set: average and peak heart rate and the peak as a share of your maximum
heart rate (the one strain uses). Per exercise: those across its working
sets, an **effort** score 0-10 (4.28: from where the peaks sit in that
exercise's own range of peaks over your past workouts, or against your maximum
until it has three; blended with your RPE where you gave one), the best estimated 1RM that session
(**strength**), and recovery. Per session: average and peak heart rate,
energy, time in each zone, work against rest, the hardest exercise and the
slowest recovery, in words. Health Auto Export's workout heart rate is
usually a point a minute, so a set's figures are the minutes it overlaps:
good for comparing exercises and sessions, rough for a single set.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

from app.core.user_context import get_current_user_id

if TYPE_CHECKING:
    from app.core.siris import SirisAI

KEEP_SERIES = 150
KEEP_SESSIONS = 300
# 4.28: effort against each exercise's own heart-rate range. Not every lift raises heart rate much (a curl never will),
# so against your maximum some always read easy. Each exercise's peak heart rate per session is kept, and effort is
# where this session sits between the lowest and highest seen for it, moving as new highs and lows come in.
HR_HISTORY = 40          # sessions per exercise the range is taken from (the newest)
HR_MIN_SESSIONS = 3      # earlier sessions needed before the range is trusted
HR_MIN_SPREAD = 8.0      # bpm between its lowest and highest; less, and the range says nothing
HR_BACKFILL = 60         # sessions looked back over once, to start the ranges
EFFORT_METHOD = 2        # 4.39: SirisOS asks again about workouts scored the old way


def _aware(text: Any) -> datetime | None:
    s = str(text or "").strip().replace("T", " ").replace("Z", "+0000")
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S.%f%z", "%Y-%m-%d %H:%M %z"):
        try:
            return datetime.strptime(s.replace("+00:00", "+0000"), fmt)
        except ValueError:
            continue
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _key(kind: str) -> str:
    return f"{kind}:{get_current_user_id()}"


def keep_series(siris: "SirisAI", series: list[dict[str, Any]]) -> int:
    if not series:
        return 0
    kept = dict(siris.state.get(_key("workout_series")) or {})
    for s in series:
        kept[s["start"]] = s
    for k in sorted(kept, key=lambda k: str(_aware(k) or k))[:-KEEP_SERIES]:
        kept.pop(k)
    siris.state.set(_key("workout_series"), kept)
    return len(series)


KEEP_SAMPLE_DAYS = 10
MAX_SAMPLES_A_DAY = 20_000


def keep_samples(siris: "SirisAI", samples: list[list[Any]]) -> int:
    """Each heart-rate reading from the Health Metrics automation (4.39), when it's
    sent without aggregating: the Watch reads every few seconds during a workout,
    far finer than the workout's minute-by-minute heart rate. The last ten days."""
    if not samples:
        return 0
    kept = dict(siris.state.get(_key("hr_samples")) or {})
    for p in samples:
        t = _aware(p[0])
        if t is None:
            continue
        day = t.astimezone(UTC).date().isoformat()
        kept.setdefault(day, {})[t.astimezone(UTC).isoformat()] = [p[1], p[2]]
    for day in sorted(kept)[:-KEEP_SAMPLE_DAYS]:
        kept.pop(day)
    for day, pts in kept.items():
        if len(pts) > MAX_SAMPLES_A_DAY:
            kept[day] = dict(sorted(pts.items())[-MAX_SAMPLES_A_DAY:])
    siris.state.set(_key("hr_samples"), kept)
    return len(samples)


def samples_between(siris: "SirisAI", a: datetime, b: datetime) -> list[list[Any]]:
    kept = siris.state.get(_key("hr_samples")) or {}
    out = []
    d = a.astimezone(UTC).date()
    while d <= b.astimezone(UTC).date():
        for t, (avg, top) in (kept.get(d.isoformat()) or {}).items():
            if (when := _aware(t)) is not None and a <= when <= b:
                out.append([t, avg, top])
        d += timedelta(days=1)
    return sorted(out, key=lambda p: str(_aware(p[0])))


def _step(points: list[Any]) -> float:
    ts = [t for p in points if (t := _aware(p[0])) is not None]
    gaps = sorted((ts[i + 1] - ts[i]).total_seconds() for i in range(len(ts) - 1))
    return gaps[len(gaps) // 2] if gaps else 60.0


def _history(siris: "SirisAI") -> dict[str, Any]:
    return dict(siris.state.get(_key("gym_hr_history")) or {})


def _record(siris: "SirisAI", session_id: str, started: str | None, peaks: dict[str, float], hard: set[str] | None = None) -> None:
    """Keep this session's average set peak for each exercise (once per session, so analysing again changes nothing).
    4.39: a third value, the peak again, when the sets were rated hard (RPE 9+, or 1 or no reps left): a known maximum."""
    if not peaks:
        return
    doc = _history(siris)
    ex = dict(doc.get("exercises") or {})
    for key, peak in peaks.items():
        rows = dict(ex.get(key) or {})
        rows[session_id] = [started or "", round(peak, 1), round(peak, 1) if hard and key in hard else None]
        ex[key] = dict(sorted(rows.items(), key=lambda kv: kv[1][0])[-HR_HISTORY * 2:])
    doc["exercises"] = ex
    siris.state.set(_key("gym_hr_history"), doc)


def _backfill(siris: "SirisAI") -> None:
    """Once: the ranges start from the workouts already here, not from nothing."""
    doc = _history(siris)
    if doc.get("built"):
        return
    doc["built"] = True
    siris.state.set(_key("gym_hr_history"), doc)
    kept = siris.state.get(_key("gym_sessions")) or {}
    for sid in sorted(kept, key=lambda k: str(kept[k].get("started_at")))[-HR_BACKFILL:]:
        try:
            a = analyse(siris, str(sid), personal=False)
        except Exception:  # noqa: BLE001 - one odd workout doesn't stop the rest
            continue
        if a.get("linked"):
            _record(siris, str(sid), kept[sid].get("started_at"),
                    {e["id"]: e["peak_mean"] for e in a.get("exercises") or [] if e.get("id") and e.get("peak_mean")})


# 4.39: effort against what each exercise usually gets your heart rate to, not against your maximum. A shoulder raise
# that peaks at 130 bpm can be everything you've got; against a 190 maximum it read 4.7/10.
USUAL_TOP_PCT = 0.8       # an exercise's usual top: the 80th percentile of its set peaks so far
BELOW_TOP_BPM = 30.0      # this far under the usual top reads 0 (a warm-up, or walking about)
MIN_EARLIER = 2           # earlier sessions needed before an exercise's own top is used
RATED_HARD = 9.0          # a set rated this hard (RPE, or 10 minus reps left) is a known maximum effort
# Before an exercise has its own history: the share of your maximum a hard set usually reaches, by how much muscle it
# uses. Legs and full-body lifts raise heart rate most; small single-joint lifts least.
SIZE = (
    (0.86, ("squat", "deadlift", "leg press", "lunge", "split squat", "hip thrust", "thruster", "clean", "snatch", "step up", "step-up",
            "sled", "burpee", "kettlebell swing", "rdl", "romanian", "good morning", "hack squat")),
    (0.66, ("curl", "lateral raise", "front raise", "rear delt", "reverse fly", "fly", "flye", "extension", "pushdown", "kickback",
            "shrug", "calf", "face pull", "wrist", "crunch", "plank", "ab ", "abs", "leg raise", "pec deck", "skull")),
)
MIDDLE = 0.76             # presses, rows, pull-ups and the rest


def expected_share(name: str) -> float:
    low = f" {name.lower()} "
    for share, words in SIZE:
        if any(w in low for w in words):
            return share
    return MIDDLE


def _pct(values: list[float], q: float) -> float:
    v = sorted(values)
    i = (len(v) - 1) * q
    lo, hi = int(i), min(int(i) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def scale(peak: float, top: float, highest: float | None = None) -> float:
    """0-10: the usual top reads 9; above it, up to 10 at the highest seen (or 5 bpm over); BELOW_TOP_BPM under it, 0."""
    if peak >= top:
        room = max(5.0, (highest or top) - top)
        return round(min(10.0, 9 + (peak - top) / room), 1)
    return round(max(0.0, 9 * (peak - (top - BELOW_TOP_BPM)) / BELOW_TOP_BPM), 1)


def usual_top(earlier: list[float], hard: list[float] | None = None) -> tuple[float, str] | None:
    """The peak an exercise usually reaches when you work hard: from sets you rated hard when there are some, else the
    80th percentile of its sessions. None until MIN_EARLIER sessions."""
    if hard:
        return round(sum(hard[-5:]) / len(hard[-5:]), 1), "rated"
    if len(earlier) < MIN_EARLIER:
        return None
    return round(_pct(earlier, USUAL_TOP_PCT), 1), "personal"


def personal_effort(earlier: list[float], peak: float, hard: list[float] | None = None) -> tuple[float, float, float] | None:
    """(effort 0-10, usual top, highest seen) against this exercise's own usual top; None until it has one."""
    found = usual_top(earlier, hard)
    if found is None:
        return None
    top = found[0]
    return scale(peak, top, max([*earlier, *(hard or []), peak])), top, max([*earlier, *(hard or []), peak])


def keep_session(siris: "SirisAI", session: dict[str, Any]) -> None:
    kept = dict(siris.state.get(_key("gym_sessions")) or {})
    kept[str(session["id"])] = session
    for k in sorted(kept, key=lambda k: str(kept[k].get("started_at")))[:-KEEP_SESSIONS]:
        kept.pop(k)
    siris.state.set(_key("gym_sessions"), kept)


def _e1rm(weight: Any, reps: Any) -> float | None:
    try:
        w, r = float(weight or 0), int(reps or 0)
    except (TypeError, ValueError):
        return None
    if not w or not r or r > 12:
        return None
    return round(w if r == 1 else w * (1 + r / 30), 1)


def _band(share: float) -> int:
    return 0 if share < 0.5 else min(5, 1 + int((share - 0.5) * 10))


def link(siris: "SirisAI", session: dict[str, Any]) -> dict[str, Any] | None:
    a, b = _aware(session.get("started_at")), _aware(session.get("ended_at"))
    if a is None:
        return None
    b = b or a + timedelta(minutes=60)
    best, overlap = None, 0.0
    for s in (siris.state.get(_key("workout_series")) or {}).values():
        sa = _aware(s.get("start"))
        se = _aware(s.get("end")) or (sa + timedelta(minutes=60) if sa else None)
        if sa is None or se is None:
            continue
        lo, hi = max(sa, a - timedelta(minutes=20)), min(se, b + timedelta(minutes=5))
        o = (hi - lo).total_seconds()
        if o > overlap:
            best, overlap = s, o
    return best


def analyse(siris: "SirisAI", session_id: str, personal: bool = True) -> dict[str, Any]:
    from app.health import gym_coach, strain

    session = (siris.state.get(_key("gym_sessions")) or {}).get(session_id)
    if not session:
        return {"linked": False, "why": "SirisAI hasn't had this workout from SirisGym yet (it's sent when the workout is saved)."}
    watch = link(siris, session)
    a = _aware(session.get("started_at"))
    b = _aware(session.get("ended_at")) or (a + timedelta(minutes=90) if a else None)
    fine = samples_between(siris, a - timedelta(minutes=5), b + timedelta(minutes=5)) if a and b else []
    # 4.39: each reading from the Health Metrics automation, when it's finer than the workout's minute-by-minute heart rate.
    if len(fine) >= 10 and (not watch or _step(fine) < 0.8 * _step(watch.get("hr") or [])):
        watch = {**(watch or {"name": "Heart rate", "start": session.get("started_at"), "end": session.get("ended_at"), "kcal": []}),
                 "hr": fine, "readings": True}
    if not watch:
        return {"linked": False, "why": "No Apple Watch workout overlaps it yet. Start one with the workout (a Shortcut can do it), and make sure Health "
                                        "Auto Export's Workouts automation sends heart-rate data; it links when that arrives."}
    hr = [(t, avg, top) for p in watch["hr"] if (t := _aware(p[0])) is not None for avg, top in [(float(p[1]), float(p[2]))]]
    if not hr:
        return {"linked": False, "why": "The Watch workout has no heart-rate samples."}
    hr.sort(key=lambda x: x[0])
    gaps = [(hr[i + 1][0] - hr[i][0]).total_seconds() for i in range(len(hr) - 1)]
    step = sorted(gaps)[len(gaps) // 2] if gaps else 60.0
    hr_max = strain.max_hr(siris, siris.health.workouts((datetime.now(UTC) - timedelta(days=180)).date().isoformat()))
    start = _aware(session.get("started_at"))
    done = sorted(((s, t) for s in session.get("sets") or [] if (t := _aware(s.get("at")))), key=lambda x: x[1])

    def window(lo: datetime, hi: datetime) -> list[tuple[datetime, float, float]]:
        return [p for p in hr if p[0] + timedelta(seconds=step) > lo and p[0] <= hi]

    sets_out = []
    prev_end = start
    for i, (s, t) in enumerate(done):
        dur = float(s.get("seconds") or 0) or max(20.0, 4.0 * float(s.get("reps") or 0))
        s_start = max(t - timedelta(seconds=dur), prev_end or t - timedelta(seconds=dur))
        s_end = t + timedelta(seconds=20)
        w = window(s_start, s_end) or window(t - timedelta(seconds=step), t + timedelta(seconds=step))
        nxt = done[i + 1][1] - timedelta(seconds=max(20.0, 4.0 * float(done[i + 1][0].get("reps") or 0))) if i + 1 < len(done) else None
        rest = window(s_end, nxt) if nxt and nxt > s_end else []
        peak = max((p[2] for p in w), default=None)
        # Settled: heart rate halfway back from the set's peak to where it was as the set began (7.1 in SirisOS learns the rest from it).
        before = [p for p in hr if s_start - timedelta(seconds=max(90.0, step)) <= p[0] <= s_start]
        base = min((p[1] for p in before), default=None) if before else (w[0][1] if w else None)
        settle = None
        unsettled = False
        if peak and base is not None and peak > base:
            target = base + (peak - base) / 2
            after = [p for p in hr if p[0] >= t and (nxt is None or p[0] <= nxt)]
            hit = next((p for p in after if p[1] <= target), None)
            if hit:
                settle = max(0, round((hit[0] - t).total_seconds()))
            elif nxt is not None:
                unsettled = True
        entry = {"id": s.get("exercise"), "exercise": s.get("name") or s.get("exercise"), "set": s.get("set"), "type": s.get("type", "normal"), "weight": s.get("weight"),
                 "reps": s.get("reps"), "rpe": s.get("rpe") or (10 - float(s["rir"]) if s.get("rir") is not None else None), "at": t.isoformat(), "avg_hr": round(mean(p[1] for p in w)) if w else None,
                 "peak_hr": round(peak) if peak else None, "peak_share": round(peak / hr_max, 2) if peak else None,
                 "recovery_bpm": round(peak - min(p[1] for p in rest)) if peak and rest else None,
                 "rest_s": round((nxt - s_end).total_seconds()) if nxt and nxt > s_end else None,
                 "settle_s": settle, "unsettled": unsettled}
        sets_out.append(entry)
        prev_end = t
    exercises: dict[str, dict[str, Any]] = {}
    for x in sets_out:
        if x["type"] == "warmup":
            continue
        e = exercises.setdefault(x["exercise"], {"id": x["id"], "exercise": x["exercise"], "sets": 0, "peaks": [], "avgs": [], "rpes": [], "rec": [],
                                                 "settle": [], "e1rm": None})
        if x["settle_s"] is not None:
            e["settle"].append(x["settle_s"])
        elif x["unsettled"] and x["rest_s"]:
            e["settle"].append(x["rest_s"] + 30)  # still up when the next set began: needed longer than it got
        e["sets"] += 1
        if x["peak_hr"]:
            e["peaks"].append(x["peak_hr"])
        if x["avg_hr"]:
            e["avgs"].append(x["avg_hr"])
        if x["rpe"]:
            e["rpes"].append(float(x["rpe"]))
        if x["recovery_bpm"] is not None:
            e["rec"].append(x["recovery_bpm"])
        if (v := _e1rm(x["weight"], x["reps"])) and (e["e1rm"] is None or v > e["e1rm"]):
            e["e1rm"] = v
    ex_out = []
    ranges: dict[str, Any] = {}
    if personal:
        _backfill(siris)
        ranges = _history(siris).get("exercises") or {}
    for e in exercises.values():
        peak = mean(e["peaks"]) if e["peaks"] else None
        # 4.39: against what this exercise usually gets your heart rate to (its own usual top), or, until it has two
        # sessions, against what a hard set of that size of exercise usually reaches (expected_share of your maximum).
        top = round(expected_share(e["exercise"] or "") * hr_max, 1)
        hr_effort = scale(peak, top) if peak else None
        basis, low, high, seen = "expected", None, None, 0
        rpe = mean(e["rpes"]) if e["rpes"] else None
        if personal and peak and e["id"]:
            rows = sorted(((sid, v) for sid, v in (ranges.get(e["id"]) or {}).items() if sid != session_id), key=lambda kv: kv[1][0])
            earlier = [v[1] for _, v in rows][-HR_HISTORY:]
            hard = [v[2] for _, v in rows if len(v) > 2 and v[2]][-HR_HISTORY:]
            seen = len(earlier)
            mine = personal_effort(earlier, peak, hard)
            if mine:
                hr_effort, top, high = mine
                low = min([*earlier, peak])
                basis = "rated" if hard else "personal"
        e["hard"] = bool(rpe is not None and rpe >= RATED_HARD)
        effort = round(mean([v for v in (hr_effort, rpe) if v is not None]), 1) if (hr_effort is not None or rpe is not None) else None
        # 4.62: the effort SETSTRA worked out (heart rate, weight and how it felt, against the exercise's own history),
        # sent by SirisOS with the workout: reported as it is, so SETSTRA, SirisOS and SirisAI give the same number.
        given = (session.get("effort") or {}).get(e["id"] or "") if isinstance(session.get("effort"), dict) else None
        if isinstance(given, dict) and isinstance(given.get("effort"), (int, float)):
            effort = round(float(given["effort"]), 1)
            basis = "setstra"
            if isinstance(given.get("usual_top"), (int, float)):
                top = float(given["usual_top"])
        ex_out.append({"id": e["id"], "exercise": e["exercise"], "sets": e["sets"], "peak_mean": round(peak, 1) if peak else None,
                       "effort_basis": basis, "hr_low": round(low) if low is not None else None, "hr_high": round(high) if high is not None else None,
                       "usual_top": round(top) if top else None, "rated_hard": e.get("hard", False), "method": EFFORT_METHOD,
                       "hr_sessions": seen,
                       "settle_s": round(sorted(e["settle"])[len(e["settle"]) // 2]) if e["settle"] else None, "avg_hr": round(mean(e["avgs"])) if e["avgs"] else None,
                       "peak_hr": round(max(e["peaks"])) if e["peaks"] else None, "peak_share": round(peak / hr_max, 2) if peak else None,
                       "effort": effort, "rpe": round(rpe, 1) if rpe else None, "recovery_bpm": round(mean(e["rec"])) if e["rec"] else None,
                       "e1rm": e["e1rm"]})
    if personal:
        _record(siris, session_id, session.get("started_at"), {e["id"]: e["peak_mean"] for e in ex_out if e["id"] and e["peak_mean"]},
                {e["id"] for e in ex_out if e.get("rated_hard")})
    in_session = [p for p in hr if start is None or p[0] >= start - timedelta(minutes=2)]
    zones = [0] * 6
    for p in in_session:
        zones[_band(p[1] / hr_max)] += step / 60
    work = [x["avg_hr"] for x in sets_out if x["avg_hr"] and x["type"] != "warmup"]
    kcal = sum(float(k[1]) for k in watch.get("kcal") or [])
    hardest = max((e for e in ex_out if e["effort"] is not None), key=lambda e: e["effort"], default=None)
    slowest = min((e for e in ex_out if e["recovery_bpm"] is not None), key=lambda e: e["recovery_bpm"], default=None)
    parts = []
    if in_session:
        parts.append(f"Heart rate averaged {round(mean(p[1] for p in in_session))} bpm, peaking at {round(max(p[2] for p in in_session))} "
                     f"({round(max(p[2] for p in in_session) / hr_max * 100)}% of your max).")
    if hardest:
        parts.append(f"Hardest: {hardest['exercise']}, effort {hardest['effort']:g}/10 with peaks of {hardest['peak_hr']} bpm.")
    easiest = min((e for e in ex_out if e["effort"] is not None), key=lambda e: e["effort"], default=None)
    if easiest and hardest and easiest is not hardest:
        parts.append(f"Easiest: {easiest['exercise']} ({easiest['effort']:g}/10).")
    if slowest and len(ex_out) > 1:
        parts.append(f"Slowest to recover: {slowest['exercise']} (heart rate dropped {slowest['recovery_bpm']} bpm by the next set).")
    if step >= 50:
        parts.append("The Watch sent heart rate a minute at a time, so each set's figures cover the minutes around it. "
                     "For set-by-set figures, send each heart-rate reading from Health Auto Export's Health Metrics automation.")
    return {"linked": True, "watch": {"name": watch.get("name"), "start": watch.get("start"), "end": watch.get("end"),
                                      "source": "readings" if watch.get("readings") else "workout"},
            "max_hr": hr_max, "resolution_s": round(step), "avg_hr": round(mean(p[1] for p in in_session)) if in_session else None,
            "peak_hr": round(max(p[2] for p in in_session)) if in_session else None, "kj": round(kcal * 4.184) if kcal else None,
            "zones_min": [round(z, 1) for z in zones], "work_avg_hr": round(mean(work)) if work else None,
            "exercises": ex_out, "sets": sets_out, "timeline": [[p[0].isoformat(), p[1], p[2]] for p in in_session],
            "text": " ".join(parts), "advice": gym_coach.session_advice(sets_out, ex_out)}


def latest_text(siris: "SirisAI") -> str | None:
    kept = siris.state.get(_key("gym_sessions")) or {}
    if not kept:
        return None
    last = max(kept.values(), key=lambda s: str(s.get("started_at")))
    a = analyse(siris, str(last["id"]))
    return f"Last workout ({last.get('title')}): {a['text']}" if a.get("linked") and a.get("text") else None
