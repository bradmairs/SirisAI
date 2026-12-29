"""Health tools (app/health/): the summary and the full overview (readiness,
sleep, load, vitals, weight), what sleep goes with, tonight's bedtime, quick
logs by voice ("log 500 ml water", "took my vitamins", "headache since
lunch"), meal estimates, and goals tied to a health number."""

from typing import TYPE_CHECKING, Any

from datetime import timedelta

import httpx

from app.core import clock
from app.health import insights, overview
from app.health.service import summary
from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class HealthSummaryTool(Tool):
    name = "health_summary"
    description = (
        "The user's recent health data from their phone -- sleep, steps, resting heart rate, HRV, activity, weight -- "
        "with the latest day compared to their own usual. For 'how did I sleep', 'am I moving enough this week'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        return summary(self._siris.health, clock.now_local(self._siris.settings.timezone).date())


class _HealthTool(Tool):
    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def _today(self) -> str:
        return clock.now_local(self._siris.settings.timezone).date().isoformat()


class HealthOverviewTool(_HealthTool):
    name = "health_overview"
    description = (
        "Today's readiness (0-100: primed, steady or recover, with advice), last night's sleep (hours, score, stages, "
        "debt), training load, vitals out of their usual range, the weight trend, body measurements, and whether the body seems to be "
        "fighting something off. For 'how ready am I', 'should I train hard today', 'how did I sleep', 'am I getting sick'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        built = overview.build(self._siris)
        return {"text": overview.text(built), "readiness": built["readiness"], "sleep": {k: v for k, v in built["sleep"].items() if k != "nights"},
                "load": built["activity"]["load"], "steps_today": built["activity"].get("steps"), "vitals_out_of_range": [v for v in built["vitals"] if v["state"] != "normal"],
                "weight": {k: v for k, v in (built["weight"] or {}).items() if k != "series"} or None, "getting_sick": built["getting_sick"],
                "body": built.get("body"), "workouts_recent": built["activity"]["workouts"][:5]}


class HealthMeasurementsTool(_HealthTool):
    name = "health_measurements"
    description = (
        "The user's body measurements from My SETSTRA and SirisOS: waist, chest, hips, neck, left and right arms, thighs and "
        "calves, body fat and weight, each with its latest value, how it has changed, any goal and how far to go. For 'what's my waist', "
        "'are my arms growing', 'how close am I to my waist goal', 'is my left arm smaller'. Pass part for one of them."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"part": {"type": "string", "description": "One measurement, e.g. waist, arms, left thigh"}}, "required": []}

    def run(self, part: str | None = None, **kwargs: Any) -> Any:
        from app.health import body, gym

        summary, on = gym.latest(self._siris), overview.today(self._siris)
        built = body.build(summary, on)
        return {"text": body.text(built, part), "measurements": built, "insights": [f["text"] for f in body.findings(self._siris, on)],
                "as_of": (summary or {}).get("received_at")}


class HealthInsightsTool(_HealthTool):
    name = "health_insights"
    description = (
        "What the user's sleep goes with, from their own nights: late meetings, late workouts, caffeine, alcohol, a warm "
        "bedroom, late TV. For 'why am I sleeping badly', 'what affects my sleep'. Also tonight's suggested bedtime."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        found = insights.compute(self._siris)
        plan = insights.bedtime(self._siris)
        text = " ".join(f["text"] for f in found) or "Nothing stands out yet: it needs a few weeks of nights with and without each thing."
        return {"text": text + (" " + plan["text"] if plan else ""), "insights": found, "bedtime": plan}


LOG_KINDS = {
    "water": ("water_ml", "ml"), "caffeine": ("caffeine_mg", "mg"), "alcohol": ("alcohol_drinks", "drinks"),
    "mood": ("mood", "1-5"), "energy": ("energy_level", "1-5"), "weight": ("weight_kg", "kg"),
}
NOTE_KINDS = ("symptom", "supplement", "medication", "feeling", "note")


def _said_back(kind: str, amount: float, total: float) -> str:
    """What was logged, with the day's total (4.100.0)."""
    def ml(n: float) -> str:
        return f"{n / 1000:.2f}".rstrip("0").rstrip(".") + " L" if n >= 1000 else f"{n:g} ml"

    if amount < 0:
        return "Okay, I've taken that back."
    more = total > amount
    if kind == "water":
        return f"Logged {ml(amount)} of water" + (f", {ml(total)} today." if more else ".")
    if kind == "caffeine":
        return f"Logged {amount:g} mg of caffeine" + (f", {total:g} mg today." if more else ".")
    if kind == "alcohol":
        return f"Logged {amount:g} drink{'' if amount == 1 else 's'}" + (f", {total:g} today." if more else ".")
    return f"Logged {amount:g} kg." if kind == "weight" else f"Logged your {kind} as {amount:g} out of 5."


class HealthLogTool(_HealthTool):
    name = "health_log"
    description = (
        "Log something health-related the user just said: water ('500 ml of water'), caffeine ('a coffee' = 80 mg), "
        "alcohol (drinks), mood or energy (1-5), weight (kg), or a note: a symptom ('headache since lunch'), a supplement or "
        "medication taken ('took my vitamins'), or how they feel. Amounts add up over the day."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": [*LOG_KINDS, *NOTE_KINDS]},
            "amount": {"type": "number", "description": "For water (ml), caffeine (mg), alcohol (drinks), mood or energy (1-5). Less than 0 takes some back."},
            "text": {"type": "string", "description": "For a symptom, supplement, medication, feeling or note: in the user's words."},
        },
        "required": ["kind"],
    }

    def run(self, kind: str = "", amount: float | None = None, text: str = "", **kwargs: Any) -> Any:
        day = self._today()
        if kind in LOG_KINDS:
            if amount is None:
                raise ValueError(f"How much? ({LOG_KINDS[kind][1]})")
            metric, unit = LOG_KINDS[kind]
            current = dict(self._siris.health.series(metric, day)).get(day, 0.0)
            if kind == "weight" and not 30 <= float(amount) <= 300:
                raise ValueError(f"{amount:g} kg doesn't look right. Tell me your weight in kilograms.")
            value = float(amount) if kind in ("mood", "energy", "weight") else max(0.0, current + float(amount))
            record = {metric: value}
            if kind == "alcohol":  # 4.86.0: before 5am it's the evening before's (app/health/logged.py)
                from app.core import clock

                late = dict(self._siris.health.series("alcohol_after_midnight", day)).get(day, 0.0)
                if clock.now_local(self._siris.settings.timezone).hour < 5:
                    late += float(amount)
                record["alcohol_after_midnight"] = min(value, max(0.0, late))
            self._siris.health.record(record, day, source="manual")
            return {"logged": kind, "amount": amount, "unit": unit, "today_total": value, "message": _said_back(kind, float(amount), value)}
        if kind in NOTE_KINDS:
            if not text.strip():
                raise ValueError("What should I note?")
            return {"logged": kind, **self._siris.health.add_note(kind, text.strip(), day), "message": f"Okay, logged: {text.strip()}."}
        raise ValueError(f"kind must be one of {', '.join([*LOG_KINDS, *NOTE_KINDS])}")


class HealthLogMealTool(_HealthTool):
    name = "health_log_meal"
    description = (
        "Log a meal with a rough calorie and protein estimate, e.g. from a photo the user sent (the image description "
        "is in the conversation) or their description. Always a rough estimate: say so."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "What the meal was."},
            "kcal": {"type": "number", "description": "Estimated calories."},
            "protein_g": {"type": "number", "description": "Estimated protein in grams."},
        },
        "required": ["description", "kcal"],
    }

    def run(self, description: str = "", kcal: float = 0, protein_g: float | None = None, **kwargs: Any) -> Any:
        return log_meal(self._siris, description, kcal, protein_g, self._today())


