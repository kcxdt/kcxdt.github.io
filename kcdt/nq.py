"""Delayed NQ=F observations, using NY equity dates and complete five-minute bars."""
import numpy as np
import pandas as pd

from .mkt import NY, adjacent_session, close_minute, is_trading_day


def valid_bars(rows):
    finite = np.isfinite(rows[["Low", "High", "Close"]]).all(axis=1)
    valid = finite & (rows.Low > 0) & (rows.Low <= rows.Close) & (rows.Close <= rows.High)
    rows = rows[valid].copy()
    if "Volume" in rows:
        rows["Volume"] = rows.Volume.where(np.isfinite(rows.Volume) & (rows.Volume >= 0))
    return rows


def snapshot(bars, now):
    now = pd.Timestamp(now).tz_convert(NY)
    day = now.date().isoformat()
    if now.hour >= 18 and is_trading_day((now.date() + pd.Timedelta(days=1)).isoformat()):
        day = adjacent_session(day, 1)
    elif not is_trading_day(day):
        day = adjacent_session(day, -1)
    midnight = pd.Timestamp(day, tz=NY)
    prev = adjacent_session(day, -1)
    prior = pd.Timestamp(prev, tz=NY)
    evening = midnight.date() - pd.Timedelta(days=1)
    start = pd.Timestamp(f"{evening} 18:00", tz=NY)
    # Cap closed markets at the last eligible NY session. No weekend/holiday
    # ticks can silently move Friday's close into Monday's range.
    cutoff = min((now.tz_convert("UTC") - pd.Timedelta(minutes=15)).floor("5min").tz_convert(NY),
                 midnight + pd.Timedelta(hours=17))
    if cutoff <= start:
        return None
    bars = valid_bars(bars.tz_convert(NY)).sort_index(kind='stable')
    bars = bars[~bars.index.duplicated(keep="last")]
    bars = bars[(bars.index < cutoff) & (bars.index.minute % 5 == 0) & (bars.index == bars.index.floor("min", ambiguous=False))]
    session = bars[bars.index >= start]
    if session.empty:
        return None

    gaps, partial = {}, {}

    def window(key, left, right):
        end = min(right, cutoff)
        if end <= left:
            return None
        block = bars[(bars.index >= left) & (bars.index < end)]
        # Partial ranges stay separate from complete levels and never include VWAP.
        missing = int((end-left).total_seconds() / 300) - len(block)
        if missing:
            gaps[key] = missing
            if key != "today" and not block.empty:
                partial[key] = dict(high=float(block.High.max()), low=float(block.Low.min()), bars=len(block),
                                    start=block.index[0].strftime("%m-%d %H:%M"),
                                    end=(block.index[-1]+pd.Timedelta(minutes=5)).strftime("%m-%d %H:%M"))
            return None
        data = dict(high=float(block.High.max()), low=float(block.Low.min()), last=float(block.Close.iloc[-1]))
        vol = block.get("Volume")
        if vol is not None and vol.notna().all() and (vol >= 0).all() and vol.sum() > 0:
            typical = (block.High + block.Low + block.Close) / 3
            value = float((vol * typical).sum() / vol.sum())
            if np.isfinite(value):
                data["vwap"] = round(value, 2)
        return data

    opening = midnight + pd.Timedelta(minutes=570)
    return dict(day=day, previous=prev, last=float(session.Close.iloc[-1]),
                at=(session.index[-1]+pd.Timedelta(minutes=5)).tz_convert("UTC").isoformat(),
                partial=partial, gaps=gaps, overnight=window("overnight", start, opening), pre=window("pre", midnight+pd.Timedelta(hours=4), opening),
                today=window("today", start, midnight+pd.Timedelta(hours=17)),
                prior=window("prior", prior+pd.Timedelta(minutes=570), prior+pd.Timedelta(minutes=close_minute(prev))))


def complete_bars(bars, minute):
    """A 5m gap can be filled only by all five 1m bars from the same source."""
    fields = ["High", "Low", "Close", "Volume"]
    one = valid_bars(minute[fields]).dropna().sort_index(kind='stable')
    one = one[(one.index == one.index.floor("min", ambiguous=False)) & ~one.index.duplicated(keep="last")]
    groups = one.resample("5min")
    five = groups.agg(dict(High="max", Low="min", Close="last", Volume="sum"))
    five = five[groups.Close.count() == 5]
    if bars is None or bars.empty:
        return five
    main = valid_bars(bars[fields])
    return pd.concat([main, five[~five.index.isin(main.index)]]).sort_index()


