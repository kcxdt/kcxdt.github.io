"""Isolated, read-only smoke test. No production session, quotes or account data."""
from pathlib import Path
from playwright.sync_api import sync_playwright


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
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
    page.wait_for_timeout(9000)
    assert len(page.frames) == 4
    lengths = []
    for frame in page.frames[1:]:
        print("Widget", frame.url.split("?")[0].split("#")[0][:100], "text length", len(frame.locator("body").inner_text() or ""))
        body = frame.locator("body").inner_text().strip()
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