def log_meal(siris: "SirisAI", description: str, kcal: float, protein_g: float | None, day: str) -> dict[str, Any]:
    totals = {}
    for metric, add in (("meal_kcal_estimate", kcal), ("meal_protein_g_estimate", protein_g)):
        if add:
            current = dict(siris.health.series(metric, day)).get(day, 0.0)
            totals[metric] = current + float(add)
    if totals:
        siris.health.record(totals, day, source="manual")
    note = siris.health.add_note("meal", f"{description.strip()[:200]} (about {kcal:,.0f} kcal" + (f", {protein_g:.0f} g protein)" if protein_g else ")"), day)
    return {"logged": "meal", "estimate": True, "kcal": kcal, "protein_g": protein_g, "today_kcal_estimate": totals.get("meal_kcal_estimate"), "note": note}


class HealthSetGoalTool(_HealthTool):
    name = "health_set_goal"
    description = (
        "Set a goal tied to a health number, tracked from the data: 'run 1000 km this year', '150 minutes of exercise a "
        "week until Christmas', '10,000 steps a day in November' (as a total). metric is running_km, walk_run_km, "
        "exercise_minutes, steps, active_energy_kcal or mindful_minutes; target is the total over start..end."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "metric": {"type": "string", "enum": list(insights.GOAL_METRICS)},
            "target": {"type": "number"},
            "start": {"type": "string", "description": "YYYY-MM-DD (default today)."},
            "end": {"type": "string", "description": "YYYY-MM-DD."},
            "title": {"type": "string"},
        },
        "required": ["metric", "target", "end"],
    }

    def run(self, metric: str = "", target: float = 0, start: str = "", end: str = "", title: str = "", **kwargs: Any) -> Any:
        return insights.set_goal(self._siris, metric, float(target), start or self._today(), end, title or None)


