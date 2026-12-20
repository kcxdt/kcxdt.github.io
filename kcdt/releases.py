"""Resolve missing calendar actuals using the publisher's dated releases."""
import csv
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import requests
from lxml import html

from .agency import AGENT, NY

COT = {"Wheat": "001602", "Corn": "002602", "Soybeans": "005602", "Natural Gas": "023651",
       "Crude Oil": "067651", "Silver": "084691", "Copper": "085692", "Gold": "088691",
       "S&P 500": "13874A", "Aluminium": "191693", "Nasdaq 100": "209742"}
PHILLY = {"Philadelphia Fed Manufacturing Index": ("General Business Activity", 4),
          "Philly Fed Business Conditions": ("General Business Activity", 9),
          "Philly Fed New Orders": ("New Orders", 4), "Philly Fed Prices Paid": ("Prices Paid", 4),
          "Philly Fed Employment": ("Number of Employees", 4), "Philly Fed CAPEX Index": ("Capital Expenditures", 9)}
GROUPS = {"Baker Hughes": ["U.S. Baker Hughes Total Rig Count"],
          "KC Fed": ["KC Fed Composite Index", "KC Fed Manufacturing Index"],
          "CFTC": [f"CFTC {name} speculative net positions" for name in COT],
          "DOL": ["Initial Jobless Claims", "Continuing Jobless Claims", "Jobless Claims 4-Week Avg."],
          "Census": ["Building Permits", "Housing Starts"], "Philly Fed": PHILLY,
          "Fed": ["Fed's Balance Sheet", "Reserve Balances with Federal Reserve Banks"],
          "Treasury": ["4-Week Bill Auction", "8-Week Bill Auction"],
          "EIA": ["Natural Gas Storage"], "BEA": ["Current Account"]}
OWNER = {name: key for key, names in GROUPS.items() for name in names}
URLS = {"Baker Hughes": "https://rigcount.bakerhughes.com/",
        "KC Fed": "https://www.kansascityfed.org/surveys/manufacturing-survey/",
        "DOL": "https://www.dol.gov/ui/data.pdf",
        "Census": "https://www.census.gov/construction/nrc/current/",
        "EIA": "https://ir.eia.gov/ngs/ngs.html",
        "Fed": "https://www.federalreserve.gov/releases/h41/%Y%m%d/",
        "Philly Fed": "https://www.philadelphiafed.org/surveys-and-data/regional-economic-analysis/mbos-%Y-%m",
        "CFTC": "https://www.cftc.gov/dea/newcot/deafut.txt",
        "BEA": "https://www.bea.gov/news/current-releases",
        "Treasury": "https://www.treasurydirect.gov/TA_WS/securities/auctioned?format=json&type=Bill"}


def stamp(day):
    return day.strftime("%B ") + str(day.day) + day.strftime(", %Y")


def month(day):
    return f"{day.year} 年 {day.month} 月"


def claims(text, day):
    if stamp(day) not in text[:250] or "UNEMPLOYMENT INSURANCE WEEKLY CLAIMS" not in text[:320]:
        return {}
    out = {}
    week = day - timedelta(days=(day.weekday() - 5) % 7)
    for index, pattern in enumerate([
        r"initial claims was ([\d,]+),",
        r"insured unemployment during the week ending [A-Za-z]+ \d+ was ([\d,]+),",
        r"4-week moving average was ([\d,]+),",
    ]):
        end = week - timedelta(days=7 if index == 1 else 0)
        if not re.search(r"week ending " + stamp(end).split(",")[0] + r"\b", text[:1200]):
            continue
        match = re.search(pattern, text[:1200])
        if match:
            out[GROUPS["DOL"][index], None] = (f"{int(match[1].replace(',', ''))/1000:g}K",
                                                f"截至 {end:%m/%d} 嗰星期")
    return out


