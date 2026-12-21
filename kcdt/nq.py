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
    result = dict(day=day, previous=prev, last=float(session.Close.iloc[-1]),
                at=(session.index[-1]+pd.Timedelta(minutes=5)).tz_convert("UTC").isoformat(),
                partial=partial, gaps=gaps, overnight=window("overnight", start, opening), pre=window("pre", midnight+pd.Timedelta(hours=4), opening),
                today=window("today", start, midnight+pd.Timedelta(hours=17)),
                prior=window("prior", prior+pd.Timedelta(minutes=570), prior+pd.Timedelta(minutes=close_minute(prev))))
    # Sometimes a feed starts late (notably Sunday) but is continuous afterwards.
    # This is a separate, explicitly timed observation, never the full-session VWAP.
    if (gaps.get("today") and len(session) >= 3 and session.index[0] > start
            and session.index.equals(pd.date_range(session.index[0], cutoff, freq="5min", inclusive="left"))):
        segment = window("observed", session.index[0], cutoff)
        if segment and "vwap" in segment:
            result["observed"] = dict(start=session.index[0].isoformat(), bars=len(session), vwap=segment["vwap"])
    return result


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
    main = valid_bars(bars[fields]).copy()
    # If only volume was absent, require the minute roll-up to match the original OHLC range and close.
    volume = five.reindex(main.index)
    matching = (main[fields[:3]] == volume[fields[:3]]).all(axis=1)
    main.loc[matching, "Volume"] = main.Volume.fillna(volume.Volume)[matching]
    return pd.concat([main, five[~five.index.isin(main.index)]]).sort_index()


def repair_window(bars, retry):
    """Only take absent five-minute bars from a second range with matching overlap."""
    if retry is None or retry.empty:
        return bars
    fields = ["High", "Low", "Close", "Volume"]
    primary = valid_bars(bars[fields])
    primary = primary[~primary.index.duplicated(keep="last")].sort_index()
    other = valid_bars(retry[fields].tz_convert(primary.index.tz)).dropna()
    other = other[~other.index.duplicated(keep=False)]
    # Anchor each gap to a shared neighbouring candle to reject rollover mismatches.
    anchor = primary.index.intersection(other.index)
    same = (primary.loc[anchor, fields[:3]] == other.loc[anchor, fields[:3]]).all(axis=1)
    near = anchor[same]
    step = pd.Timedelta(minutes=5)
    add = other[other.index.isin(near + step) | other.index.isin(near - step)]
    add = add[~add.index.isin(primary.index)]
    return pd.concat([primary, add]).sort_index()