class HealthRemoveGoalTool(_HealthTool):
    name = "health_remove_goal"
    description = "Stop tracking one goal tied to a health number (from health_goals' goal_id), e.g. 'drop my running goal'."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"goal_id": {"type": "integer"}}, "required": ["goal_id"]}

    def run(self, goal_id: int = 0, **kwargs: Any) -> Any:
        return insights.remove_goal(self._siris, int(goal_id))


class HealthGoalsTool(_HealthTool):
    name = "health_goals"
    description = "Progress on goals tied to health numbers (distance run this year and so on): done so far, on pace or not."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        return insights.goals_progress(self._siris)


class HealthHistoryTool(_HealthTool):
    name = "health_history"
    description = (
        "The user's health over any stretch of days, against the 30 days before it: sleep, overnight HRV, resting heart rate, "
        "steps, exercise, weight and the rest (average, lowest, highest, change), the morning readiness scores kept for those days, "
        "and the workouts. For questions about the past: 'how did I sleep the week before the deadline', 'was my HRV down in "
        "September', 'how much did I run in the fortnight after the race', 'how has my weight changed this month'. Find the dates first (calendar, notes) when the "
        "question names an event, then pass start and end."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "start": {"type": "string", "description": "First day, YYYY-MM-DD."},
            "end": {"type": "string", "description": "Last day, YYYY-MM-DD (default: start)."},
            "metrics": {"type": "string", "description": "Comma-separated metrics to keep it short (e.g. sleep_hours,hrv_overnight); default: all."},
        },
        "required": ["start"],
    }

    def run(self, start: str = "", end: str = "", metrics: str = "", **kwargs: Any) -> Any:
        from datetime import date as date_type
        from statistics import mean

        from app.core.user_context import get_current_user_id

        first = date_type.fromisoformat(start[:10])
        last = date_type.fromisoformat((end or start)[:10])
        if last < first:
            first, last = last, first
        if (last - first).days > 400:
            raise ValueError("Ask about a year or less at a time.")
        before = first - timedelta(days=30)
        days = self._siris.health.days(before.isoformat(), last.isoformat())
        wanted = {m.strip() for m in metrics.split(",") if m.strip()}
        period: dict[str, list[float]] = {}
        usual: dict[str, list[float]] = {}
        for d, ms in days.items():
            into = period if d >= first.isoformat() else usual
            for k, v in ms.items():
                if not wanted or k in wanted:
                    into.setdefault(k, []).append(float(v))
        out = {}
        for k, vals in sorted(period.items()):
            b = usual.get(k)
            avg = mean(vals)
            out[k] = {"average": round(avg, 1), "lowest": round(min(vals), 1), "highest": round(max(vals), 1), "days": len(vals),
                      "usual_before": round(mean(b), 1) if b and len(b) >= 5 else None,
                      "change_pct": round((avg - mean(b)) / mean(b) * 100, 1) if b and len(b) >= 5 and mean(b) else None}
        from app.health import overview as _overview

        kept = _overview.kept_mornings(self._siris)
        readiness = {d: r["score"] for d, r in sorted(kept.items()) if first.isoformat() <= d <= last.isoformat()}
        workouts = [w for w in self._siris.health.workouts(first.isoformat()) if w["date"] <= last.isoformat()]
        return {"from": first.isoformat(), "to": last.isoformat(), "metrics": out, "readiness_by_day": readiness,
                "workouts": workouts[:30], "note": "usual_before is the 30 days before the period; nothing for days with no data."}


