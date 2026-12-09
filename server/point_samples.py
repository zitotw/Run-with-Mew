"""Timer and sampling primitives shared with the mumu coach analysis."""
import bisect
import math

def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def good(x, low, high):
    return finite(x) and low <= x <= high


def active_intervals(events, start, end):
    """Require a known timer state; unknown time is never silently called active."""
    spans, current, warnings = [], None, []
    for e in sorted(events, key=lambda e: e["t"]):
        t = min(end, max(start, e["t"]))
        if e["type"] == "start":
            if current is None:
                current = t
            else:
                warnings.append("duplicate_timer_start")
        elif e["type"] in ("stop", "stop_all", "stop_disable", "stop_disable_all"):
            if current is not None and t > current:
                spans.append((current, t))
            current = None
        else:
            warnings.append("unhandled_timer_event")
    if current is not None and current < end:
        spans.append((current, end))
        warnings.append("timer_open_at_session_end")
    return spans, warnings


def prepare(rows):
    warnings, by_time = [], {}
    previous = None
    duplicates = conflicts = 0
    for row in rows:
        if not finite(row.get("t")):
            warnings.append("invalid_timestamp")
            continue
        if previous is not None and row["t"] < previous:
            warnings.append("nonmonotonic_input_timestamps")
        previous = row["t"]
        if row["t"] in by_time:
            duplicates += 1
            old = by_time[row["t"]]
            conflicting = set(old.get("conflicting_fields", []))
            for k in ("hr", "speed", "altitude", "distance"):
                if k in conflicting:
                    continue
                if finite(old.get(k)) and finite(row.get(k)) and old[k] != row[k]:
                    old[k] = None
                    conflicting.add(k)
                    conflicts += 1
                elif old.get(k) is None and finite(row.get(k)):
                    old[k] = row[k]
            old["conflicting_fields"] = sorted(conflicting)
        else:
            by_time[row["t"]] = dict(row)
    result = sorted(by_time.values(), key=lambda r: r["t"])
    if any(good(a.get("distance"), 0, 1e7) and good(b.get("distance"), 0, 1e7)
           and b["distance"] < a["distance"] for a, b in zip(result, result[1:])):
        warnings.append("distance_decreased")
    return result, sorted(set(warnings)), duplicates, conflicts


def pieces(rows, spans, max_gap):
    """Left-held sample over [t,next_t), <=max_gap; no carry across a timer restart."""
    result, times = [], [r["t"] for r in rows]
    for block, (start, end) in enumerate(spans):
        inside = times[bisect.bisect_right(times,start):bisect.bisect_left(times,end)]
        cuts = [start, *inside, end]
        for a, b in zip(cuts, cuts[1:]):
            i = bisect.bisect_right(times, a) - 1
            r = rows[i] if i >= 0 else None
            supported = r is not None and r["t"] >= start and b - r["t"] <= max_gap
            result.append({"start": a, "end": b, "seconds": b-a, "block": block,
                           "supported": supported,
                           **{k: r.get(k) if supported else None for k in ("hr", "speed", "altitude", "distance")}})
    return result


