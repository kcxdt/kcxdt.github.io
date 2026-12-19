"""Isolated, read-only smoke test. No production session, quotes or account data."""
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from kcdt import __main__ as site
from tests.test_build import _checked_build
from playwright.sync_api import sync_playwright


def check_site(browser):
    # Run the integrated template against synthetic data, without ever connecting
    # this preview to production quotes, cloud accounts or third-party widgets.
    data, _ = _checked_build()
    data.update(built="2026-10-27T21:30Z", listings={"KCTST": {"n": "Test issuer", "edgar": 123,
                                                        "form": "S-1/A", "filed": data["asof"]}},
                etfNames={"EXETF": "Example ETF"}, news=[dict(t="2026-10-27T20:00Z", cat="Markets",
                via="bea", src="BEA", title="BEA test release", link="https://www.bea.gov/news/")])
    data.update(econ=[dict(e="GDP", d=data["asof"], u=data["asof"]+"T12:30Z", retained=True)],
                econ_retained=1, econ_checked="2026-10-27T21:30Z",
                checks=[dict(k="econ", t="economic calendar", n=1, lv=1)])
    data["stocks"][0].update(ndx=True, edate="2026-10-15", erep="2026-07-15", edts=1)
    files = {"/": ("text/html; charset=utf-8", site.render(data)),
             "/stocks.js": ("application/javascript", site.pack_stocks(data)),
             "/market-widgets.js": ("application/javascript", Path("kcdt/static/market-widgets.js").read_text())}

    requests = []
    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname == "preview.invalid" and url.path in files:
            mime, content = files[url.path]
            if url.path == "/stocks.js":
                requests.append(url.query)
                if len(requests) == 1:
                    content = site.pack_stocks(dict(data, built="wrong-build"))
                elif len(requests) == 2:
                    route.abort()
                    return
            route.fulfill(content_type=mime, body=content)
        else:
            route.abort()

    for width in (390, 1440):
        requests.clear()
        preview = browser.new_page(viewport={"width": width, "height": 880})
        errors = []
        preview.on("pageerror", lambda exc: errors.append(str(exc)[:180]))
        preview.route("**/*", respond)
        preview.goto("https://preview.invalid/#news")
        preview.set_default_timeout(6000)
        for name in ("news", "earnings", "screener", "about", "journal", "ipo", "s/KCTST"):
            preview.evaluate("name=>location.hash=name", name)
            view = "security" if name.startswith("s/") else name
            preview.locator("#v-" + view).wait_for(state="visible")
            if name == "news":
                assert len(requests) == 3 and all("retry=" in q for q in requests[1:])
                assert preview.evaluate("S.length") == len(data["stocks"])
                preview.locator('#newscat [data-c="Technology"]').click()
                assert "NVIDIA" in preview.locator("#news").inner_text()
                assert "0 條" in preview.locator("#newsnote").inner_text()
            if name == "earnings":
                assert "等待核實" in preview.locator("#earn-recent").inner_text()
            if name == "about":
                assert "沿用 1 項" in preview.locator("#dchecks").inner_text()
            if name == "ipo":
                assert "S-1/A" in preview.locator("#ipo-source").text_content()
                assert "KCTST" not in preview.locator("#ipo-body").text_content()
            if name in ("news", "earnings"):
                boxes = preview.locator("#v-" + view + " details[data-market-widget]")
                assert boxes.count() == (2 if name == "news" else 1)
                for box in boxes.all():
                    assert not box.locator("iframe").count()
                    box.locator("summary").click()
                    box.locator("iframe").wait_for(state="attached")
                    box.locator("summary").click()
                    box.locator("iframe").wait_for(state="detached")
            assert not errors, (name, errors)
        assert "Test issuer" in preview.locator("#security-info").inner_text()
        preview.evaluate("location.hash='s/EXETF'")
        preview.locator("#v-etf").wait_for(state="visible")
        assert preview.url.endswith("#e/EXETF") and not errors, errors
        print("Verified site routes and on-demand embeds at", width)
        preview.close()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    check_site(browser)
    page = browser.new_page(viewport={"width":390, "height":820})
    widgets = ["earnings", "news", "calendar"]
    markup = "".join(f'<details data-market-widget="{key}"><summary>{key}</summary><div data-frame></div></details>'
                             for key in widgets)
    page.route("https://preview.invalid/", lambda route: route.fulfill(content_type="text/html", body=markup))
    page.goto("https://preview.invalid/")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:130]))
    page.on("response", lambda r: print("Frame status", r.status, r.url.split("?")[0][:104]) if r.request.resource_type == "document" else None)
    page.add_script_tag(path=str(Path("kcdt/static/market-widgets.js").resolve()))
    assert not page.locator("iframe").count()
    for key in widgets:
        box = page.locator(f'[data-market-widget="{key}"]')
        box.locator("summary").click()
        box.locator("iframe").wait_for(state="visible")
    lengths = []
    for key in widgets:
        frame = page.locator(f'[data-market-widget="{key}"] iframe').element_handle().content_frame()
        # No injected eval inside provider frames. Wait for the visible text
        # using the browser's locator, respecting the provider's own CSP.
        deadline = monotonic() + 22
        while True:
            body = frame.locator("body").inner_text().strip()
            if len(body) > 80 or monotonic() >= deadline:
                break
            page.wait_for_timeout(400)
        print("Widget", frame.url.split("?")[0].split("#")[0][:100], "text length", len(body))
        lengths.append(len(body))
        if len(body) < 80:
            print("Widget status", body)
    assert not errors, errors
    assert min(lengths) > 80, lengths
    for key in widgets:
        box = page.locator(f'[data-market-widget="{key}"]')
        assert box.locator("iframe").count() == 1
        assert box.locator("a").is_visible()
        assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        box.locator("summary").click()
        box.locator("iframe").wait_for(state="detached")
    browser.close()