class HealthExplainTool(_HealthTool):
    name = "health_explain"
    description = (
        "Why the user's readiness was low on recent mornings: each morning's score, what pulled the low ones down "
        "(sleep, overnight HRV, resting heart rate), and what the evening before had (a late workout or meeting, "
        "caffeine, alcohol, a warm bedroom, late TV, a hard day). For 'why was my readiness low this week', "
        "'why am I so flat', 'what changed'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"days": {"type": "integer", "description": "How many mornings back (default 7)"}}, "required": []}

    def run(self, days: int = 7, **kwargs: Any) -> Any:
        return insights.explain(self._siris, days=max(2, min(int(days or 7), 30)))


class HealthWeekTool(_HealthTool):
    """4.76.0: SirisOS Health's "Your week, together" card. SirisOS works it out by rules; this only reads it."""

    name = "health_week"
    description = (
        "The user's week put together: recovery, training, sleep, weight and body measurements (waist, arms...) over the last 7 "
        "days against the weeks before, and what stands out across them, like the waist coming down while lifts go up. For "
        "'how's my week looking', 'what are my weekly trends', 'am I losing fat or muscle', 'is my training working', "
        "'how have my measurements changed'."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        from app.sirisos.client import SirisOSError

        client = getattr(self._siris, "_sirisos_client", None)
        if client is None:
            return {"text": "SirisOS isn't connected, so I can't put the week together."}
        try:
            w = client.health_week()
        except (SirisOSError, httpx.HTTPError):
            return {"text": "I couldn't get the week from SirisOS just now. It needs a SirisOS with the Your week, together card."}
        if w.get("guest_mode"):
            return {"text": "Health is hidden in guest mode."}
        # Only the words: they hold every figure, and a small model reads them better than nested numbers.
        return {"text": w.get("text") or "There isn't enough yet to put the week together."}


class GymProgressTool(_HealthTool):
    name = "gym_progress"
    description = (
        "The user's strength training in SETSTRA (SirisOS): each main lift's estimated one-rep max over recent sessions, "
        "this week's sets by muscle against a target, records, whether a deload week is due, and the next routine day "
        "with the weights to lift. For 'how's my bench trending', 'what should I do in the gym today', 'am I training legs "
        "enough', 'did I set any PRs'. Pass exercise for one lift."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"exercise": {"type": "string", "description": "A lift, e.g. bench, squat, deadlift"}}, "required": []}

    def run(self, exercise: str | None = None, **kwargs: Any) -> Any:
        from app.health import gym

        s = gym.latest(self._siris)
        if not s:
            return {"text": "Nothing from SETSTRA yet: it sends a summary after each workout (SirisOS 6.9 or later)."}
        from app.health import gym_effort

        extra = gym_effort.latest_text(self._siris) if not exercise else None
        from app.health import gym_week

        lighter = gym_week.lighter_plan(self._siris) if not exercise else None  # 6.38
        if lighter:
            extra = f"{extra} {lighter['text']}" if extra else lighter["text"]
        return {"text": gym.text(s, exercise) + (f" {extra}" if extra else ""), "lighter": lighter, "as_of": s.get("received_at"), "lifts": s.get("lifts"), "next": s.get("next"),
                "week": s.get("week"), "deload": s.get("deload")}


class GymSessionsTool(_HealthTool):
    name = "gym_sessions"
    description = (
        "The user's SETSTRA workouts themselves: what was done on a day or between days, each exercise with every set "
        "(weight x reps, warm-ups and drop sets, RPE), duration, records, notes and the Watch's effort. For 'what did I do "
        "at the gym on Monday', 'show me my last leg day', 'what did I bench last week', 'how many sets of squats this "
        "month'. day is YYYY-MM-DD, today, yesterday or a weekday; or since/until for a range (default: the last 30 days). "
        "exercise narrows to one lift. For trends, targets and what to lift next use gym_progress instead."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "day": {"type": "string", "description": "One day: YYYY-MM-DD, today, yesterday, or a weekday like monday"},
            "since": {"type": "string", "description": "From this day (YYYY-MM-DD)"},
            "until": {"type": "string", "description": "To this day (YYYY-MM-DD), default today"},
            "exercise": {"type": "string", "description": "Only this exercise, e.g. bench, squat"},
            "session_id": {"type": "string", "description": "One workout by id"},
            "limit": {"type": "integer", "description": "How many workouts in full (1-10, default 5)"},
            "last_time": {"type": "boolean", "description": "With exercise: just the last two sessions' sets, short (mid-workout)"},
        },
        "required": [],
    }

    def run(self, day: str | None = None, since: str | None = None, until: str | None = None, exercise: str | None = None,
            session_id: str | None = None, limit: int = 5, **kwargs: Any) -> Any:
        from app.health import gym_sessions

        if kwargs.get("last_time") and exercise:
            return gym_sessions.last_time(self._siris, exercise)
        if day and (span := _period(self._siris, day)) is not None:   # 4.48: "this week" was an error, not a range
            day, since, until = None, *span
        return gym_sessions.ask(self._siris, day=day, since=since, until=until, exercise=exercise, session_id=session_id, limit=limit)


