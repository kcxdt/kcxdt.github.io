"""Searchable US listings, independent of screener eligibility."""
import csv
import io
import json
import re
from datetime import date, timedelta

import pandas as pd
import requests

from .fetch import NASDAQ_UA, _download

DIRECTORY = "https://www.nasdaqtrader.com/dynamic/SymDir/"
CALENDAR = "https://api.nasdaq.com/api/ipo/calendar"
COMMON = re.compile(r"\b(common (stock|shares?)|ordinary shares?|american depositary (shares?|receipts?))\b", re.I)
OTHER = re.compile(r"\b(warrants?|units?|rights|preferred|notes|debentures?|ETF|fund)\b", re.I)


# Nasdaq Trader DTN2026-28 confirms ANT. Bootstrap its date even when the monthly
# IPO calendar lags the symbol directory during the first deployment.
CONFIRMED = {"ANT": ("Anthropic", "2026-11-19", "https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-28")}


def symbol(value):
    value = (value or "").strip().upper().replace(".", "-")
    return value if re.fullmatch(r"[A-Z]{1,6}(?:-[A-Z])?", value) else None


def directory(text, key):
    if "File Creation Time:" not in text or key not in text.partition("\n")[0].split("|"):
        raise ValueError("incomplete listing file")
    out, etfs = {}, {}
    for row in csv.DictReader(io.StringIO(text), delimiter="|"):
        name = row.get("Security Name", "")
        ticker = symbol(row.get(key))
        if not ticker or row["Test Issue"] != "N" or not name:
            continue
        if row["ETF"] == "Y":
            etfs[ticker] = name
        elif COMMON.search(name) and not OTHER.search(name):
            out[ticker] = name
    if not out:
        raise ValueError("empty listing file")
    return out, etfs


def recover_upcoming(today, status, upcoming, published):
    """Only use a recently verified calendar month missing from this run."""
    old = published.get("ipoStatus") or {}
    dates = dict(old.get("lastVerified") or {})
    for month in old.get("months") or []:
        dates[month] = old.get("checked")
    current = status["months"]
    last = status.setdefault("lastVerified", {})
    months = {today.strftime("%Y-%m"), (today.replace(day=28) + timedelta(days=4)).strftime("%Y-%m")}
    for month in months - set(current):
        stamp = dates.get(month)
        if not isinstance(stamp, str) or not (today - timedelta(days=7)).isoformat() <= stamp <= today.isoformat():
            continue
        if month in last and last[month] >= stamp:
            continue
        recovered = {}
        for t, row in (published.get("listings") or {}).items():
            if not isinstance(row, dict) or not t or symbol(t) != t:
                continue
            when, name = row.get("expected"), row.get("n")
            if not isinstance(when, str) or not when.startswith(month+"-") or when < today.isoformat():
                continue
            try:
                if date.fromisoformat(when).isoformat() != when:
                    continue
            except ValueError:
                continue
            if isinstance(name, str) and name.strip() and not OTHER.search(name):
                recovered[t] = [name, when]
        for t in [t for t, v in upcoming.items() if v[1].startswith(month)]:
            upcoming.pop(t)
        for t, item in recovered.items():
            upcoming.setdefault(t, item)
        last[month] = stamp


