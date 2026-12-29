"""Resume a full-season request without partially adopting or publishing it."""

from datetime import date, timedelta
from uuid import uuid4
import maintenance
import planning
from publication_queue import outstanding
from publish import check, iso


def status(data):
    return dict(
        status="in_progress",
        request=data["request"],
        version=data["version"],
        received=len(data["parts"]),
        next_part=len(data["parts"]) + 1,
        conditions=data["conditions"],
        count=sum(len(p["changes"]) for p in data["parts"]),
    )


def prepare(plan, args, generate):
    path = plan.path.parent / "season-progress.json"
    progress = args["progress"]
    op = progress["action"]
    state = plan.s
    data = maintenance.read(path)
    key = progress.get("request")
    if key and key in state.get("completed_seasons", {}):
        return dict(
            status="already_committed",
            **state["completed_seasons"][key],
            pending=len(outstanding(state)),
            watch_receipt="unknown",
        )
    if data.get("request") in state.get("completed_seasons", {}):
        data = {}
    if op == "status":
        return status(data) if data else dict(status="none")
    if op == "begin":
        check(
            args.get("version") == state["version"] and args.get("reason", "").strip(),
            "Review the current season",
        )
        check(
            not args.get("changes") and not args.get("weeks") and not args.get("week_plan"),
            "Submit complete batches after begin",
        )
        start, end = iso(progress["start"]), iso(progress["end"])
        check(
            date.today() <= start <= end and (end - start).days < 720 and 0 < progress["count"] <= 512,
            "Invalid season span or count",
        )
        target = planning.primary(planning.races(state))
        if target:
            check(str(start) <= target["date"] <= str(end), "Include the primary race")
        conditions = {k: v for k, v in args.items() if k != "progress"}
        conditions.update(
            start=str(start), end=str(end), count=progress["count"], target=(target or {}).get("race_id")
        )
        if data and conditions == data["conditions"]:
            return status(data)
        check(not data or key == data["request"], "Review the existing request before replacing it.")
        data = dict(request=uuid4().hex, version=state["version"], conditions=conditions, parts=[])
        maintenance.write(path, data)
        return status(data)
    check(data and key == data["request"], "Review saved season progress")
    check(
        state["version"] == data["version"], "Plan changed. Review saved conditions before regenerating."
    )
    conditions = data["conditions"]
    if op == "part":
        index = progress["part"]
        check(type(index) is int and 1 <= index <= len(data["parts"]) + 1, "Send the next complete batch")
        check(
            set(args) <= {"progress", "weeks", "changes"} and args.get("weeks"), "Include complete weeks"
        )
        part = dict(weeks=args["weeks"], changes=args.get("changes", []))
        if index <= len(data["parts"]):
            check(part == data["parts"][index - 1], "Batch changed. Review saved progress.")
            return status(data)
        data["parts"].append(part)
    else:
        check(op == "finish" and set(args) == {"progress"}, "Select a season operation")
    weeks = [week for p in data["parts"] for week in p["weeks"]]
    changes = [row for p in data["parts"] for row in p["changes"]]
    planning.weeks_in(dict(weeks=weeks))
    days = [day for week in weeks for day in week.get("days", [])]
    start, end = iso(conditions["start"]), iso(conditions["end"])
    expected = [str(start + timedelta(days=i)) for i in range((end - start).days + 1)]
    check(days and [d["date"] for d in days] == expected[: len(days)], "Missing or repeated dates")
    check(all(d.get("reason", "").strip() for d in days), "Record a reason for every day")
    scheduled = sorted(d["date"] for d in days if d["status"] == "planned")
    check(
        len(changes) <= conditions["count"]
        and not any(c.get("remove") for c in changes)
        and sorted(c["date"] for c in changes) == scheduled,
        "Match each planned date with one workout",
    )
    proposal = {k: v for k, v in conditions.items() if k not in ("start", "end", "count", "target")}
    proposal.update(weeks=weeks, changes=changes)
    if op == "part":
        check(days[-1]["date"] == str(end) or iso(days[-1]["date"]).weekday() == 6, "Incomplete week")
        plan.prepare_draft(proposal)
        maintenance.write(path, data)
        return status(data)
    target = planning.primary(planning.races(state))
    check(
        len(days) == len(expected)
        and len(changes) == conditions["count"]
        and (target or {}).get("race_id") == conditions["target"],
        "Check all days, workouts and target before adoption",
    )
    # A complete, validated season has a known first week, unlike an isolated weekly edit.
    if not any("number" in week for week in weeks):
        proposal["weeks"] = [dict(week, number=i) for i, week in enumerate(weeks, 1)]
    return generate(plan, proposal, request=key)
