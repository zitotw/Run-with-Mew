"""Explicit local data operations under the runner lock. Never accept file paths from tools."""

from hashlib import sha256
import json
import re
from uuid import uuid4

import maintenance
import planning
from publication_queue import outstanding
import storage
import workspace_state as workspace
from publish import check
from run_analysis import sensor_flags

SCOPES = {
    "training": ("sessions", "season", "matches", "skipped"),
    "activities": ("runs",),
    "feedback": ("feedback",),
    "races": ("races",),
}


def folder(path, name):
    dest = path.parent / name
    check(not dest.is_symlink(), "Linked storage folder")
    dest.mkdir(mode=0o700, exist_ok=True)
    return dest


def manual(path, key):
    check(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "Select a manual backup")
    target = folder(path, "manual") / (key + ".json")
    check(not target.is_symlink() and target.is_file(), "Missing local backup")
    raw = target.read_bytes()
    check(sha256(raw).hexdigest() == key, "Backup integrity check failed")
    return storage.decode(raw)


def counts(state):
    return {
        k: len(state.get(k, []))
        for k in ("sessions", "runs", "matches", "feedback", "races", "briefings")
    }


def pending(state):
    return bool(outstanding(state) or state.get("suspended_publications"))


def inspect(plan):
    path = plan.path
    inventory = storage.status(path)
    return dict(
        counts=counts(plan.s),
        backups=inventory,
        publication_pending=pending(plan.s),
        privacy=workspace.privacy_status(path.parent),
        version=plan.s["version"],
        exports=len(list((path.parent / "exports").glob("*.json"))),
    )


def backup(plan):
    state = dict(plan.s)
    state.pop("daily", None)
    raw = storage.encode(state)
    key = sha256(raw).hexdigest()
    target = folder(plan.path, "manual") / (key + ".json")
    if not target.exists():
        storage.replace(target, raw)
    check(manual(plan.path, key) == workspace.clean(state), "Backup verification failed")
    return dict(status="saved", backup=key, **counts(state))


def export_activity(state, key, run):
    # Older exports used top-level metrics. New activities store effort in FIT.
    fields = ("id", "start", "km", "seconds", "setting", "absent_since")
    row = {k: run[k] for k in fields if type(run.get(k)) in (str, int, float)}
    fit = run.get("fit") or {}
    metrics = {k: fit.get(k, run.get(k)) for k in ("rpe", "feel")}
    if sensor_flags(state, {"id": key}).get("hr") != "excluded":
        metrics.update(avg_hr=run.get("hr", run.get("avg_hr")), max_hr=run.get("max_hr"))
    row.update({k: v for k, v in metrics.items() if type(v) in (int, float)})
    return row


def export(plan, scope):
    check(scope in SCOPES, "Specify one export scope")
    data = {k: plan.s[k] for k in SCOPES[scope] if k in plan.s}
    if scope == "training":
        data["weeks"] = planning.export_weeks(plan.s)
        data["intents"] = {
            key: row.get("current") for key, row in plan.s.get("session_basis", {}).items()
        }
    if scope == "activities":
        data["runs"] = [export_activity(plan.s, key, run) for key, run in data["runs"].items()]
    if scope == "races":
        data["races"] = [
            {k: v for k, v in row.items() if k not in ("latitude", "longitude")} for row in data["races"]
        ]
    target = folder(plan.path, "exports") / (scope + "-" + uuid4().hex + ".json")
    maintenance.write(target, workspace.clean(data))
    return dict(status="exported", scope=scope, file=str(target), local_only=True)


def manage(plan, args):
    action = args["action"]
    path = plan.path
    if action == "view":
        return inspect(plan)
    if action == "backup":
        return backup(plan)
    if action == "export":
        return export(plan, args.get("scope"))
    check(action in ("restore", "delete"), "Unknown data action")
    check(not pending(plan.s), "Reconcile outstanding Garmin operations before replacing data.")
    if action == "restore":
        state = manual(path, args.get("backup"))
        check(not state.get("account") or state["account"] == plan.s.get("account"), "Account mismatch")
        check(not pending(state), "Backup contains unresolved Garmin operations.")
        impact = dict(replacement=counts(state), from_version=state["version"], publishing_paused=True)
    else:
        check(
            args.get("scope") == "active_training",
            "Select active_training to reset the current local runner.",
        )
        impact = dict(
            removes="current training, activity, feedback, profile, draft and briefing records",
            retained=inspect(plan),
            keeps=[
                "credentials",
                "preferences",
                "diagnostics",
                "exports",
                "backups",
                "quarantine",
                "weather cache",
                "season progress",
                "Garmin Connect",
            ],
            sync_can_reimport=True,
        )
    check(path.is_file() and not path.is_symlink(), "No current runner file to replace")
    current = path.read_bytes()
    revision = sha256(
        current + json.dumps([action, args.get("backup"), args.get("scope")]).encode()
    ).hexdigest()
    if args.get("confirmed") is not True:
        return dict(status="confirmation_required", current=counts(plan.s), revision=revision, **impact)
    check(args.get("revision") == revision, "Training changed. Review again before confirming.")
    if action == "restore":
        backup(plan)
    else:
        state = dict(
            races=[],
            sessions={},
            runs={},
            matches={},
            registry={},
            queue=[],
            feedback=[],
            history=[],
            availability="",
            baseline="",
            limits="",
            goal="",
            season="",
            auto=False,
            method=None,
            account=plan.s.get("account"),
            checked=None,
            sync="never",
        )
    state.pop("daily", None)
    state.update(
        version=plan.s["version"] + 1,
        publication_paused=True,
        auto=False,
        schema_version=plan.s.get("schema_version", 1),
    )
    check(path.read_bytes() == current, "Training changed. Review again.")
    storage.replace(path, storage.encode(state))
    return dict(
        status="restored" if action == "restore" else "active_training_cleared",
        version=state["version"],
        publishing_paused=True,
        **({"retained": impact["keeps"], "sync_can_reimport": True} if action == "delete" else {}),
    )