def load_listings(cache, today, published_url=None):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "ipo-directory.json"
    old = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    state = {}
    names, etfs = {}, {}
    for file, key in [("nasdaqlisted", "Symbol"), ("otherlisted", "ACT Symbol")]:
        try:
            r = requests.get(DIRECTORY + file + ".txt", headers={**NASDAQ_UA, "Accept": "text/plain"}, timeout=20)
            r.raise_for_status()
            state[file], state[file + "_etfs"] = directory(r.text, key)
        except (requests.RequestException, ValueError) as exc:
            print(f"IPO directory {file}: {exc}")
            if not old.get(file):
                raise RuntimeError(f"No usable current or cached {file} directory") from exc
            state[file] = old[file]
            state[file + "_etfs"] = old.get(file + "_etfs", {})
        names.update(state[file])
        etfs.update(state[file + "_etfs"])

    recent = {s: d for s, d in old.get("recent", {}).items() if d >= (today - timedelta(days=400)).isoformat()}
    for ticker, (issuer, day, _) in CONFIRMED.items():
        if issuer in names.get(ticker, "") and today.isoformat() >= day >= (today - timedelta(days=400)).isoformat():
            recent[ticker] = day
    for file in ("nasdaqlisted", "otherlisted"):
        if old.get(file):
            for s in state[file].keys() - old[file].keys():
                recent[s] = today.isoformat()
    # A directory may already contain a security before its scheduled pricing day.
    # Keep looking for an actual first quote even after an unconfirmed schedule expires.
    for ticker, pair in old.get("upcoming", {}).items():
        if (ticker in names and isinstance(pair, list) and len(pair) == 2 and isinstance(pair[1], str)
                and (today - timedelta(days=14)).isoformat() <= pair[1] <= today.isoformat()):
            recent.setdefault(ticker, today.isoformat())
    offers = {s: v for s, v in old.get("offers", {}).items() if s in recent and s in names and v["name"] == names[s]}
    upcoming = dict(old.get("upcoming", {}))
    verified = []
    for month in sorted({today.replace(day=1), (today.replace(day=1) - timedelta(days=1)).replace(day=1),
                         (today.replace(day=28) + timedelta(days=4)).replace(day=1)}):
        try:
            r = requests.get(CALENDAR, params={"date": month.strftime("%Y-%m")}, headers=NASDAQ_UA, timeout=15)
            r.raise_for_status()
            data = r.json()["data"]
            if not isinstance(data, dict):
                continue
            for row in (data.get("priced") or {}).get("rows") or []:
                s = symbol(row.get("proposedTickerSymbol"))
                if s in names:
                    recent.setdefault(s, month.isoformat())
                    priced = pd.to_datetime(row.get("pricedDate"), errors="coerce")
                    amount = str(row.get("proposedSharePrice", "")).strip().lstrip("$")
                    if (row.get("dealStatus") == "Priced" and pd.notna(priced)
                            and priced.date() <= today and re.fullmatch(r"\d+(?:\.\d+)?", amount)
                            and float(amount) > 0 and not OTHER.search(row.get("companyName") or "")):
                        offers[s] = dict(price=float(amount), date=priced.date().isoformat(), name=names[s])
            rows = (data.get("upcoming") or {}).get("rows")
            if isinstance(rows, list):
                prefix = month.strftime("%Y-%m")
                batch = {s: v for s, v in upcoming.items() if not v[1].startswith(prefix)}
                for row in rows:
                    s = symbol(row.get("proposedTickerSymbol"))
                    when = pd.to_datetime(row.get("expectedPriceDate"), errors="coerce")
                    name = row.get("companyName") or ""
                    exchange = (row.get("proposedExchange") or "").upper()
                    if (s and name and not OTHER.search(name) and exchange.startswith(("NASDAQ", "NYSE"))
                            and pd.notna(when) and when.strftime("%Y-%m") == prefix):
                        batch[s] = [name, when.date().isoformat()]
                upcoming = batch
                if month >= today.replace(day=1):
                    verified.append(prefix)
        except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError) as exc:
            print(f"IPO calendar {month}: {exc}")
    upcoming = {s: v for s, v in upcoming.items() if v[1] >= today.isoformat() and s not in offers}
    for ticker, pair in upcoming.items():
        if ticker in names and pair[1] == today.isoformat():
            recent.setdefault(ticker, today.isoformat())
    status = dict(checked=today.isoformat(), months=verified)
    if published_url:
        first = today.replace(day=1)
        target = {first.strftime("%Y-%m"), (first + timedelta(days=32)).strftime("%Y-%m")}
        last = {month: stamp for month, stamp in old.get("lastVerified", {}).items()
                if month in target and (today-timedelta(days=7)).isoformat() <= stamp <= today.isoformat()}
        last.update({month: today.isoformat() for month in verified})
        status["lastVerified"] = last
        # A fresh runner can lose the cache even though the published copy is still valid.
        if target - set(last):
            try:
                from .snapshot_reader import published
                recover_upcoming(today, status, upcoming, published(published_url, timeout=(2, 5)))
            except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
                print("IPO calendar fallback deferred:", type(exc).__name__)
        upcoming = {s: v for s, v in upcoming.items() if v[1][:7] in last and s not in offers}
        state["lastVerified"] = last
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(state, recent=recent, upcoming=upcoming, offers=offers)), encoding="utf8")
    temp.replace(path)
    return (names, recent, upcoming, offers, status), etfs


