"""Isolated, read-only smoke test. No production session, quotes or account data."""
from pathlib import Path
from playwright.sync_api import sync_playwright


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="chrome")
    page = browser.new_page(viewport={"width":390, "height":820})
    widgets = ["earnings", "news", "calendar"]
    page.set_content("".join(f'<details data-market-widget="{key}"><summary>{key}</summary><div data-frame></div></details>'
                             for key in widgets))
    page.add_script_tag(path=str(Path("kcdt/static/market-widgets.js").resolve()))
    assert not page.locator("iframe").count()
    for key in widgets:
        box = page.locator(f'[data-market-widget="{key}"]')
        box.locator("summary").click()
        box.locator("iframe").wait_for(state="visible")
    page.wait_for_timeout(9000)
    for frame in page.frames[1:]:
        print("Widget", frame.url.split("?")[0].split("#")[0][:100], "text length", len(frame.locator("body").inner_text() or ""))
    for key in widgets:
        box = page.locator(f'[data-market-widget="{key}"]')
        assert box.locator("iframe").count() == 1
        assert box.locator("a").is_visible()
        assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        box.locator("summary").click()
        box.locator("iframe").wait_for(state="detached")
    browser.close()
