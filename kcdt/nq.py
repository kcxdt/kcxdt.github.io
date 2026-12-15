"""Delayed NQ=F observations, using NY equity dates and complete five-minute bars."""
import pandas as pd

from .mkt import NY, adjacent_session, close_minute, is_trading_day


def snapshot(bars, now):
    now = pd.Timestamp(now).tz_convert(NY)
    day = now.date().isoformat()
    if now.hour >= 18:
        day = adjacent_session(day, 1)
    elif not is_trading_day(day):
        return None
    midnight = pd.Timestamp(day, tz=NY)
    prev = adjacent_session(day, -1)
    prior = pd.Timestamp(prev, tz=NY)
    evening = midnight.date() - pd.Timedelta(days=1)
    start = pd.Timestamp(f"{evening} 18:00", tz=NY)
    cutoff = (now - pd.Timedelta(minutes=15)).floor("5min")
    if cutoff <= start:
        return None
    bars = bars.tz_convert(NY).sort_index()
    bars = bars[~bars.index.duplicated(keep="last")]
    bars = bars[(bars.index < cutoff) & (bars.index.minute % 5 == 0) & (bars.index.second == 0)]
    bars = bars.dropna(subset=["High", "Low", "Close"])
    bars = bars[(bars.Low > 0) & (bars.Low <= bars.Close) & (bars.Close <= bars.High)]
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
            data["vwap"] = round(float((vol * typical).sum() / vol.sum()), 2)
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
    one = minute[fields].dropna().sort_index()
    one = one[(one.index.second == 0) & ~one.index.duplicated(keep="last")]
    one = one[(one.Low > 0) & (one.Low <= one.Close) & (one.Close <= one.High)]
    groups = one.resample("5min")
    five = groups.agg(dict(High="max", Low="min", Close="last", Volume="sum"))
    five = five[groups.Close.count() == 5]
    if bars is None or bars.empty:
        return five
    main = bars[fields].dropna(subset=["High", "Low", "Close"])
    return pd.concat([main, five[~five.index.isin(main.index)]]).sort_index()


def update(data, now=None):
    try:
        from .premarket import _yf_bars
        bars = _yf_bars(["NQ=F"], "5d", "5m", True).get("NQ=F")
        now = now if now is not None else pd.Timestamp.now(tz=NY)
        result = snapshot(bars, now) if bars is not None and not bars.empty else None
        if not result or result["gaps"]:
            try:
                minute = _yf_bars(["NQ=F"], "5d", "1m", True).get("NQ=F")
                if minute is not None and not minute.empty:
                    result = snapshot(complete_bars(bars, minute), now) or result
            except Exception as error:
                print("NQ minute fallback unavailable:", type(error).__name__)
        old = data.get("nq") or {}
        if result and (result["at"] > old.get("at", "") or
                       (result["at"] == old.get("at") and
                        sum(result["gaps"].values()) <= sum(old.get("gaps", {}).values()))):
            data["nq"] = result
    except Exception as error:
        print("NQ unavailable:", type(error).__name__)
