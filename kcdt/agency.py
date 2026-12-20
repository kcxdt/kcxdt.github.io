"""Official US calendar and released BLS observations. Never infer an actual from a forecast."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from zoneinfo import ZoneInfo

import requests


NY = ZoneInfo("America/New_York")
BEA = "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics"
BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
AGENT = {"User-Agent": "KCDT research https://github.com/kcxdt/kcxdt.github.io"}
INDEX = {"import price index": ("EIUIR", "EIUIR"), "export price index": ("EIUIQ", "EIUIQ"),
         "cpi": ("CUSR0000SA0", "CUUR0000SA0"),
         "core cpi": ("CUSR0000SA0L1E", "CUUR0000SA0L1E"),
         "ppi": ("WPSFD4", "WPUFD4"), "core ppi": ("WPSFD49104", "WPUFD49104")}
JOBS = {"nonfarm payrolls", "non-farm payrolls", "nonfarm payrolls change"}
ERRORS = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, InvalidOperation, OverflowError)


def bea_events(raw, days):
    """Use only timed national releases, not all-day dates, state or county reports."""
    events = {}
    for part in re.sub(r"\r?\n[ \t]", "", raw).split("BEGIN:VEVENT")[1:]:
        fields = {}
        for line in part.split("END:VEVENT")[0].splitlines():
            key, _, val = line.partition(":")
            fields[key.split(";")[0]] = val.strip()
        if fields.get("STATUS") == "CANCELLED":
            continue
        summary = fields.get("SUMMARY", "").replace("\\,", ",")
        if re.match(r"^(GDP|Gross Domestic Product)[ ,(].*Estimate", summary, re.I):
            group = "GDP"
        elif summary.startswith("Personal Income and Outlays,"):
            group = "Personal Income"
        else:
            continue
        try:
            utc = datetime.strptime(fields["DTSTART"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (ValueError, KeyError):
            continue
        day = utc.astimezone(NY).date().isoformat()
        if day in days:
            events[day, group] = utc.strftime("%Y-%m-%dT%H:%MZ")
    return events


def merge_schedule(rows, events, checked):
    for (day, group), stamp in events.items():
        # Related series in the same BEA release use its time, never its value.
        related = ({"personal spending", "core pce price index", "pce price index"}
                   if group == "Personal Income" else {"gdp price index", "gdp sales", "core pce prices", "pce prices"})
        for row in rows:
            if (row.get("d") == day and (row.get("e") or "").lower() in related
                    and row.get("u") == stamp and not row.get("a")):
                row.update(schedule="BEA", scheduleAt=checked)
        matches = [r for r in rows if r["d"] == day and r["e"] == group]
        if matches:
            for row in matches:
                # Calendar releases with an actual already attached must never
                # be pushed into the future by a changed release time.
                if not row.get("a") or stamp == row.get("u"):
                    row.update(u=stamp, schedule="BEA", scheduleAt=checked)
        else:
            rows.append(dict(d=day, u=stamp, e=group, imp=3, schedule="BEA", scheduleOnly=True, scheduleAt=checked,
                             a=None, c=None, p=None, checkedAt=checked, src="https://www.bea.gov/news/schedule/full"))


BILLS_URL = "https://www.treasurydirect.gov/TA_WS/securities/announced?format=json&type=Bill"
BILL_NAMES = {"4-Week": "4-Week", "8-Week": "8-Week", "13-Week": "3-Month",
              "26-Week": "6-Month", "52-Week": "52-Week"}


def bill_schedule(rows, days, announcements, now):
    """Verify auction times separately from forecasts and high rates. Only unique US bill terms."""
    times = {}
    for item in announcements:
        if (not isinstance(item, dict) or item.get("securityType") != "Bill"
                or not isinstance(item.get("competitiveAuctionCloseDate"), str)):
            continue
        term = BILL_NAMES.get(item.get("securityTerm"))
        day = (item.get("competitiveAuctionCloseDate") or "")[:10]
        if not term or day not in days or day < now.astimezone(NY).date().isoformat():
            continue
        try:
            at = datetime.strptime(day + " " + item["competitiveAuctionCloseTime"], "%Y-%m-%d %I:%M %p")
        except (KeyError, TypeError, ValueError):
            continue
        utc = at.replace(tzinfo=NY).astimezone(timezone.utc)
        times.setdefault((day, term + " Bill Auction"), set()).add(utc.strftime("%Y-%m-%dT%H:%MZ"))
    checked = now.astimezone(timezone.utc).isoformat()
    for (day, name), stamps in times.items():
        if len(stamps) != 1:
            continue
        stamp = next(iter(stamps))
        matches = [r for r in rows if r.get("d") == day and r.get("e") == name]
        if len(matches) == 1 and not matches[0].get("a"):
            matches[0].update(u=stamp, schedule="Treasury", scheduleAt=checked)
        elif not matches:
            rows.append(dict(d=day, u=stamp, e=name, schedule="Treasury", scheduleAt=checked, scheduleOnly=True,
                             a=None, c=None, p=None, checkedAt=checked, src=BILLS_URL))


def series_request(row, now):
    if row.get("hol") or row.get("unconf") or not row.get("u"):
        return
    stamp = datetime.fromisoformat(row["u"].replace("Z", "+00:00"))
    if not stamp.tzinfo or stamp > now or stamp.astimezone(NY).date().isoformat() != row["d"]:
        return
    ref = re.fullmatch(r"(\d{4}) 年 (\d{1,2}) 月", row.get("ref") or "")
    if not ref or not 1 <= int(ref[2]) <= 12:
        return
    month = 12 * int(ref[1]) + int(ref[2]) - 1
    if month != stamp.year * 12 + stamp.month - 2:
        return
    name = row["e"].lower().strip()
    if name in INDEX and row.get("per") in ("按月", "按年"):
        annual = row["per"] == "按年"
        return INDEX[name][int(annual)], month, 12 if annual else 1
    if name == "unemployment rate":
        return "LNS14000000", month, 0
    if name in JOBS:
        return "CES0000000001", month, 1


def observations(payload):
    if payload.get("status") != "REQUEST_SUCCEEDED":
        return {}
    out = {}
    for series in payload["Results"]["series"]:
        values = {}
        for point in series["data"]:
            if not re.fullmatch("M(0[1-9]|1[0-2])", point["period"]):
                continue
            month = 12 * int(point["year"]) + int(point["period"][1:]) - 1
            try:
                value = Decimal(str(point["value"]))
            except InvalidOperation:
                continue
            if value.is_finite():
                values[month] = value
        out[series["seriesID"]] = values
    return out


def actual(request, series):
    code, month, delta = request
    values = series.get(code) or {}
    if month not in values or month - delta not in values:
        return
    current, prior = values[month], values[month-delta]
    if code == "CES0000000001":
        return f"{current - prior:f}K"
    if not delta:
        return f"{current:f}%"
    if prior <= 0 or current <= 0:
        return
    pct = ((current - prior) * 100 / prior).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{pct or Decimal('0.0')}%"


def enhance(rows, days, now, previous=()):
    checked = now.astimezone(timezone.utc).isoformat()
    try:
        response = requests.get(BEA, headers=AGENT, timeout=(3, 6))
        response.raise_for_status()
        text = response.content.decode("utf-8-sig")
        if "BEGIN:VEVENT" not in text:
            raise ValueError("invalid BEA calendar")
        merge_schedule(rows, bea_events(text, days), checked)
    except ERRORS as exc:
        print("BEA schedule deferred:", type(exc).__name__)
        present = {(r["d"], r["e"]) for r in rows}
        for old in previous:
            key = old.get("d"), old.get("e")
            if old.get("scheduleOnly") and old.get("schedule") == "BEA" and key[0] in days and key not in present:
                rows.append(dict(old, retained=True))
                present.add(key)
    if not rows or any((r.get("e") or "").endswith("Bill Auction") and not r.get("a") for r in rows) or any(
            r.get("schedule") == "Treasury" for r in previous):
        try:
            response = requests.get(BILLS_URL, headers=AGENT, timeout=(2, 4))
            response.raise_for_status()
            bill_schedule(rows, days, response.json(), now)
        except ERRORS as exc:
            print("Treasury schedule deferred:", type(exc).__name__)
        present = {(r["d"], r["e"]) for r in rows}
        for old in previous:
            key = old.get("d"), old.get("e")
            if old.get("scheduleOnly") and old.get("schedule") == "Treasury" and key[0] in days and key not in present:
                rows.append(dict(old, retained=True))
                present.add(key)
    try:
        requests_by_row = [(row, series_request(row, now)) for row in rows]
        codes = sorted({req[0] for row, req in requests_by_row if req})
        if not codes:
            return
        # One slow response must not erase a verified actual on the next refresh.
        # Date, event, release time, reference month and adjustment must all match.
        def identity(row):
            return tuple(row.get(k) for k in ("d", "e", "u", "ref", "per"))
        saved = {identity(r): r for r in previous if r.get("official") == "BLS" and r.get("a")}
        for row, req in requests_by_row:
            old = saved.get(identity(row))
            if req and old and old.get("series") == req[0] and not row.get("a"):
                row.update(a=old["a"], official="BLS", series=req[0], checkedAt=old.get("checkedAt"))
        response = requests.post(BLS, headers=AGENT, json={"seriesid": codes}, timeout=(3, 7))
        response.raise_for_status()
        series = observations(response.json())
        for row, req in requests_by_row:
            if not req:
                continue
            value = actual(req, series)
            if value is None:
                continue
            # Keep original release numbers on revisions and unit mismatches.
            if row.get("a") and row["a"] != value:
                continue
            row.pop('retained', None)
            row.update(a=value, official="BLS", series=req[0], checkedAt=checked)
    except ERRORS as exc:
        print("BLS observation deferred:", type(exc).__name__)


def save_calendar(data, rows, now=None):
    """Track an attempted refresh separately from verifiable per-release timestamps."""
    at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    data["econ_checked"] = at.isoformat(timespec="seconds").replace("+00:00", "Z")
    if rows:
        data["econ"] = rows
    events = [r for r in data.get("econ", []) if not r.get("hol")]
    valid = []
    for r in events:
        try:
            t = datetime.fromisoformat(r["checkedAt"].replace("Z", "+00:00"))
            if t.tzinfo and t <= at:
                valid.append(t)
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
    data["econ_t"] = max(valid).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if valid else None
    data["econ_retained"] = sum(bool(r.get("retained")) or not rows for r in events)
