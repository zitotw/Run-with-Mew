"""Share one current recommendation without adopting it as a workout."""

from datetime import date, timedelta
from hashlib import sha256
import json

import platform_policy
import workspace_state
from publish import check
from run_analysis import filtered_run

# Exclude polling times, chat receipts, language, publications and weekly presentation details.
FIELDS = (
    "date",
    "schedule",
    "session_basis",
    "today_plan_rationale",
    "week_plan",
    "season",
    "goal",
    "primary_race",
    "adopted_method",
    "yesterday",
    "yesterday_runs",
    "today_activity",
    "today_recovery",
    "runner_context",
    "sync",
)
ACTIONS = ("follow_plan", "adjust", "rest", "hold")


def effort(state, key, run):
    # Use the same exclusions and terrain corrections as activity details.
    row = filtered_run(state, dict(run, id=key))
    fields = ("start", "km", "seconds", "hr", "max_hr", "ascent", "absent_since",
              "terrain", "sensor_quality", "measurement_basis")
    return {k: row[k] for k in fields if k in row} | {"rpe": (run.get("fit") or {}).get("rpe")}


def basis(plan, access, facts):
    state = plan.s
    material = {key: facts.get(key) for key in FIELDS}
    material.update(
        planner=access["planner"],
        revision=access["revision"],
        version=state["version"],
        account=state.get("account"),
        sensor_quality=state.get("sensor_quality"),
        checked_today=facts["quality"].get("checked_today"),
        # A correction may change effort without changing the day's total distance.
        efforts={
            k: effort(state, k, r)
            for k, r in state["runs"].items()
            if r.get("start", "")[:10] in (facts["date"], (facts.get("yesterday") or {}).get("date"))
        },
    )
    data = json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()[:32]


def assessment(plan, facts):
    access = platform_policy.planning(plan.path.parent, workspace_state.prefs(plan.path))
    if access["choice_required"] or not access["planner"]:
        return dict(status="choose_planner", date=facts["date"], next="facts_only")
    key = basis(plan, access, facts)
    current = plan.s.get("daily_decision") or {}
    result = dict(date=facts["date"], planner=access["planner"])
    if current.get("date") == facts["date"] and current.get("basis") == key:
        return dict(result, status="ready", next="present", **current["advice"])
    result["status"] = "stale" if current.get("date") == facts["date"] else "pending"
    if access["can_plan"]:
        return dict(result, next="decide", basis=key)
    return dict(result, next="facts_only")


def day_view(message, day):
    """Compare a weekly snapshot and today's evidence at the same level of detail."""
    view = dict(message)
    if message.get("schedule"):
        view["schedule"] = message["schedule"][:1]
    context = message.get("runner_context")
    if context:
        cutoff = str(day - timedelta(days=1))
        recent = [r for r in context.get("recent", []) if r.get("until") or r.get("date", "") >= cutoff]
        view["runner_context"] = {k: context[k] for k in ("ongoing", "limits") if k in context}
        view["runner_context"]["recent"] = recent
    rationale = message.get("today_plan_rationale")
    if rationale:
        view["today_plan_rationale"] = {k: v for k, v in rationale.items() if k != "sources"}
    week = message.get("week_plan")
    if week and isinstance(week.get("current"), dict):
        current = week["current"]
        days = [d for d in current.get("days", []) if d.get("date") == str(day)]
        view["week_plan"] = dict(current=dict(current, days=days))
    basis = message.get("session_basis")
    if basis:
        view["session_basis"] = {k: basis[k] for k in ("current", "needs_review") if k in basis}
    method = message.get("adopted_method")
    if isinstance(method, dict):
        view["adopted_method"] = {k: v for k, v in method.items() if k not in ("provenance", "locations")}
    return view


def for_briefing(plan, facts, saved, *, summary=False):
    """Attach current guidance separately. Do not rewrite the morning snapshot."""
    view = assessment(plan, facts)
    if summary and view["next"] == "decide":
        # The saved summary alone cannot support a new training decision.
        view["current"] = {k: facts[k] for k in FIELDS if k != "date" and facts.get(k) is not None}
    else:
        # Call out late changes even when replaying a previously delivered briefing.
        prior = day_view(saved, date.fromisoformat(facts["date"]))
        changes = {k: facts.get(k) for k in FIELDS if k != "date" and facts.get(k) != prior.get(k)}
        if changes:
            view["current"] = changes
    return view


def save(plan, facts, request):
    check(
        isinstance(request, dict) and set(request) == {"basis", "action", "recommendation", "reason"},
        "Supply the current basis, action, recommendation and brief reason",
    )
    check(request["action"] in ACTIONS, "Invalid daily recommendation")
    advice = {"action": request["action"]}
    for field in ("recommendation", "reason"):
        value = request[field]
        check(
            isinstance(value, str) and 0 < len(value.strip()) <= 300 and value.strip().isprintable(),
            "Keep the daily recommendation and reason to one short line each",
        )
        advice[field] = value.strip()
    # The dispatcher holds the same lock used to switch planners and commit plans.
    current = assessment(plan, facts)
    existing = plan.s.get("daily_decision") or {}
    if current["status"] == "ready":
        check(
            request["basis"] == existing["basis"] and advice == existing["advice"],
            "A decision already exists. Read today's recommendation again.",
        )
        return current
    check(
        current["next"] == "decide" and current["basis"] == request["basis"],
        "Training evidence or planner changed. Read today_advice again.",
    )
    plan.s["daily_decision"] = dict(
        date=current["date"], planner=current["planner"], basis=current["basis"], advice=advice
    )
    plan.save()
    return dict(
        date=current["date"], planner=current["planner"], status="ready", next="present", **advice
    )
