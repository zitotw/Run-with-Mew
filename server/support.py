"""Fixed local diagnostics and separate, unsaved product feedback links."""

import os
import re
import unicodedata
from urllib.parse import urlencode
import maintenance
import platform_policy
from publish import check, CoachError
import workspace_state as workspace

PLATFORMS = {
    "codex": "Codex",
    "claude": "Claude Desktop",
    "antigravity": "Antigravity",
    "worker": "Mac背景服務",
}
# Report unexpected internal failures only. Permission, connection, and normal validation
# errors are handled separately. The exception, operation, and context are never persisted.
CODES = {
    "MEW-INS-001": ("coach_installations",),
    "MEW-AUTH-001": ("connect_garmin", "garmin_status"),
    "MEW-SYNC-001": ("sync_runs", "run_details"),
    "MEW-PLAN-001": ("plan_generate", "plan_accept", "plan_preview"),
    "MEW-PUB-001": ("publish_pending", "publication_status"),
    "MEW-DATA-001": ("restore_backup", "runner_data", "backup_status"),
    "MEW-BRF-001": ("daily_tick", "morning_briefing", "set_daily_sync"),
    "MEW-WTH-001": ("race_weather", "internal_weather"),
    "MEW-UPD-001": ("apply_coach_update", "check_coach_update"),
    "MEW-SYS-001": (),
}


def valid(row):
    return (
        type(row) is dict
        and set(row) == {"platform", "version", "code"}
        and row["platform"] in PLATFORMS.values()
        and isinstance(row["code"], str)
        and row["code"] in CODES
        and isinstance(row["version"], str)
        and re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", row["version"])
    )


def records(data):
    result = []
    items = data.get("records", [])
    if isinstance(items, list):
        for item in items:
            if valid(item) and item not in result:
                result.append(item)
    return result[-50:]


def record(path, code, host, version):
    row = dict(version=version, platform=PLATFORMS.get(host), code=code)
    if not valid(row):
        return False
    workspace.access(path.parent, write=True)
    with maintenance.edit(path.parent / "diagnostics.json") as data:
        prefs = workspace.prefs(path)
        items = records(data)
        if not prefs.get("diagnostics", True) or row in items:
            return False
        data.clear()
        data["records"] = (items + [row])[-50:]
    return prefs.get("invitations", True)


def unexpected(path, operation):
    try:
        from updates import current_version

        host = (
            "worker"
            if os.environ.get("MEW_DAILY_WORKER") == "1"
            else os.environ.get("MARATHON_COACH_HOST")
        )
        code = next((key for key, ops in CODES.items() if operation in ops), "MEW-SYS-001")
        return code if record(path, code, host, current_version()) else None
    except (ValueError, TypeError, CoachError, OSError, ImportError):
        return None


FORM = "https://docs.google.com/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform"
ISSUE = "https://github.com/zitotw/Run-with-Mew/issues/new"
# Only these four optional fields can enter a URL. Contact fields are manual.
ENTRIES = {"summary": "1711039267", "version": "2029819316", "platform": "707018345", "code": "1290606395"}
FEEDBACK_MENU = "coach_settings feedback"
# Defence in depth for an already redacted product summary. This cannot detect all personal text.
PRIVATE = re.compile(
    r"[@<>]|https?://|www\.|(?:\d[-. ()]?){9}|/(?:Users|home|private|var)/|[A-Z]:\\|"
    r"(?:password|passwd|secret|token|bearer|api[_ -]?key|密碼|權杖|驗證碼)\s*[:= ]|"
    r"(?:gh[pousr]_|github_pat_|sk-)[\w-]{8,}|[a-z0-9_-]{32,}|"
    r"\d{7,}|\d{1,3}\.\d+\s*[,， ]\s*-?\d{1,3}\.\d+|"
    r"\d\s*(?:公里|公尺|千米|心跳|步/分|km\b|bpm\b)|\d{1,2}:\d{2}|\d{4}[-/]\d{1,2}[-/]\d",
    re.IGNORECASE,
)


