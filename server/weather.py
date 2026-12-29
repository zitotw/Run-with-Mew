"""Shared race calendar, forecasts and race climate."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from statistics import mean
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import forecast
import maintenance
import planning
from publish import check

MILESTONES = (42, 28, 21, 14, 10, 7, 5, 3, 2, 1, 0)
MODELS = ("ecmwf_ifs025", "gfs_seamless", "icon_seamless")


def event(race):
    start = planning.local_start(race)
    end = (start.astimezone(timezone.utc) + timedelta(minutes=race["expected_minutes"])).astimezone(
        start.tzinfo
    )
    return start, end


def key(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def cache(plan):
    return plan.path.parent / "weather.json"


def attempt(fn):
    try:
        return fn()
    except Exception:
        # A provider can be offline, change schema or return partial data.
        return None


def archive(cell, first, last):
    return forecast.request(
        forecast.PROVIDERS["archive"],
        dict(
            latitude=cell[0],
            longitude=cell[1],
            start_date=str(first),
            end_date=str(last),
            hourly="temperature_2m,precipitation",
            models="era5",
            timeformat="unixtime",
        ),
    )["hourly"]


def window(table, start, end):
    indexes = [i for i, t in enumerate(table["time"]) if t < end.timestamp() and t + 3600 > start.timestamp()]
    n = int((end.timestamp() - 1) // 3600 - start.timestamp() // 3600) + 1
    temp = forecast.values(table["temperature_2m"][i] for i in indexes)
    rain = forecast.values(table["precipitation"][i] for i in indexes)
    if n > 0 and len(temp) == len(rain) == n:
        return round(mean(temp), 2), round(sum(rain), 2)


def anniversary(start, year):
    try:
        return start.replace(year=year)
    except ValueError:
        return start.replace(year=year, day=28)


def season(cell, start, duration, year):
    centre = anniversary(start, year)
    table = archive(cell, centre.date() - timedelta(days=9), centre.date() + timedelta(days=11))
    samples = []
    for offset in range(-7, 8):
        first = (centre + timedelta(days=offset)).astimezone(timezone.utc)
        sample = window(table, first, first + duration)
        if sample:
            samples.append(sample)
    return samples


def climate(data, race, start, today, *, batch=30):
    cell = [round(race[k], 2) for k in ("latitude", "longitude")]
    days = timedelta(minutes=race["expected_minutes"])
    fingerprint = key([cell, start.strftime("%m-%dT%H:%M"), race["timezone"], race["expected_minutes"]])
    history = data.setdefault("climate", {}).setdefault(fingerprint, {})
    last = min(today.year, start.year - 1)
    if anniversary(start, last).date() + timedelta(days=15) >= today:
        last -= 1
    years = [str(last - i) for i in range(30)]
    missing = [y for y in years if not history.get(y)]

    def fetch(y):
        return y, attempt(lambda: season(cell, start, days, int(y)))

    if missing and batch:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for year, rows in pool.map(fetch, missing[:batch]):
                if rows:
                    history[year] = rows
    report = dict(source="ERA5", kind="historical_reanalysis", url=forecast.PROVIDERS["archive"])
    for count in (30, 10, 5):
        period = years[:count]
        rows = [row for y in period for row in history.get(y, [])]
        report[str(count)] = dict(
            years=[period[-1], period[0]],
            samples=len(rows),
            missing_years=[y for y in period if not history.get(y)],
            expected=len(period) * 15,
            temperature_c=forecast.spread([t for t, r in rows]),
            precipitation_mm=forecast.spread([r for t, r in rows]),
            historical_wet_fraction=round(sum(r > 0 for t, r in rows) / len(rows), 3) if rows else None,
        )
    return report


def event_identity(race):
    return key(
        [
            race.get(k)
            for k in (
                "date",
                "start_time",
                "start_fold",
                "timezone",
                "expected_minutes",
                "latitude",
                "longitude",
                "weather_region",
            )
        ]
    )


def local_evidence(plan, race, args):
    source = args["url"]
    host = urlsplit(source).hostname
    check(
        urlsplit(source).scheme == "https" and host and not urlsplit(source).username and len(source) < 512,
        "Provide the public source URL",
    )
    start, end = event(race)
    issued = datetime.fromisoformat(args["issued"])
    until = datetime.fromisoformat(args["valid_until"])
    first = datetime.fromisoformat(args["valid_from"])
    now = datetime.now(timezone.utc)
    check(
        all(t.utcoffset() is not None for t in (issued, first, until))
        and issued <= now
        and first < until
        and issued < until
        and first < end
        and until > start
        and now < until,
        "Use a dated bulletin covering the race window",
    )
    family = args["family"].strip().lower()
    check(family and len(family) < 80 and len(args["summary"]) < 1200, "Invalid bulletin")
    record = dict(
        event_key=event_identity(race),
        source=host,
        kind="local",
        status="reported_by_host",
        family=family,
        url=source,
        issued=args["issued"],
        summary=args["summary"],
        valid_from=args["valid_from"],
        valid_until=args["valid_until"],
        official_warning=args.get("official_warning", False),
    )
    with maintenance.edit(cache(plan)) as data:
        rows = data.setdefault("bulletins", {}).setdefault(race["race_id"], {})
        rows[host] = record
        data.get("events", {}).pop(race["race_id"], None)
    return dict(status="recorded", source=host)


def family(name):
    norm = name.lower()
    for group, aliases in {
        "gfs": ("gfs", "gefs"),
        "ecmwf": ("ecmwf", "ifs", "ec46"),
        "icon": ("icon",),
        "jma": ("jma", "jma.go.jp"),
        "cwa": ("cwa", "cwa.gov.tw"),
        "hko": ("hko", "weather.gov.hk"),
        "nws": ("nws", "weather.gov"),
    }.items():
        if any(alias in norm for alias in aliases):
            return group
    return norm


def forecasts(race, start, end, now, days, count):
    if days > 42:
        return []
    if days > 14:
        return [
            attempt(lambda: forecast.weekly(race, start)) or dict(source="ecmwf_ec46", status="unavailable")
        ]

    def get(model):
        if model == "local":
            return attempt(lambda: forecast.local(race, start, end, now)) or dict(
                kind="local", source=race.get("weather_region"), status="unavailable"
            )
        return attempt(lambda: forecast.ensemble(race, start, end, model)) or dict(
            source=model, status="unavailable"
        )

    names = list(MODELS[: min(count, 3 if days <= 7 else 2)]) + ["local"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(get, names))


def report(plan, race, now, *, manual=False, models=2, include_history=False):
    row = _report(plan, race, now, manual=manual, models=models, include_history=include_history)
    if "checked" in row:
        # A cached forecast can outlive a revised target or strategy.
        state = maintenance.read(cache(plan))
        row["strategy_history"] = state.get("strategies", {}).get(race["race_id"], [])[-5:]
        row["goal"] = race.get("goal") or plan.s.get("goal")
    return row


def _report(plan, race, now, *, manual=False, models=2, include_history=False):
    check(type(models) is int and 1 <= models <= 3, "Choose one to three global models")
    rid = race["race_id"]
    result = dict(race_id=rid, name=race["name"], role=race["role"], date=race["date"])
    required = ["latitude", "longitude", "timezone", "start_time", "expected_minutes"]
    missing = [k for k in required if k not in race]
    if missing:
        return dict(result, status="setup_needed", missing=missing)
    start, end = event(race)
    now = now.astimezone(start.tzinfo)
    days = (start.date() - now.date()).days
    if now.timestamp() >= start.timestamp():
        return dict(result, status="started_or_finished")
    step = min((i for i in MILESTONES if i >= days), default="climate")
    signature = key([event_identity(race), models])
    with maintenance.edit(cache(plan)) as data:
        events = data.setdefault("events", {})
        old = events.get(rid, {})
        if old.get("signature") != signature:
            old = {}
        elapsed = now.timestamp() - old.get("timestamp", 0)
        config = plan.s.get("daily") or {}
        home_tz = now.tzinfo
        if plan.s.get("daily"):
            from pathlib import Path

            zone = str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2]
            if zone:
                home_tz = ZoneInfo(zone)
        local = now.astimezone(home_tz)
        next_run = (local + timedelta(days=1)).replace(
            hour=config.get("hour", 4), minute=config.get("minute", 0), second=0, microsecond=0
        )
        early = start.timestamp() <= next_run.timestamp()

        final = days == 0 and start.timestamp() - now.timestamp() < 4 * 3600
        slot = str(step) + ("-final" if final else "")
        failed = old.get("result", {}).get("status") == "forecast_incomplete"
        cached = old.get("slot") == slot and elapsed >= 0 and (elapsed < 3600 or not (manual or failed))
        if cached and not include_history:
            return dict(
                old["result"],
                cached=True,
                days=days,
                race_morning=early or final,
                notify=days <= 3 or early or (old["result"].get("notify", False) and elapsed < 3600),
                name=race["name"],
                role=race["role"],
            )
        # Limit catch-up work in the background. A directed request can fill all missing seasons.
        # Race-day/weekly forecasts take priority over historical downloads in a briefing.
        batch = 30 if manual or include_history else (3 if days > 42 else 0)
        climate_report = climate(data, race, start, now.date(), batch=batch)
        if cached:
            old["result"]["climate"] = climate_report
            return dict(old["result"], cached=True, days=days, role=race["role"], name=race["name"])
        sources = forecasts(race, start, end, now, days, models)
        for source in sources:
            source["retrieved_at"] = now.isoformat()
        local = [r for r in sources if r.get("kind") == "local" and r["status"] == "available"]
        families = {
            family(r["source"])
            for r in sources
            if r.get("source") and r.get("status") in ("complete", "partial", "available")
        }
        for row in data.get("bulletins", {}).get(rid, {}).values():
            if row.get("event_key") != event_identity(race):
                continue
            if len(local) >= 3 or family(row["family"]) in families:
                continue
            if (
                datetime.fromisoformat(row["valid_until"]) <= start
                or datetime.fromisoformat(row["valid_from"]) >= end
            ):
                continue
            families.add(family(row["family"]))
            local.append(row)
            sources.append(row)
        stats = [
            r["summary"]["median"]
            for r in sources
            if r.get("kind") == "ensemble" and r.get("summary") and r["status"] == "complete"
        ]
        prior = old.get("result", {}).get("median_c")
        typical = mean(stats) if stats else None
        change = round(typical - prior, 1) if typical is not None and prior is not None else None
        difference = round(max(stats) - min(stats), 1) if len(stats) > 1 else None
        warning = any(r.get("official_warning") for r in local)
        notify = early or days <= 3 or warning or abs(change or 0) >= 3 or (difference or 0) >= 3
        valid = any(r.get("status") in ("available", "complete", "reported_by_host") for r in sources)
        result.update(
            status="history_only" if not sources else "available" if valid else "forecast_incomplete",
            checked=now.isoformat(),
            start=start.isoformat(),
            end=end.isoformat(),
            days=days,
            slot=slot,
            climate=climate_report,
            sources=sources,
            local_sources=len(local),
            median_c=typical,
            between_model_c=difference,
            change_c=change,
            official_warning=warning,
            notify=notify,
            race_morning=early or final,
        )
        if not valid and old.get("result"):
            previous = old["result"]
            if previous.get("last_available"):
                result["last_available"] = previous["last_available"]
            elif previous["status"] == "available":
                result["last_available"] = dict(at=previous["checked"], temperature_c=prior, stale=True)
        events[rid] = dict(timestamp=now.timestamp(), slot=slot, signature=signature, result=result)
        return result


def record_strategy(plan, race, choice):
    check(
        all(
            isinstance(choice.get(k), str) and choice[k].strip() and len(choice[k]) <= 1000
            for k in ("advice", "reason", "checked")
        ),
        "A short recommendation and explanation are required",
    )
    rid = race["race_id"]
    with maintenance.edit(cache(plan)) as data:
        event_row = data.get("events", {}).get(rid, {})
        result = event_row.get("result", {})
        check(
            event_row.get("signature") in {key([event_identity(race), n]) for n in (1, 2, 3)}
            and result.get("checked") == choice["checked"],
            "Recheck the current forecast and event",
        )
        log = data.setdefault("strategies", {}).setdefault(rid, [])
        details = dict(
            checked=choice["checked"],
            goal=race.get("goal") or plan.s.get("goal"),
            advice=choice["advice"],
            reason=choice["reason"],
            date=race["date"],
            evidence=result["status"],
            median_c=result.get("median_c"),
        )
        if not log or any(log[-1].get(k) != v for k, v in details.items()):
            log.append(dict(details, recorded=maintenance.stamp()))
        return dict(status="recorded", race_id=rid, revision=len(log))


def race_weather(plan, args):
    if not getattr(plan,'preferences',{}).get('race_weather',True):
        return dict(status='disabled')
    entries = planning.races(plan.s)
    race = next((r for r in entries if r["race_id"] == args.get("race_id")), None)
    if not args.get("race_id"):
        race = planning.primary(entries)
    check(race, "Select a race from runner_week")
    if args.get("strategy"):
        check(not args.get("bulletin"), "Save the source before recording a recommendation")
        return record_strategy(plan, race, args["strategy"])
    if args.get("bulletin"):
        return local_evidence(plan, race, args["bulletin"])
    return report(
        plan,
        race,
        datetime.now(timezone.utc),
        manual=True,
        models=args.get("models", 2),
        include_history=True,
    )


def recent_briefing(plan, current):
    """Read completed races after a worker timeout. Never wait for another weather writer."""
    messages = []
    events = maintenance.read(cache(plan)).get("events", {})
    for race in planning.races(plan.s):
        entry = events.get(race["race_id"], {})
        if entry.get("signature") != key([event_identity(race), 2]):
            continue
        if not 0 <= current.timestamp() - entry["timestamp"] < 3600:
            continue
        row = entry["result"]
        if row.get("notify") and current < datetime.fromisoformat(row["start"]):
            messages.append(
                dict(row, name=race["name"], role=race["role"], cached=True, other_queries_incomplete=True)
            )
    return sorted(messages, key=lambda r: (r["role"] != "primary", r["date"])) or None


def briefing(plan, current):
    if not getattr(plan,'preferences',{}).get('race_weather',True):
        return []
    messages = []
    races = sorted(planning.races(plan.s), key=lambda r: (r["role"] != "primary", r["date"]))
    for race in races:
        if "timezone" not in race or "start_time" not in race:
            continue
        row = attempt(lambda race=race: report(plan, race, current))
        if not row:
            continue
        if row.get("notify"):
            messages.append(row)
    return messages