def parse_html(key, day, doc):
    text = " ".join(" ".join(doc.xpath("//body//text()[not(ancestor::script or ancestor::style)]")).split())
    rows = [" ".join(t.text_content().split()) for t in doc.xpath("//tr")]
    label, out = stamp(day), {}
    if key == "Baker Hughes":
        # Summary count is all US rigs, never the oil-only count or Canada.
        counts = []
        for tr in doc.xpath("//tr"):
            cells = [" ".join(" ".join(td.itertext()).split()) for td in tr.xpath("./th|./td")]
            if len(cells) < 3 or cells[0] != "U.S." or not re.fullmatch(r"[1-9]\d{0,3}", cells[2]):
                continue
            try:
                if datetime.strptime(cells[1], "%d %b %Y").date() == day:
                    counts.append(cells[2])
            except ValueError:
                continue
        if len(counts) == 1:
            out[GROUPS[key][0], None] = (counts[0], None)
    elif key == "Census":
        last = day.replace(day=1) - timedelta(days=1)
        if not ("RELEASE:" in text and label in text and last.strftime("%B %Y").upper() in text):
            return {}
        for name in GROUPS[key]:
            m = re.search(name + r" Privately-owned [^.]{1,150}annual rate of ([\d,]+)\. This is "
                          r"([\d.]+) percent(?: \([^)]*\)\*?)? (above|below) the (?:revised )?" +
                          (last.replace(day=1) - timedelta(days=1)).strftime("%B"), text)
            if m:
                out[name, None] = (f"{int(m[1].replace(',', ''))/1e6:.3f}M", month(last))
                out[name, "按月"] = (("-" if m[3] == "below" else "") + m[2] + "%", month(last))
    elif key == "Philly Fed" and "Released: " + label in text and "Six Months from Now" in text:
        for name, (title, i) in PHILLY.items():
            for line in rows:
                if line.startswith(title + " "):
                    nums = line[len(title):].split()
                    if len(nums) == 10 and re.fullmatch(r"-?\d+(?:\.\d+)?", nums[i]):
                        out[name, None] = (nums[i], month(day))
    elif key == "Fed" and "Release Date: " + label in text:
        for line in rows:
            m = re.match(r"Total assets (?:\(\d+\) )?([\d,]+) [+-] ", line)
            if m:
                out[GROUPS[key][0], None] = (f"{int(m[1].replace(',', ''))/1000:,.0f}B", None)
            m = re.fullmatch(r"Reserve balances with Federal Reserve Banks [\d,]+ [+-] [\d,]+ [+-] [\d,]+ ([\d,]+)", line)
            if m:
                out[GROUPS[key][1], None] = (f"{int(m[1].replace(',', ''))/1e6:.3f}T", None)
    elif key == "EIA" and "Released: " + label in text:
        end = day - timedelta(days=(day.weekday()-4) % 7)
        m = re.search(r"Total [\d,]+ [\d,]+ ([+-]?\d+) [+-]?\d+ ", text)
        if m and "week ending " + stamp(end) in text and "net change implied flow" in text:
            out["Natural Gas Storage", None] = (m[1] + "B", f"截至 {end:%m/%d} 嗰星期")
    elif key == "BEA" and re.search(r"EMBARGOED UNTIL RELEASE AT .{1,70}" + label, text):
        m = re.search(r"(\d)(?:st|nd|rd|th) Quarter (\d{4}) The U.S. current-account (deficit|surplus)"
                      r".{0,180}? to \$([\d.]+) billion", text)
        if m:
            out["Current Account", None] = (("-" if m[3] == "deficit" else "") + m[4] + "B",
                                             f"{m[2]} 年第 {m[1]} 季")
    return out


def positions(text, day):
    # CFTC 9336-26: from Dec 16 2026, Wed/Fri cover Mon/Wed. Skip shifted dates.
    if day < date(2026, 12, 16) or day.weekday() not in (2, 4):
        return {}
    report = day - timedelta(days=2)
    codes = {v: k for k, v in COT.items()}
    out = {}
    for r in csv.reader(io.StringIO(text)):
        if len(r) < 11 or r[2] != report.isoformat() or r[3] not in codes:
            continue
        long, short = int(r[8]), int(r[9])
        if 0 <= min(long, short) and max(long, short) <= int(r[7]):
            name = f"CFTC {codes[r[3]]} speculative net positions"
            out[name, None] = (f"{(long-short)/1000:.1f}K", f"截至 {report:%m/%d} 持倉")
    return out


def get(url):
    r = requests.get(url, timeout=(2, 5), headers=AGENT)
    r.raise_for_status()
    return r