def fallback_vwap(result, fine, coarse):
    """Keep the missing 5m window visible. Only show a distinct 15m estimate at a common cutoff."""
    if (not result.get("gaps", {}).get("today") or coarse is None or coarse.empty
            or (result.get("today") or {}).get("vwap") is not None):
        return
    end = pd.Timestamp(result["at"]).tz_convert(NY)
    start = pd.Timestamp(str(pd.Timestamp(result["day"]).date() - pd.Timedelta(days=1)) + " 18:00", tz=NY)
    if end <= start or end.minute % 15 or end.second:
        return
    index = pd.date_range(start, end, freq="15min", inclusive="left")
    bars = valid_bars(coarse.tz_convert(NY))
    bars = bars[(bars.index >= start) & (bars.index < end)].sort_index()
    if not bars.index.equals(index) or "Volume" not in bars or bars.Volume.isna().any() or bars.Volume.sum() <= 0:
        return
    seen = valid_bars(fine.tz_convert(NY))
    seen = seen[(seen.index >= start) & (seen.index < end)].sort_index()
    if (seen.empty or seen.index.has_duplicates or (seen.index.minute % 5 != 0).any()
            or not seen.index.equals(seen.index.floor("min", ambiguous=False))
            or "Volume" not in seen or seen.Volume.isna().any()
            or len(seen) + result["gaps"]["today"] != len(index) * 3
            or seen.index[-1] + pd.Timedelta(minutes=5) != end):
        return
    grouped = seen.resample("15min")
    totals = grouped.agg(dict(High="max", Low="min", Close="last", Volume="sum")).reindex(index)
    counts = grouped.Close.count().reindex(index, fill_value=0)
    if (counts < 2).any() or not (counts == 3).any():
        return
    # Prove both time series use the same contract and session before switching resolution.
    complete = counts == 3
    if ((totals.High > bars.High) | (totals.Low < bars.Low) | (totals.Volume > bars.Volume)).any():
        return
    if (totals.loc[complete] != bars.loc[complete, totals.columns]).any().any():
        return
    # For an incomplete bucket whose final 5m close is available, it must still
    # agree with the corresponding 15m close, not just lie inside its range.
    ends = seen.loc[seen.index.minute % 15 == 10, "Close"]
    if not np.array_equal(ends.to_numpy(), bars.loc[ends.index.floor("15min"), "Close"].to_numpy()):
        return
    if bars.Close.iloc[-1] != result["last"]:
        return
    value = ((bars.High + bars.Low + bars.Close) / 3 * bars.Volume).sum() / bars.Volume.sum()
    if np.isfinite(value) and value > 0:
        result["vwap15"] = round(float(value), 2)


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
        if seen.empty or seen.index.has_duplicates or not seen.index.equals(seen.index.floor("5min")):
            continue
        grouped = seen.resample("15min")
        overlap = grouped.agg(dict(High="max", Low="min", Close="last"))
        complete = overlap[grouped.Close.count() == 3]
        if complete.empty or (complete != group.loc[complete.index, complete.columns]).any().any():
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
            from .snapshot_reader import published
            saved = published(previous_url, timeout=(2, 4)).get("nq") or {}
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
        if not result or result["gaps"] or "vwap" not in (result.get("today") or {}):
            try:
                minute = _yf_bars(["NQ=F"], "5d", "1m", True).get("NQ=F")
                if minute is not None and not minute.empty:
                    bars = complete_bars(bars, minute)
                    candidate = snapshot(bars, now)
                    if candidate and (not result or candidate["at"] >= result["at"]):
                        result = candidate
            except Exception as error:
                print("NQ minute fallback unavailable:", type(error).__name__)
        if result and result["gaps"]:
            try:
                extra = _yf_bars(["NQ=F"], "1mo", "5m", True).get("NQ=F")
                merged = repair_window(bars, extra)
                candidate = snapshot(merged, now)
                if candidate and candidate["day"] == result["day"] and candidate["at"] >= result["at"] and (
                        sum(candidate["gaps"].values()) < sum(result["gaps"].values())):
                    result, bars = candidate, merged
            except Exception as error:
                print("NQ gap retry deferred:", type(error).__name__)
        coarse = None
        if result and any(result["gaps"].get(k) for k in ("overnight", "pre", "today")):
            try:
                coarse = _yf_bars(["NQ=F"], "5d", "15m", True).get("NQ=F")
                confirm_ranges(result, bars, coarse)
                fallback_vwap(result, bars, coarse)
            except Exception as error:
                print("NQ range check unavailable:", type(error).__name__)
        old = data.get("nq") or {}
        unavailable = coarse is None or coarse.empty
        if unavailable and result and result["day"] == old.get("day"):
            for key in ("overnight", "pre"):
                if not result.get(key) and (old.get(key) or {}).get("interval") == "15m":
                    seen = result["partial"].get(key)
                    if seen and old[key]["low"] <= seen["low"] <= seen["high"] <= old[key]["high"]:
                        result[key] = old[key]
                        result["partial"].pop(key, None)
        # A matching last price alone cannot revalidate an old estimate after a correction.
        if (unavailable and result and result["at"] == old.get("at") and old.get("vwap15")
                and result["gaps"].get("today") and not result.get("vwap15")
                and result == {k: v for k, v in old.items() if k not in ("revision", "vwap15")}):
            return
        if result and result["at"] == old.get("at") and any(
                (old.get(k) or {}).get("vwap") is not None and (result.get(k) or {}).get("vwap") is None
                for k in ("today", "pre", "prior", "overnight")):
            return
        if result and (result["at"] > old.get("at", "") or
                       (result["at"] == old.get("at") and
                        sum(result["gaps"].values()) <= sum(old.get("gaps", {}).values()))):
            if result != {k: v for k, v in old.items() if k != "revision"}:
                result["revision"] = old.get("revision", 0) + 1 if result["at"] == old.get("at") else 1
                data["nq"] = result
    except Exception as error:
        print("NQ unavailable:", type(error).__name__)