def feedback(args):
    """Build a preview or link in memory only. No network, user profile, history or file writes."""
    from updates import current_version

    host = platform_policy.current()
    check(host in maintenance.HOSTS and platform_policy.feedback_request("coach_settings", args),
          "Use the product feedback action in this desktop app.")
    channel = args.get("channel", "form")
    approved = args.get("confirmed", False)
    check(channel in ("form", "github_public") and type(approved) is bool, "Invalid feedback options.")
    summary = args.get("summary", "")
    check(isinstance(summary, str) and len(summary) <= 500 and (not summary or summary.isprintable())
          and not PRIVATE.search(unicodedata.normalize("NFKC", summary)),
          "Use a short, de-identified product summary or give the blank form link.")
    fields = dict(version=current_version(), platform=PLATFORMS[host])
    if summary.strip():
        fields["summary"] = summary.strip()
    if "code" in args:
        check(isinstance(args["code"], str) and args["code"] in CODES, "Use a known diagnostic code or omit it.")
        fields["code"] = args["code"]
    public = channel == "github_public"
    url = ISSUE if public else FORM + "?usp=dialog"
    if approved:
        if public:
            body = "\n\n".join(fields[k] for k in ("summary", "version", "platform", "code") if k in fields)
            url = ISSUE + "?" + urlencode(dict(title="Coach Mew feedback", body=body))
        else:
            params = {"entry." + ENTRIES[k]: value for k, value in fields.items()}
            url = FORM + "?" + urlencode({"usp": "pp_url", **params})
        instructions = "Runner reviews and submits. Do not open or post automatically."
    else:
        instructions = (
            "Show these fields. Offer the blank link or ask to prefill this destination. "
            "Values can remain in URL history. "
        )
        if public:
            instructions += "Use github_public only on request and warn that the issue and account will be public."
        else:
            instructions += (
                "All form fields are optional. Contacts are manual. "
                "Label code as 診斷代碼 (diagnosis code). Leave it blank if no code was supplied."
            )
    return dict(
        status="link_ready" if approved else "preview", submitted=False, channel=channel,
        public=public, url=url, fields=fields, next=instructions,
    )


def manage(plan, args):
    action = args.get("action", "show")
    if action == "feedback":
        return feedback(args)
    prefs = plan.preferences
    file = plan.path.parent / "diagnostics.json"
    if action == "clear":
        check(args.get("confirmed") is True, "Confirm clearing local diagnostics")
        with maintenance.edit(file, reset=True):
            pass
        return dict(status="cleared")
    if action == "reports":
        return dict(
            reports=[
                "v{version} | {platform} | {code}".format(**row)
                for row in records(maintenance.read(file))
            ]
        )
    if action == "change":
        changes = {k: v for k, v in args.items() if k in ("race_weather", "diagnostics", "invitations")}
        check(
            changes and len(args) == len(changes) + 1 and all(type(v) is bool for v in changes.values()),
            "Choose only settings to change",
        )
        plan.set_preferences(**changes)
        return dict(status="saved", settings=changes)
    if action == "language":
        from daily import language_tag

        language = language_tag(args["language"])
        config = plan.s.get("daily")
        if config and config.get("language") != language:
            config = dict(config, language=language)
            plan.set_preferences(daily=config)
            plan.s["daily"] = config
        return dict(status="saved" if config else "needs_setup")
    check(action == "show" and set(args) <= {"action"}, "Unknown settings action")
    from daily import settings_view

    access = platform_policy.role(plan.path.parent)
    if not access["can_plan"]:
        return dict(planning=access, briefing=settings_view(plan), feedback=FEEDBACK_MENU)
    from garmin import AUTH

    return dict(
        planning=access,
        training={
            "tool": "runner_profile",
            "races": len(plan.s["races"]),
            "method": bool(plan.s.get("method")),
        },
        garmin=dict(
            session_saved=(AUTH / "garmin_tokens.json").is_file(),
            publishing=plan.s["auto"],
            review_required=bool(plan.s.get("publication_paused")),
        ),
        briefing=settings_view(plan),
        race_weather=prefs.get("race_weather", True),
        more=dict(
            data="runner_data",
            feedback=FEEDBACK_MENU,
            updates="coach_status versions",
            diagnostics=prefs.get("diagnostics", True),
            invitations=prefs.get("invitations", True),
        ),
    )
