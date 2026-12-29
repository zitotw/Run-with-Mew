"""One primary desktop client. All others can only use saved notifications and switch roles."""

import os

# MCP discovery reads only installation metadata and preferences. Avoid importing
# the entire coaching engine or opening runner.json just to list tools.
if __name__ == "__main__":
    import json
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import maintenance
import workspace_state
from publish import check


def current():
    # main.cjs derives this value from the installed launcher, never from tool arguments.
    if os.environ.get("MEW_DAILY_WORKER") == "1":
        return None
    host = os.environ.get("MARATHON_COACH_HOST")
    check(host is None or host in maintenance.HOSTS, "Unknown desktop platform")
    return host


def active_hosts(root, installed=None):
    if installed is None:
        installed = maintenance.installed(root)
    active = {
        host
        for host in maintenance.HOSTS
        if (row := installed.get(host))
        and not row.get("removed")
        and (row.get("installed") or (row.get("loaded") and not row.get("last_installed")))
    }
    caller = current()
    if caller and not installed.get(caller, {}).get("removed"):
        active.add(caller)
    return sorted(active)


def planning(root, prefs):
    installed = maintenance.installed(root)
    hosts = active_hosts(root, installed)
    selected = prefs.get("planner")
    caller = current()
    missing = bool(selected and selected not in hosts)
    choose = missing or (not selected and len(hosts) > 1)
    effective = selected or (hosts[0] if len(hosts) == 1 else None)
    actions = workspace_state.required_updates(root, installed)
    primary = not actions and not choose and caller == effective and os.environ.get("MEW_DAILY_WORKER") != "1"
    return dict(
        **({"required_updates": actions} if actions else {}),
        role="primary" if primary else "notification",
        current=caller,
        available=hosts,
        planner=effective,
        choice_required=choose,
        can_plan=primary,
        revision=prefs.get("planner_revision", 0),
    )


def choose(root, args):
    check(
        set(args) == {"action", "planner", "confirmed", "revision"} and args["confirmed"] is True,
        "Change the primary platform only on the runner’s explicit request.",
    )
    target = args["planner"]
    # Serialise with other preferences and compare the revision read by the caller.
    with maintenance.edit(root / "preferences.json") as prefs:
        view = planning(root, prefs)
        workspace_state.require_transition(root, view.get("required_updates", {}))
        check(
            current() in view["available"] and target in view["available"],
            "Select an installed platform.",
        )
        check(
            type(args["revision"]) is int and args["revision"] == view["revision"],
            "Primary platform changed. Read settings before switching.",
        )
        if target != prefs.get("planner"):
            prefs.update(planner=target, planner_revision=view["revision"] + 1)
    return dict(status="saved", planning=planning(root, prefs))


def role(root):
    return planning(root, maintenance.read(root / "preferences.json"))


def feedback_request(operation, args):
    return (operation == "coach_settings" and args.get("action") == "feedback"
            and set(args) <= {"action", "summary", "code", "channel", "confirmed"})


def notification_action(operation, args):
    """Default deny, including cached aliases, new tools and mixed arguments."""
    if operation == "coach_settings":
        if args.get("action", "show") == "show":
            return set(args) <= {"action"}
        return args.get("action") == "planner" and set(args) == {"action", "planner", "revision", "confirmed"}
    if operation == "set_daily_sync":
        return bool(args) and set(args) <= {"enabled", "hour", "minute"} and all(
            type(v) is (bool if k == "enabled" else int) for k, v in args.items()
        )
    if operation == "briefing_history":
        return set(args) <= {"days", "start", "include_delivery"}
    if current() != "claude":
        return False
    if operation == "morning_briefing":
        return set(args) <= {"resume_after"}
    if operation == "confirm_briefing_delivery":
        return set(args) == {"date", "delivery_id", "evidence"}
    return False


def request(root, operation, args):
    """Bind a queued request to its owner and epoch, including A -> B -> A."""
    view = role(root)
    limited = authorize(root, operation, args, view=view)
    revision = view["revision"]
    expected = os.environ.get("MEW_REQUEST_REVISION")
    check(expected is None or str(revision) == expected, "Primary platform changed. Read settings again.")
    return limited, view["current"], view["planner"], revision


def recheck(root, operation, args, ticket):
    check(request(root, operation, args) == ticket, "Platform role changed. Read settings before continuing.")