def _period(siris: Any, text: str) -> tuple[str, str] | None:
    """'this week', 'last week', 'this month', 'last month' as (since, until) dates, or None for anything else."""
    from datetime import timedelta

    from app.core import clock

    t = " ".join(str(text).lower().split())
    today = clock.now_local(siris.settings.timezone).date()
    if t in ("this week", "week", "the week", "past week", "last 7 days"):
        start = today - timedelta(days=today.weekday()) if t in ("this week", "week", "the week") else today - timedelta(days=6)
        return start.isoformat(), today.isoformat()
    if t == "last week":
        end = today - timedelta(days=today.weekday() + 1)
        return (end - timedelta(days=6)).isoformat(), end.isoformat()
    if t in ("this month", "month", "the month"):
        return today.replace(day=1).isoformat(), today.isoformat()
    if t == "last month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1).isoformat(), end.isoformat()
    return None


class GymCompareTool(_HealthTool):
    """6.38: one workout against the last one like it, and lifts that have stalled."""

    name = "gym_compare"
    description = (
        "Compare a SETSTRA workout with the last one like it (same name, e.g. Push), exercise by exercise: best set, "
        "estimated 1RM up or down, sets. For 'compare today's push to last week's', 'did I do better than last leg day'. "
        "day picks the workout (default the latest), against another day instead of the last same-named one. "
        "stalls=true instead lists lifts whose estimated 1RM hasn't gone up in weeks (default 3)."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "day": {"type": "string", "description": "YYYY-MM-DD, today, yesterday or a weekday"},
            "against": {"type": "string", "description": "Compare with this day's workout instead"},
            "stalls": {"type": "boolean", "description": "List stalled lifts instead"},
            "weeks": {"type": "integer", "description": "For stalls: no gain in this many weeks (2-12, default 3)"},
        },
        "required": [],
    }

    def run(self, day: str | None = None, against: str | None = None, stalls: bool = False, weeks: int = 3, **kwargs: Any) -> Any:
        from app.health import gym_sessions

        if stalls:
            return gym_sessions.stalls(self._siris, max(2, min(int(weeks or 3), 12)))
        return gym_sessions.compare(self._siris, day, against)


