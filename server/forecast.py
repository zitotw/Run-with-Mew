"""Bounded, fixed-provider weather clients. All timestamps leaving this module carry a zone."""

from datetime import datetime, timezone, timedelta
import json
from math import isfinite
import re
from statistics import mean, median
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from publish import check

FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "dew_point_2m",
    "apparent_temperature",
    "precipitation",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "shortwave_radiation",
    "cloud_cover",
)
PROVIDERS = {
    "ensemble": "https://ensemble-api.open-meteo.com/v1/ensemble",
    "seasonal": "https://seasonal-api.open-meteo.com/v1/seasonal",
    "archive": "https://archive-api.open-meteo.com/v1/archive",
    "TW": "https://www.cwa.gov.tw/Data/js/week/ChartData_Week_County_T.js",
    "JP": "https://www.jma.go.jp/bosai/forecast/data/forecast/",
    "HK": "https://data.weather.gov.hk/weatherAPI/opendata/weather.php",
    "US": "https://api.weather.gov/points/",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, params=None, *, text=False):
    if params:
        url += "?" + urlencode(params)
    req = Request(url, headers={"User-Agent": "Coach-Mew (https://github.com/zitotw/Run-with-Mew)"})
    limit = 24 * 1024 * 1024
    with build_opener(NoRedirect()).open(req, timeout=6) as response:
        raw = response.read(limit + 1)
    check(len(raw) <= limit, "Weather response too large")
    return raw.decode("utf-8-sig") if text else json.loads(raw)


def values(seq):
    return [x for x in seq if type(x) in (int, float) and isfinite(x)]


def spread(items):
    items = sorted(values(items))
    if not items:
        return None
    n = len(items)
    return dict(
        n=n,
        mean=round(mean(items), 2),
        median=round(median(items), 2),
        p10=items[int((n - 1) * 0.1)],
        p90=items[int((n - 1) * 0.9)],
        low=items[0],
        high=items[-1],
    )


def members(table, field, indices):
    for key, series in table.items():
        if key == field or key.startswith(field + "_member"):
            row = values(series[i] for i in indices)
            if row and len(row) == len(indices):
                yield row


def aggregate(table, indices, fields):
    data = {}
    for key in fields:
        rows = list(members(table, key, indices))
        if not rows:
            continue
        if key in ("precipitation", "precipitation_sum"):
            amounts = [sum(row) for row in rows]
            data["rain_member_fraction"] = round(sum(x > 0 for x in amounts) / len(amounts), 3)
            metric = amounts
        elif key == "wind_direction_10m":
            # Modes across compass sectors avoid averaging northerlies as southerlies.
            from collections import Counter

            data["wind_sector_deg"] = (
                Counter(round(x / 45) % 8 for r in rows for x in r).most_common(1)[0][0] * 45
            )
            continue
        else:
            metric = [max(row) if "gusts" in key else mean(row) for row in rows]
        stats = spread(metric)
        data[key] = {k: round(v, 2) for k, v in stats.items() if k not in ("low", "high", "mean")}
    return data


def coordinates(race):
    return dict(latitude=round(race["latitude"], 2), longitude=round(race["longitude"], 2))