def confirm_ranges(result, bars, coarse):
    """A continuous 15m series can verify completed high/low windows only."""
    if coarse is None or coarse.empty:
        return
    fine = valid_bars(bars.tz_convert(NY))
    coarse = valid_bars(coarse.tz_convert(NY))
    at = pd.Timestamp(result["at"]).tz_convert(NY)
    opening = pd.Timestamp(result["day"] + " 09:30", tz=NY)
    if at < opening:
        return
    for key, hours in (("overnight", 15.5), ("pre", 5.5)):
        if not result["gaps"].get(key):
            continue
        start = opening - pd.Timedelta(hours=hours)
        idx = pd.date_range(start, opening, freq="15min", inclusive="left")
        group = coarse[coarse.index.isin(idx)].sort_index()
        if not group.index.equals(idx):
            continue
        seen = fine[(fine.index >= start) & (fine.index < opening)]
        if seen.empty:
            continue
        aligned = group.loc[seen.index.floor("15min")]
        if (seen.High.to_numpy() > aligned.High.to_numpy()).any() or (
                seen.Low.to_numpy() < aligned.Low.to_numpy()).any():
            continue
        result[key] = dict(high=float(group.High.max()), low=float(group.Low.min()), interval="15m")
        result["partial"].pop(key, None)


def update(data, now=None, *, previous_url=None):
    now = pd.Timestamp(now if now is not None else pd.Timestamp.now(tz=NY)).tz_convert(NY)
    if previous_url and not data.get("nq"):
        try:
            import requests
            resp = requests.get(previous_url, timeout=(2, 4))
            resp.raise_for_status()
            saved = resp.json().get("nq") or {}
            at = pd.Timestamp(saved["at"]).tz_convert(NY)
            day = at.date().isoformat()
            if at.hour >= 18:
                day = adjacent_session(day, 1)
            if (now - pd.Timedelta(days=7) <= at <= now - pd.Timedelta(minutes=15)
                    and day == saved["day"] and is_trading_day(day)
                    and np.isfinite(saved["last"]) and saved["last"] > 0
                    and isinstance(saved.get("gaps", {}), dict)):
                data["nq"] = saved
        except Exception as error:
            print("NQ previous snapshot unavailable:", type(error).__name__)
    try:
        from .premarket import _yf_bars
        bars = _yf_bars(["NQ=F"], "5d", "5m", True).get("NQ=F")
        result = snapshot(bars, now) if bars is not None and not bars.empty else None
        if not result or result["gaps"]:
            try:
                minute = _yf_bars(["NQ=F"], "5d", "1m", True).get("NQ=F")
                if minute is not None and not minute.empty:
                    bars = complete_bars(bars, minute)
                    candidate = snapshot(bars, now)
                    if candidate and (not result or candidate["at"] >= result["at"]):
                        result = candidate
            except Exception as error:
                print("NQ minute fallback unavailable:", type(error).__name__)
        if (result and any(result["gaps"].get(k) for k in ("overnight", "pre"))
                and pd.Timestamp(result["at"]) >= pd.Timestamp(result["day"] + " 09:30", tz=NY)):
            try:
                confirm_ranges(result, bars, _yf_bars(["NQ=F"], "5d", "15m", True).get("NQ=F"))
            except Exception as error:
                print("NQ range check unavailable:", type(error).__name__)
        old = data.get("nq") or {}
        if result and result["day"] == old.get("day"):
            for key in ("overnight", "pre"):
                if not result.get(key) and (old.get(key) or {}).get("interval") == "15m":
                    seen = result["partial"].get(key)
                    if seen and old[key]["low"] <= seen["low"] <= seen["high"] <= old[key]["high"]:
                        result[key] = old[key]
                        result["partial"].pop(key, None)
        if result and (result["at"] > old.get("at", "") or
                       (result["at"] == old.get("at") and
                        sum(result["gaps"].values()) <= sum(old.get("gaps", {}).values()))):
            if result != {k: v for k, v in old.items() if k != "revision"}:
                result["revision"] = old.get("revision", 0) + 1 if result["at"] == old.get("at") else 1
                data["nq"] = result
    except Exception as error:
        print("NQ unavailable:", type(error).__name__)