class GymPlanWeekTool(_HealthTool):
    """6.58: which days to train this week."""

    name = "gym_plan_week"
    description = ("Plan this week's workouts: which days to train given the calendar (avoiding early starts, packed days and "
                   "taken evenings, and two days running), how often you usually train, and this morning's readiness. For 'when "
                   "should I train this week', 'plan my gym week'. sessions overrides how many.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"sessions": {"type": "integer", "description": "How many workouts (1-6)"}}, "required": []}

    def run(self, sessions: int | None = None, **kwargs: Any) -> Any:
        from app.health import training_plan

        return training_plan.plan(self._siris, per_week=int(sessions) if sessions else None)


class SleepFactorsTool(_HealthTool):
    """6.58: what goes with better or worse sleep."""

    name = "health_sleep_factors"
    description = ("What goes with better or worse sleep and readiness: drinks, caffeine, stress, a late meal and the user's other sleep tags, "
                   "with the clearest differences. For 'what's hurting my sleep', 'does drinking affect my sleep' (give `tag`), "
                   "'why did I sleep badly last night' (`about` last_night), 'how often do I have a busy mind' (`tag`, and `about` how_often).")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {
        "tag": {"type": "string", "description": "One tag, in a few words. Leave out for everything."},
        "about": {"type": "string", "enum": ["effect", "how_often", "last_night", "evening"], "description": "What to say. Defaults to effect. evening: the tags one evening had, with `date`."},
        "date": {"type": "string", "description": "YYYY-MM-DD, the evening the night began, for `about` evening."}}, "required": []}

    def run(self, tag: str | None = None, about: str = "effect", date: str = "", **kwargs: Any) -> Any:
        from app.health import sleep_factors, sleep_tags, tag_lessons

        if about == "evening":
            on = sleep_tags.parse_day(date, self._siris)
            if on < sleep_tags.first_day(self._siris):
                raise ValueError("Tags go back a year.")
            return sleep_tags.history(self._siris, on, 1)[0]

        if about == "last_night":
            return tag_lessons.last_night(self._siris)
        if not tag:
            return sleep_factors.find(self._siris)
        found = sleep_tags.meant(tag)
        if found is None:
            raise ValueError(f"There's no tag called {tag}. There are: {', '.join(sleep_tags.label(k) for k in sleep_tags.KEYS)}.")
        return tag_lessons.evenings(self._siris, found[0]) if about == "how_often" else tag_lessons.one(self._siris, found[0])


class GymRestTimerTool(_HealthTool):
    """6.58: a rest timer between sets."""

    name = "gym_rest_timer"
    description = ("Start a rest timer between sets ('start a 2-minute rest', 'rest 90 seconds'), or stop it (cancel=true). It says "
                   "when the rest is up, or sooner once heart rate is back down when the Watch's readings are arriving live.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {"seconds": {"type": "integer", "description": "How long (15-900, default 120)"},
                       "exercise": {"type": "string", "description": "Optional: what's next"},
                       "cancel": {"type": "boolean", "description": "Stop the timer instead"}},
        "required": [],
    }

    def run(self, seconds: int = 120, exercise: str | None = None, cancel: bool = False, **kwargs: Any) -> Any:
        from app.health import rest_timer

        return rest_timer.cancel(self._siris) if cancel else rest_timer.start(self._siris, seconds, exercise)