def ensemble(race, start, end, model):
    data = request(
        PROVIDERS["ensemble"],
        dict(
            **coordinates(race),
            models=model,
            hourly=",".join(FIELDS),
            timeformat="unixtime",
            start_date=str(start.astimezone(timezone.utc).date()),
            end_date=str(end.astimezone(timezone.utc).date()),
        ),
    )
    table = data["hourly"]
    groups = []
    for i, t in enumerate(table["time"]):
        if t < end.timestamp() and t + 3600 > start.timestamp():
            hour = aggregate(table, [i], FIELDS)
            if hour.get("temperature_2m", {}).get("n", 0) > 1:
                groups.append(dict(time=datetime.fromtimestamp(t, start.tzinfo).isoformat(), **hour))
    count = sum(1 for t in range(int(start.timestamp() // 3600) * 3600, int(end.timestamp()), 3600))
    return dict(
        source=model,
        kind="ensemble",
        status="complete" if len(groups) == count else "partial" if groups else "outside_horizon",
        url=PROVIDERS["ensemble"],
        hours=groups,
        units=data.get("hourly_units", {}).get("temperature_2m", "°C"),
        summary=spread([row["temperature_2m"]["median"] for row in groups]),
    )


def weekly(race, start):
    data = request(
        PROVIDERS["seasonal"],
        dict(
            **coordinates(race),
            models="ecmwf_ec46",
            forecast_days=46,
            timezone=race["timezone"],
            daily="temperature_2m_mean,precipitation_sum",
        ),
    )
    table = data["daily"]
    monday = start.date() - timedelta(days=start.weekday())
    indices = [i for i, t in enumerate(table["time"]) if str(monday) <= t < str(monday + timedelta(days=7))]
    result = aggregate(table, indices, ["temperature_2m_mean", "precipitation_sum"])
    return dict(
        source="ecmwf_ec46",
        kind="week_only",
        url=PROVIDERS["seasonal"],
        status="complete" if len(indices) == 7 and result else "partial" if result else "outside_horizon",
        dates=[table["time"][i] for i in indices],
        **result,
    )


def taiwan(region, start, now):
    check(re.fullmatch(r"[0-9]{2,5}", region), "Use the CWA county code")
    # Parse only fixed data fields. Never execute the downloaded script.
    raw = request(PROVIDERS["TW"], text=True)
    issued = re.search(r"IssuedTime_Week\s*=\s*'([0-9/: ]+)'", raw)[1]
    dates = re.findall(r"'(\d\d/\d\d)\(", raw)[:7]
    date_key = start.strftime("%m/%d")
    issue = min(
        (
            datetime.strptime(str(y) + "/" + issued, "%Y/%m/%d %H:%M").replace(tzinfo=start.tzinfo)
            for y in (now.year - 1, now.year, now.year + 1)
        ),
        key=lambda t: abs((t - now).total_seconds()),
    )
    check(timedelta(0) <= now - issue <= timedelta(hours=36) and date_key in dates, "Stale CWA forecast")
    row = re.search(r"'" + region + r"'\s*:\s*\{\s*'C'\s*:\s*\{([^}]+)", raw)[1]

    def extract(label):
        seq = json.loads(re.search("'" + label + r"'\s*:\s*(\[[-0-9, .]+\])", row)[1])
        return seq[dates.index(date_key)]

    return dict(
        source="CWA",
        url=PROVIDERS["TW"],
        issued=issue.isoformat(),
        low_c=extract("Low"),
        high_c=extract("High"),
    )


def local(race, start, end, now):
    region = race.get("weather_region", "")
    code, _, area = region.partition(":")
    if code == "TW":
        result = taiwan(area, start, now)
    elif code == "JP":
        office, _, district = area.partition(":")
        check(re.fullmatch("[0-9]{6}", office), "Use JMA office code")
        url = PROVIDERS["JP"] + office + ".json"
        report = request(url)[-1]
        rows = report["timeSeries"][0]
        index = next(i for i, t in enumerate(rows["timeDefines"]) if t[:10] == str(start.date()))
        candidates = [
            r
            for r in rows["areas"]
            if r["area"]["code"] == district or (not district and len(rows["areas"]) == 1)
        ]
        check(len(candidates) == 1, "JMA district required")
        r = candidates[0]
        result = dict(
            source="JMA",
            url=url,
            issued=report["reportDatetime"],
            rain_percent=r["pops"][index] or None,
            weather_code=r["weatherCodes"][index],
        )
    elif code == "HK":
        url = PROVIDERS["HK"]
        report = request(url, dict(dataType="fnd", lang="en"))
        r = next(r for r in report["weatherForecast"] if r["forecastDate"] == start.strftime("%Y%m%d"))
        result = dict(
            source="HKO",
            url=url,
            issued=report["updateTime"],
            low_c=r["forecastMintemp"]["value"],
            high_c=r["forecastMaxtemp"]["value"],
            rain_category=r.get("PSR"),
        )
    elif code == "US":
        url = PROVIDERS["US"] + str(round(race["latitude"], 2)) + "," + str(round(race["longitude"], 2))
        target = request(url)["properties"]["forecastHourly"]
        check(
            urlsplit(target).netloc == "api.weather.gov"
            and target.startswith("https://api.weather.gov/gridpoints/"),
            "Unexpected station",
        )
        report = request(target)["properties"]
        rows = [
            r
            for r in report["periods"]
            if datetime.fromisoformat(r["startTime"]) < end and datetime.fromisoformat(r["endTime"]) > start
        ]
        check(rows, "No forecast for selected hours")
        temps = [
            round((r["temperature"] - 32) * 5 / 9, 1) if r["temperatureUnit"] == "F" else r["temperature"]
            for r in rows
        ]
        result = dict(
            source="NWS", url=target, issued=report["updated"], period="hourly", temperatures_c=temps
        )
    else:
        return dict(status="local_source_needed", kind="local")
    issued = datetime.fromisoformat(result["issued"])
    check(
        issued.utcoffset() is not None and timedelta(0) <= now - issued <= timedelta(hours=36),
        "Local forecast is stale or undated",
    )
    result.update(kind="local", status="available", date=str(start.date()))
    result.setdefault("period", "day")
    return result
