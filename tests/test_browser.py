"""The grid in a real browser (skipped when Playwright or Chrome is missing).

Opens the page on a 5,000-row demo workbook, edits a cell through the
formula bar, checks the dependent cell updates, moves the history slider
back, and measures how long a redraw takes."""

import os
import shutil
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from sheet.bench import make_inputs
from sheet.history import Workbook
from sheet.server import make_handler

playwright = pytest.importorskip("playwright.sync_api")


def _chrome():
    for name in ("google-chrome", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    return None


@pytest.mark.skipif(_chrome() is None and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), reason="no Chrome")
def test_grid_edit_and_history():
    wb = Workbook.from_inputs(make_inputs(5000))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(wb))
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            kwargs = {"executable_path": _chrome()} if _chrome() else {}
            browser = p.chromium.launch(**kwargs)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_selector("td[data-r='0'][data-c='10']")
            assert page.inner_text("td[data-r='0'][data-c='10']") != ""
            before = page.inner_text("td[data-r='0'][data-c='10']")  # K1 = A1*B1
            page.click("td[data-r='0'][data-c='0']")
            page.fill("#formula", "7")
            start = time.perf_counter()
            page.press("#formula", "Enter")
            page.wait_for_function("document.querySelector(\"td[data-r='0'][data-c='0']\").innerText === '7'")
            redraw_ms = (time.perf_counter() - start) * 1000
            b1 = page.inner_text("td[data-r='0'][data-c='1']")
            assert page.inner_text("td[data-r='0'][data-c='10']") == str(7 * int(b1))
            # Back to state 0: the old value comes back.
            page.eval_on_selector("#slider", "el => { el.value = 0; el.dispatchEvent(new Event('input')); }")
            page.wait_for_function("document.body.classList.contains('past')")
            page.wait_for_function(f"document.querySelector(\"td[data-r='0'][data-c='10']\").innerText === '{before}'")
            browser.close()
        print(f"edit + redraw in the browser: {redraw_ms:.0f} ms")
        assert redraw_ms < 1000, redraw_ms
    finally:
        httpd.shutdown()