def kansas(text, day):
    # Table 2, monthly SA, not the quarterly or year-over-year diffusion indexes.
    title = day.strftime("%b") + ". " + str(day.day) + day.strftime(", %Y")
    if not (title in text[:300] or stamp(day) in text[:300]):
        return {}
    marker = day.strftime("%b'%y") + " Versus a Month Ago (seasonally adjusted)"
    if marker not in text or "Historical Manufacturing Survey Indexes" not in text:
        return {}
    series = text.split(marker, 1)[1]
    m = re.match(r" Composite Index((?: -?\d+){13}) Production((?: -?\d+){13}) Volume of shipments", series)
    if not m:
        return {}
    return {(name, None): (m[i].split()[-1], month(day))
            for i, name in enumerate(GROUPS["KC Fed"], start=1)}


def read_release(key, day):
    url = day.strftime(URLS[key])
    r = get(url)
    if key == "KC Fed":
        from pypdf import PdfReader
        domain = "https://www.kansascityfed.org"
        page = next(x for x in html.fromstring(r.content).xpath("//*[@href]/@href")
                    if re.fullmatch(r"/surveys/manufacturing-survey/[a-z0-9-]+/", x)
                    and day.strftime("%B-%Y").lower() in x)
        links = html.fromstring(get(domain + page).content).xpath("//*[@href]/@href")
        path = next(x for x in links if re.fullmatch(r"/documents/\d+/" + day.strftime("%Y%b%d") + r"\.pdf", x))
        pdf = PdfReader(io.BytesIO(get(domain + path).content))
        return domain + path, kansas(" ".join(" ".join(p.extract_text() for p in pdf.pages[:10]).split()), day)
    if key == "DOL":
        from pypdf import PdfReader
        return url, claims(" ".join(PdfReader(io.BytesIO(r.content)).pages[0].extract_text().split()), day)
    if key == "Treasury":
        out = {}
        for b in r.json():
            name = f"{b.get('securityTerm')} Bill Auction"
            if name in GROUPS[key] and b["competitiveAuctionCloseDate"][:10] == day.isoformat():
                rate = Decimal(b["highRate"])
                if rate.is_finite() and -5 <= rate <= 50:
                    out[name, None] = (f"{rate:.3f}%", None)
        return url, out
    if key == "CFTC":
        return url, positions(r.text, day)
    doc = html.fromstring(r.content)
    if key == "BEA":
        path = next(x for x in doc.xpath("//a/@href") if re.fullmatch(
            r"/news/\d{4}/us-international-transactions[-a-z0-9]+", x))
        url = "https://www.bea.gov" + path
        doc = html.fromstring(get(url).content)
    return url, parse_html(key, day, doc)


def supplement(rows, now, previous=()):
    def identity(r):
        return tuple(r.get(k) for k in ("d", "e", "u", "per"))
    saved = {identity(r): r for r in previous if r.get("official") in GROUPS and r.get("a")}
    jobs = {}
    for row in rows:
        key = OWNER.get(row.get("e"))
        if not key or row.get("a") or row.get("unconf") or not row.get("u") or row.get("hol"):
            continue
        try:
            when = datetime.fromisoformat(row["u"].replace("Z", "+00:00"))
            day = when.astimezone(NY).date()
            if not when.tzinfo or day.isoformat() != row["d"] or not now - timedelta(days=12) <= when <= now:
                continue
        except (TypeError, ValueError, KeyError):
            continue
        old = saved.get(identity(row))
        if old and old["official"] == key and (key in ("CFTC", "DOL") or old.get("ref") == row.get("ref")):
            row.update({k: old.get(k) for k in ("a", "official", "ref", "src", "checkedAt")}, retained=True)
        else:
            jobs.setdefault((key, day), []).append(row)

    def check(job):
        key, day = job
        try:
            url, results = read_release(key, day)
            for row in jobs[job]:
                observation = results.get((row["e"], row.get("per") or None))
                if not observation:
                    continue
                value, ref = observation
                if ref and key not in ("CFTC", "DOL") and ref != row.get("ref") and not (
                        key == "KC Fed" and not row.get("ref")):
                    continue
                row.update(a=value, official=key, src=url, checkedAt=now.astimezone(timezone.utc).isoformat())
                if ref:
                    row["ref"] = ref
                row.pop("retained", None)
        except Exception as exc:
            print("Official release deferred:", key, day, type(exc).__name__)

    if jobs:
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(check, sorted(jobs, key=lambda x: x[1], reverse=True)[:14]))
