from copy import deepcopy

from kcdt import sec


def fact(begin, end, value, filed="2026-10-26"):
    return dict(start=begin, end=end, val=value, filed=filed, form="10-Q", accn="0000046195-26-000062")


def test_matching_quarters_and_partial_inputs():
    entries = [fact("2026-07-01", "2026-09-30", 1.49),
               fact("2025-07-01", "2025-09-30", 1.20),
               fact("2026-01-01", "2026-09-30", 4.27),
               fact("2026-07-01", "2026-09-30", 99, "2026-12-01")]
    payload = {"cik": 46195, "facts": {"us-gaap": {
        "EarningsPerShareDiluted": {"units": {"USD/shares": entries}},
        "Revenues": {"units": {"EUR": entries}}}}}
    metrics = sec.extract(payload, "2026-10-26", "2026-11-27")
    row = dict(qend="2026-06-30", fst=True, sq=10, eq=100, g3r=30)
    sec.apply(row, metrics)
    assert row["eqv"] == [1.49, 1.2] and row["eq"] == 24.2
    assert row["eqd"] == ["2026-09", "2025-09"] and row["fst"]
    assert row["sq"] is None and row["g3r"] is None and row["eps3"] is None
    metrics["revenue"] = deepcopy(metrics["eps"])
    metrics["revenue"]["values"] = [120, 110, 105, 102, 100, 100, 100]
    sec.apply(row, metrics)
    assert "fst" not in row and row["sq"] == 20 and row["g3r"] == 5
    assert row["rev3"] and row["qend"] == "2026-09-30"


def test_outage_keeps_cache_and_boh_disclosure(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        raise sec.requests.ConnectionError("offline")
    monkeypatch.setattr(sec.requests, "get", offline)
    row = dict(s="BOH", erep="2026-10-26", qend="2026-06-30", fst=True)
    status = sec.supplement([row], "2026-11-27", tmp_path / "cache.json")
    assert (status["complete"], status["partial"], status["remaining"]) == (0, 1, 1)
    assert status["unavailable"] and row["eq"] == 24.2 and row["fst"]
    assert row["secQuarter"]["metrics"]["eps"]["url"] == sec.BOH_RELEASE


def test_new_report_gets_first_lookup_before_prior_quarter_retry(tmp_path, monkeypatch):
    import json
    path = tmp_path / "sec.json"
    now = 1800000000
    report = "2026-11-22"
    path.write_text(json.dumps({"_directory":{"checked":now,"ids":{"NEW":1,"OLD":2,"FIRST":3,"REVIEW":4}},
                               "NEW":{"report":"2026-07-20","checked":now-60},
                               "OLD":{"report":report,"checked":now-90000}}))
    monkeypatch.setattr(sec.time,"time",lambda:now)
    monkeypatch.setattr(sec.time,"sleep",lambda _:None)
    calls = []
    def missing(url, **kwargs):
        cik = int(url.split("CIK")[1].split(".")[0])
        calls.append(cik)
        class Reply:
            def raise_for_status(self): pass
            def json(self): return {"cik":cik,"facts":{}}
        return Reply()
    monkeypatch.setattr(sec.requests,"get",missing)
    rows=[dict(s=t,fst=True,erep=report if t!="FIRST" else "2026-11-01",qend="2026-06-30") for t in ("OLD","NEW","FIRST")]
    rows.append(dict(s="REVIEW", ndx=True, erep="2026-11-01", qend="2026-09-30"))
    status=sec.supplement(rows,"2026-12-02",path,max_calls=3)
    assert calls == [3,1,2]
    assert status["remaining"] == 3 and all(r["secReason"]=="noQuarter" for r in rows[:3])
    sec.supplement(rows[3:],"2026-12-02",path)
    assert calls == [3,1,2,4] and "REVIEW" in json.loads(path.read_text())

def test_issuer_replay_skips_other_reports_and_preserves_restated_sec_values():
    record = sec.issuer_metrics("DELL", "2026-11-24", {})
    row = dict(qend="2026-07-31", fst=True)
    sec.apply(row, record)
    assert "fst" not in row and row["sq"] == 103.4 and row["eq"] == 286.8
    assert row["secQuarter"]["metrics"]["eps"]["source"] == "issuer"
    assert row["g3e"] is None
    assert sec.issuer_metrics("DELL", "2026-08-31", {}) == {}
    revised = deepcopy(record)
    revised["eps"]["values"][0] = 9
    assert sec.issuer_metrics("DELL", "2026-11-24", revised)["eps"]["values"][0] == 9


def test_foreign_usd_quarterly_revenue_does_not_supply_adr_eps():
    entries = [dict(fact("2026-07-01", "2026-09-30", 100), form="6-K")]
    payload = {"cik": 1, "facts": {"ifrs-full": {"Revenue": {"units": {"USD": entries}}}}}
    metrics = sec.extract(payload, "2026-10-26", "2026-12-03")
    assert set(metrics) == {"revenue"} and metrics["revenue"]["values"][0] == 100
    assert sec.unmatched_reason(payload, "2026-11-01", "2026-12-03") == "noNewTaggedFiling"