def authorize(root, operation, args, *, view=None):
    """Check the installed caller before any data, network or migration side effect."""
    # Local product drafts are independent of all training data and installation state.
    if operation == "coach_settings":
        if args.get("action") == "feedback":
            check(current() in maintenance.HOSTS and feedback_request(operation, args), "Invalid feedback request.")
            return True
        check(not {"summary", "code", "channel"}.intersection(args), "Separate product feedback from settings.")
    view = view or role(root)
    if view.get("required_updates") and operation != "uninstall_daily":
        if current() in view["available"]:
            if operation == "coach_installations" or (
                operation == "coach_settings" and args.get("action", "show") == "show" and set(args) <= {"action"}
            ):
                return True
            if operation in ("check_coach_update", "apply_coach_update") and (
                view["choice_required"] or view["planner"] == current()
            ):
                return False
        workspace_state.require_transition(root, view["required_updates"])
    if os.environ.get("MEW_DAILY_WORKER") == "1":
        check(operation in ("daily_tick", "internal_weather"), "The local worker cannot act for a runner.")
        return False
    # The installer and the background job run without a chat host. Neither
    # operation is registered as a public MCP tool.
    if current() is None and operation in ("uninstall_daily", "daily_tick"):
        return False
    if operation == "set_daily_sync":
        check("platform" not in args, "Change the briefing only from that app. Omit platform.")
    if view["can_plan"]:
        return False
    if current() in view["available"] and notification_action(operation, args):
        return True
    check(not view["choice_required"],
          "Choose one primary platform in coach_settings before continuing: " + ", ".join(view["available"]))
    check(False, f"Primary platform: {view['planner']}. Continue there or explicitly switch in coach_settings. "
                 "Do not save or forward this request.")


def subscriptions(root, config):
    saved = config.get("by_platform", {})
    # Old global opt-outs remain off everywhere, including on a later installation.
    default = config.get("default_enabled", config.get("enabled", True))
    hosts = active_hosts(root)
    if not hosts:
        hosts = sorted(saved) or ["claude"]
    return {host: saved.get(host, default) for host in hosts}


def clock(config, host):
    # Until the first edit, every app inherits the old shared schedule.
    fallback = config.get("default_time", [config.get("hour", 4), config.get("minute", 0)])
    hour, minute = config.get("platform_times", {}).get(host, fallback)
    check(
        type(hour) is int and 0 <= hour < 24 and type(minute) is int and 0 <= minute < 60,
        "Invalid local briefing time",
    )
    return hour, minute


def worker_slots(config, switches):
    # With every subscription paused, retain one wake-up for the daily import.
    slots = {clock(config, host) for host, on in switches.items() if on}
    return sorted(slots) or [(config.get("hour", 4), config.get("minute", 0))]


def briefing_settings(plan):
    """Only the calling app's switch and time may appear in the settings menu."""
    config = plan.s.get("daily") or {}
    caller = current() or "claude"
    hour, minute = clock(config, caller)
    if not config:
        return dict(platform=caller, enabled=False, configured=False, default_enabled=True,
                    hour=hour, minute=minute, background_sync=None)
    on = not plan.preferences.get("worker_removed") and subscriptions(plan.path.parent, config).get(
        caller, False
    )
    return dict(
        platform=caller,
        enabled=on,
        hour=hour,
        minute=minute,
        background_sync=config.get("background_sync"),
    )


def enabled(plan, *, for_chat):
    config = plan.s.get("daily") or {}
    if not config or plan.preferences.get("worker_removed"):
        return False
    switches = subscriptions(plan.path.parent, config)
    if for_chat:
        return switches.get(current() or "claude", False)
    return any(switches.values())


def delivery_table(state, *, create=False):
    # Only Claude could schedule chat posts before the split. Keep its legacy receipts.
    host = current() or "claude"
    if host == "claude":
        return state.setdefault("briefing_delivery", {}) if create else state.get("briefing_delivery", {})
    if create:
        return state.setdefault("platform_deliveries", {}).setdefault(host, {})
    return state.get("platform_deliveries", {}).get(host, {})


def handled(state, day):
    return (
        day in state.get("briefing_delivery", {})
        or day in state.get("chat_briefing_dates", [])
        or any(day in table for table in state.get("platform_deliveries", {}).values())
    )


if __name__ == "__main__":
    print(json.dumps(role(maintenance.support() / "personal")))