class TrainingMonthTool(_HealthTool):
    """6.58: a month of training."""

    name = "gym_month_report"
    description = ("A month of training from SETSTRA: workouts, working sets, records and how each main lift moved. month is "
                   "YYYY-MM (default last month). For 'how did my training go in October', 'my progress this month'.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"month": {"type": "string", "description": "YYYY-MM"}}, "required": []}

    def run(self, month: str | None = None, **kwargs: Any) -> Any:
        from datetime import date as _date, timedelta as _td

        from app.health import gym_week, overview

        if month:
            first = _date.fromisoformat(f"{month[:7]}-01")
        else:
            first = (overview.today(self._siris).replace(day=1) - _td(days=1)).replace(day=1)
        last = (first.replace(day=28) + _td(days=4)).replace(day=1) - _td(days=1)
        found = gym_week.month_training(self._siris, first, last)
        if not found:
            return {"text": f"No SETSTRA workouts in {first:%B %Y}."}
        return {**found, "text": f"{first:%B %Y}: " + "; ".join(line.lstrip("- ") for line in found["lines"]) + "."}


class HealthSleepTagTool(Tool):
    """4.93.0: last night's and yesterday's tags by saying so, as tapping them in SirisOS does."""

    name = "health_sleep_tag"
    description = (
        "Tag last night's sleep or the evening before it, so SirisAI learns what goes with better or worse sleep: busy mind, blocked nose, sore or in pain, "
        "disturbed by someone, sleep aid, no Sleepbuds, woke with a headache, late meal, alcohol, stressed, feeling sick and more. For 'tag last night as busy mind', 'I had a blocked nose last night'."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "tag": {"type": "string", "description": "The tag, in a few words. More than one with commas between."},
            "on": {"type": "boolean", "description": "false to say it wasn't so. Defaults to true."},
            "today": {"type": "boolean", "description": "true for tonight's sleep, not last night's."},
            "date": {"type": "string", "description": "YYYY-MM-DD, only for a night before last night: the evening it began. Leave it out for last night. Up to a year back."},
        },
        "required": ["tag"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, tag: str = "", on: bool = True, today: bool = False, date: str = "", **kwargs: Any) -> Any:
        from datetime import timedelta

        from app.health import overview, sleep_tags

        tag = ", ".join(str(t) for t in tag) if isinstance(tag, list) else tag
        found = sleep_tags.several(tag, bool(on))
        if found is None:
            raise ValueError(f"There's no tag called {tag}, so nothing was tagged. There are: {', '.join(sleep_tags.label(k) for k in sleep_tags.KEYS)}.")
        day = sleep_tags.parse_day(date, self._siris) if date else overview.today(self._siris) - timedelta(days=0 if today else 1)
        for key, _ in found:
            if key not in sleep_tags.the_list(self._siris)["active"]:
                sleep_tags.change_list(self._siris, key, "add")
        sleep_tags.save(self._siris, day, dict(found))
        # The night by name (NEXT_VERSION): the model sent Sunday's date for last night, and said last night was done.
        night = f"{day:%A} {day.day} {day:%B}"
        if len(found) == 1:
            return {"tag": sleep_tags.label(found[0][0]), "on": found[0][1], "evening": day.isoformat(), "night": night}
        return {"tags": [{"tag": sleep_tags.label(k), "on": v} for k, v in found], "evening": day.isoformat(), "night": night}


HEALTH_TOOLS = (HealthSleepTagTool, HealthOverviewTool, HealthMeasurementsTool, GymProgressTool, GymSessionsTool, GymCompareTool, GymPlanWeekTool, SleepFactorsTool, GymRestTimerTool, TrainingMonthTool, HealthExplainTool, HealthWeekTool, HealthHistoryTool, HealthInsightsTool, HealthLogTool, HealthLogMealTool, HealthSetGoalTool, HealthGoalsTool, HealthRemoveGoalTool)
