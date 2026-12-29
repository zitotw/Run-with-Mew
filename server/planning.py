"""Keep race identity and workout intent outside rows rewritten by older clients."""

from datetime import datetime, time, timedelta, timezone
from copy import deepcopy
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from publish import check, iso

BASE = ("name", "km", "date", "role", "goal")
DETAIL = (
    "latitude",
    "longitude",
    "timezone",
    "start_time",
    "start_fold",
    "expected_minutes",
    "venue",
    "course",
    "event_url",
    "weather_region",
)
INTENT = ("purpose", "placement", "priority", "flexibility", "related", "preserved", "adjustment", "training_type")
TRAINING_TYPES = ("easy", "recovery", "long", "tempo", "interval", "hill", "race", "other")


def local_start(race):
    wall = datetime.combine(iso(race["date"]), time.fromisoformat(race["start_time"]))
    zone = ZoneInfo(race["timezone"])
    start = wall.replace(tzinfo=zone, fold=race.get("start_fold", 0))
    check(
        start.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == wall,
        "The local start time does not exist. Check the official race start.",
    )
    if start.replace(fold=0).utcoffset() != start.replace(fold=1).utcoffset():
        check("start_fold" in race, "This hour occurs twice. Confirm the first or second occurrence.")
    return start


def validate_race(race, *, saving=True):
    if "start_time" in race:
        check(time.fromisoformat(race["start_time"]).tzinfo is None, "Use local race time")
    if "timezone" in race:
        try:
            ZoneInfo(race["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            check(False, "Unknown race timezone")
    if "start_fold" in race:
        check(
            type(race["start_fold"]) is int and race["start_fold"] in (0, 1),
            "Use 0 for first or 1 for second",
        )
    if saving and "timezone" in race and "start_time" in race:
        local_start(race)
    check(("latitude" in race) == ("longitude" in race), "Supply both race coordinates")
    if "latitude" in race:
        check(-90 <= race["latitude"] <= 90 and -180 <= race["longitude"] <= 180, "Invalid race coordinates")
    if "expected_minutes" in race:
        check(0 < race["expected_minutes"] <= 2880, "Invalid estimated duration")


def legacy_id(race, index):
    token = "|".join([race["date"], race["name"], str(float(race["km"])), str(index)])
    return sha256(token.encode()).hexdigest()[:32]


def link(rows, known, *, creating):
    by_id = {r["race_id"]: r for r in known}
    used = set()
    result = []
    for i, row in enumerate(rows):
        key = row.get("race_id")
        if key:
            check(key in by_id or not creating, "Unknown race_id. Read runner_week again.")
        else:
            candidates = [r for r in known if r["date"] == row["date"] and r["km"] == row["km"]]
            exact = [r for r in candidates if r["name"] == row["name"]]
            if len(exact) == 1:
                key = exact[0]["race_id"]
            elif (
                len(candidates) == 1
                and len([r for r in rows if r["date"] == row["date"] and r["km"] == row["km"]]) == 1
            ):
                key = candidates[0]["race_id"]
            elif candidates and creating:
                check(False, "Ambiguous event. Include the race_id from runner_week.")
        key = key or (uuid4().hex if creating else legacy_id(row, i))
        check(key not in used, "Duplicate race_id")
        used.add(key)
        race = {k: v for k, v in by_id.get(key, {}).items() if k in DETAIL}
        if any(
            row.get(field) != by_id.get(key, {}).get(field)
            for field in ("date", "timezone", "start_time")
            if field in row
        ):
            race.pop("start_fold", None)
        race.update(row, race_id=key)
        validate_race(race, saving=creating)
        for coord in ('latitude','longitude'):
            if coord in race:
                race[coord] = round(race[coord], 2)
        result.append(race)
    return result


def races(state):
    known = state.get("race_book", [])
    # The legacy list intentionally omits IDs. If it still matches, use the saved identities,
    # including distinct events sharing a name, date and distance.
    if known and state["races"] == [{k: r[k] for k in BASE if k in r} for r in known]:
        return deepcopy(known)
    return link(state["races"], known, creating=False)


def primary(rows):
    return next((r for r in rows if r["role"] == "primary"), {})


def race_updates(state, incoming):
    prior = races(state)
    current = link(incoming, prior, creating=True)
    before, after = primary(prior), primary(current)
    changes = []
    if before.get("race_id") != after.get("race_id"):
        changes = ["season"]
    elif after:
        for field, scope in (("date", "cycle"), ("km", "workouts"), ("goal", "goal")):
            if before.get(field) != after.get(field):
                changes.append(scope)
    plain = [{k: r[k] for k in BASE if k in r} for r in current]
    return plain, current, changes


def weeks_in(args):
    records = list(args.get("weeks", []))
    if args.get("week_plan"):
        records.append(args["week_plan"])
    check(len(records) <= 104, "Too many weeks")
    output = {}
    for record in records:
        monday = iso(record["start"])
        if "number" in record:
            check(type(record["number"]) is int and record["number"] > 0, "Invalid training week number")
        check(
            monday.weekday() == 0 and record["goal"].strip() and str(monday) not in output,
            "Each week needs a distinct Monday and a goal",
        )
        dates = set()
        for row in record.get("days", []):
            diff = (iso(row["date"]) - monday).days
            check(0 <= diff < 7 and row["date"] not in dates
                  and row["status"] in ("planned", "rest", "open", "unavailable"), "Invalid day in week plan")
            dates.add(row["date"])
        output[str(monday)] = record
    return output


def validate_calendar(sessions, weeks):
    dates = [s["date"] for s in sessions.values() if not s["removed"]]
    booked = set(dates)
    check(len(dates) == len(booked), "同一天有重複課表")
    for week in weeks.values():
        for row in week.get("days", []):
            check((row["date"] in booked) == (row["status"] == "planned"), "Day and workout conflict")


def season_context(state):
    """Only the training target belongs in day views, never venue coordinates."""
    target = primary(state["races"])
    return dict(season=state["season"], goal=state["goal"], method=state.get("method"),
                primary_race={k: target[k] for k in BASE if k in target} or None)


def dated_changes(state, dates):
    """Both ends of an edit supersede previous placements, even after a second move."""
    previous, edits = {}, {}
    for decision in state["history"]:
        for key, session in decision.get("changes", {}).items():
            day = session["date"]
            prior = previous.get(key)
            previous[key] = day
            if prior is None and not session.get("removed") and day not in edits:
                # The first purpose travels with the workout. A replacement must supersede
                # any earlier move or cancellation on the same date.
                continue
            for affected in (prior, day):
                if affected and (dates is None or affected in dates):
                    edits[affected] = decision
    return edits


def day_index(state, dates=None):
    """Project only requested dates. A weekly note can never schedule a workout."""
    notes = {}
    weeks = state.get("week_plans", {})
    if dates is None:
        starts = weeks.keys()
    else:
        starts = {str(d - timedelta(days=d.weekday())) for d in map(iso, dates)}
    for start in starts:
        for week in weeks.get(start, []):
            for row in week.get("days", []):
                if dates is None or row["date"] in dates:
                    notes[row["date"]] = (row, week)
    edits = dated_changes(state, dates)
    live = {s["date"] for s in state["sessions"].values()
            if not s["removed"] and (dates is None or s["date"] in dates)}
    result = {}
    for day in notes.keys() | edits.keys() | live:
        note, week = notes.get(day, ({}, {}))
        change = edits.get(day, {})
        # Old versions saved explicit labels without revision numbers.
        if "version" in week:
            newer = change.get("version", 0) > week["version"]
        else:
            newer = bool(change and change.get("at", "") > week.get("at", ""))
        matches = (day in live) == (note.get("status", "planned") == "planned")
        if note and matches and not newer:
            row = dict(note)
        else:
            row = dict(date=day, status="open")
            if change.get("reason"):
                row["reason"] = change["reason"]
        if day in live:
            row["status"] = "planned"
        result[day] = row
    return result


def weekly(state, start, *, index=None, single=False):
    monday = start - timedelta(days=start.weekday())
    key = str(monday)
    history = state.get("week_plans", {}).get(key, [])
    dates = [str(start)] if single else [str(monday + timedelta(days=i)) for i in range(7)]
    if index is None:
        index = day_index(state, set(dates))
    days = [index[d] for d in dates if d in index]
    if not history and not days:
        return None
    current = dict(start=key, days=days)
    for revision in history:
        current.update({k: v for k, v in revision.items() if k not in ("days", "version")})
    view = dict(current=current, change_count=max(0, len(history) - 1))
    if history and not single:
        original = {k: history[0].get(k) for k in ("goal", "phase", "load")
                    if history[0].get(k) != current.get(k)}
        if original:
            view["original"] = original
    return view


def export_weeks(state):
    index = day_index(state)
    starts = {iso(key) for key, rows in state.get("week_plans", {}).items() if rows}
    for key in index:
        day = iso(key)
        starts.add(day - timedelta(days=day.weekday()))
    result = {}
    for start in sorted(starts):
        current = weekly(state, start, index=index)["current"]
        result[str(start)] = {k: v for k, v in current.items() if k != "at"}
    return result


def original_week(week):
    """Recreate the submitted day labels for history only, including pre-upgrade rows."""
    if "version" not in week or "days" not in week:
        return week
    return dict(week, days=[{"status": "planned", **row} for row in week["days"]])


def session_versions(state, first, last):
    """Select by every adopted date, including intermediate moves out of a week."""
    versions = {}
    for decision in state["history"]:
        for key, session in decision.get("changes", {}).items():
            rows = versions.setdefault(key, [])
            if not rows or rows[-1] != session:
                rows.append(session)
    selected = {}
    for key, current in state["sessions"].items():
        rows = versions.get(key, [])
        if not rows or rows[-1] != current:
            rows.append(current)
        if any(first <= row["date"] <= last for row in rows):
            selected[key] = rows
    return selected


def week_changes(state, first, last):
    changes = []
    for key, rows in session_versions(state, first, last).items():
        original, current = rows[0], rows[-1]
        if len(rows) == 1 and not current["removed"]:
            continue
        item = dict(id=key, original_date=original["date"], change_count=len(rows) - 1,
                    to=None if current["removed"] else current["date"], cancelled=current["removed"])
        if current["removed"] or not first <= current["date"] <= last:
            item["name"] = current["name"]
            item["rationale"] = rationale(state, key)
        changes.append(item)
    return changes


def revision_history(state, start, session_id=None):
    """Filter each multi-week decision before returning any workout details."""
    first, last = str(start), str(start + timedelta(days=6))
    if session_id is not None:
        check(session_id in state["sessions"], "Unknown session")
        keys = [session_id]
    else:
        keys = session_versions(state, first, last)
    result = dict(version=state["version"], history=[], intent_history={})
    for decision in state["history"]:
        changes = {k: row for k, row in decision.get("changes", {}).items() if k in keys}
        if changes:
            result["history"].append(dict(decision, changes=changes))
        elif (session_id is None and "previous_season" in decision
              and first <= decision.get("at", "")[:10] <= last):
            result["history"].append(decision)
    for key in keys:
        log = state.get("session_basis", {}).get(key, {}).get("log", [])
        if log:
            result["intent_history"][key] = log
    if session_id is None:
        monday = start - timedelta(days=start.weekday())
        result.update(start=first, end=last, week_history={
            k: [original_week(row) for row in rows]
            for k, rows in state.get("week_plans", {}).items() if str(monday) <= k <= last})
    return result


def remember(state, draft, when):
    for start, week in draft.get("weeks", {}).items():
        history = state.setdefault("week_plans", {}).setdefault(start, [])
        revision = dict(week, at=when, version=state["version"] + 1)
        revision.setdefault("reason", draft["reason"])
        if "days" in week:
            # The schedule lives in sessions. Retain only dated notes and explicit non-run choices.
            revision["days"] = [{k: v for k, v in row.items() if k != "status" or v != "planned"}
                                for row in week["days"]]
        history.append(revision)
    for key, new in draft["changes"].items():
        previous = state["sessions"].get(key)
        entry = state.setdefault("session_basis", {}).setdefault(key, {})
        fields = draft.get("basis", {}).get(key, {})
        combined = dict(entry.get("current", {}), **fields)
        if previous and "training_type" not in fields and (
            previous.get("name") != new.get("name") or previous.get("steps") != new.get("steps")
        ):
            combined.pop("training_type", None)
        if previous is None:
            entry["original"] = fields or None
        elif previous["date"] != new["date"] and "placement" not in fields:
            combined.pop("placement", None)
        changed = previous is not None and previous != new
        entry.update(
            current=combined,
            snapshot=deepcopy(new),
            needs_review=bool(changed and not new["removed"] and not fields.get("placement")),
        )
        entry.setdefault("log", []).append(
            dict(
                at=when,
                reason=draft["reason"],
                date=new["date"],
                intent=fields,
                previous=previous.get("date") if previous else None,
                removed=new["removed"],
            )
        )


def rationale(state, key):
    entry = state.get("session_basis", {}).get(key, {})
    if not entry:
        return dict(original=None, current=None, needs_review=True)
    stale = entry.get("snapshot") != state["sessions"][key]
    original = entry.get("original")
    current = None if stale else entry.get("current")
    result = dict(
        original=original if original != current else None,
        current=current,
        needs_review=stale or entry.get("needs_review", False),
    )
    if original and original == current:
        result["original_matches_current"] = True
    if not stale and entry.get("log"):
        result["reason"] = entry["log"][-1].get("reason")
    return result


def share_reasons(week, sessions, objectives):
    """Store a reason shared by several sessions once in the outgoing week."""
    groups = {}
    for row in sessions:
        basis = row.get("rationale", {})
        if basis.get("reason"):
            groups.setdefault(basis["reason"], []).append(row)
    for reason, rows in groups.items():
        if len(rows) < 2:
            continue
        week.setdefault("shared_reasons", []).append(
            dict(reason=reason, session_ids=[row["id"] for row in rows])
        )
        for row in rows:
            row["rationale"].pop("reason")
        if objectives and objectives["current"].get("reason") == reason:
            objectives["current"] = dict(objectives["current"])
            objectives["current"].pop("reason")
            week["shared_reasons"][-1]["applies_to_week"] = True


def enrich_week(state, week, monday):
    week["objectives"] = weekly(state, monday)
    key_rows = []
    for row in week["plan_history"]:
        basis = rationale(state, row["id"])
        row["rationale"] = basis
        if (basis.get("current") or basis.get("original") or {}).get("priority") == "key":
            key_rows.append(dict(id=row["id"], status=row["status"], needs_review=basis["needs_review"]))
    week["key_sessions"] = key_rows
    share_reasons(week, week["plan_history"], week["objectives"])