def searchable(px, stocks, special, sources):
    names, recent, upcoming, *other = sources
    offers = other[0] if other else {}
    extra_data = {k: px.get(k, pd.DataFrame()) for k in ("High", "Low", "Volume")}
    close = px["Close"]
    sessions = close["^GSPC"].dropna().index
    ranked = {row["s"] for row in stocks} | set(special)
    result = {s: {"n": v[0], "expected": v[1]} for s, v in upcoming.items() if s not in ranked}
    # A column of all NaNs from the broad download is still a missing quote.
    absent = {s for s in (names.keys() & recent.keys()) - ranked
              if s not in close or not close[s].notna().any()}
    extra = sorted(absent)
    for start in range(0, len(extra), 60):
        try:
            quotes = _download(extra[start:start + 60], "2y", threads=True)
            quoted = quotes["Close"].reindex(sessions)
            close = pd.concat([close.drop(columns=quoted.columns, errors="ignore"), quoted], axis=1)
            for field, frame in extra_data.items():
                if field in quotes:
                    extra_data[field] = pd.concat([frame.drop(columns=quotes[field].columns, errors="ignore"),
                                                   quotes[field]], axis=1)
        except Exception as exc:
            print(f"IPO quotes unavailable: {exc}")
    for s in names.keys() - ranked:
        record = {"n": names[s]}
        confirmed = CONFIRMED.get(s)
        if confirmed and confirmed[0] in names[s]:
            record.update(listed=confirmed[1], source=confirmed[2])
        if s in offers:
            record.update(offer=offers[s]["price"], priced=offers[s]["date"])
        if s in close:
            series = close[s].reindex(sessions)
            if record.get("listed"):
                series = series.where(series.index >= pd.Timestamp(record["listed"]))
            series = series.where((series > 0) & (series < float("inf")))
            valid = series.dropna()
            if len(valid):
                record.update(c=round(float(valid.iloc[-1]), 2), day=valid.index[-1].date().isoformat())
                if len(valid) < 253 and valid.index[0] > sessions[0]:
                    record["first"] = valid.index[0].date().isoformat()
                    if valid.iloc[0] > 0:
                        record["sinceFirst"] = round(float((valid.iloc[-1] / valid.iloc[0] - 1) * 100), 2)
                    for field, frame in extra_data.items():
                        if s not in frame:
                            continue
                        part = frame[s].reindex(series.loc[valid.index[0]:].index)
                        if field == "Volume":
                            for length in (5, 10, 20):
                                window = part.tail(length)
                                if len(window) == length and window.notna().all():
                                    record[f"vol{length}"] = round(float(window.mean()))
                        elif part.notna().all():
                            record[field.lower()] = round(float(part.max() if field == "High" else part.min()), 2)
                            if field == "High" and len(part) > 20 and series.iloc[-1] > 0:
                                record["breakout"] = bool(series.iloc[-1] > part.iloc[-21:-1].max())
                if len(series) >= 2 and pd.notna(series.iloc[-1]) and series.iloc[-2] > 0:
                    record["chg"] = round(float((series.iloc[-1] / series.iloc[-2] - 1) * 100), 2)
                mean = series.tail(50)
                if len(mean) == 50 and mean.notna().all():
                    record["ma50"] = round(float(mean.mean()), 2)
                    record["d50"] = round(float((mean.iloc[-1] / mean.mean() - 1) * 100), 2)
        if s in result and not (record.get("day") or record.get("listed") or record.get("priced")):
            continue
        result[s] = record
    return result
