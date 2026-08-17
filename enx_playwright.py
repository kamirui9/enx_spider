"""Nippon Express tracking scraper using Playwright browser automation - Optimized version.

This version optimizes for speed by:
1. Reusing a single browser instance across multiple queries
2. Disabling JavaScript (data is static HTML)
3. Aggressive resource blocking
4. Minimal wait times

Usage:
    from enx_playwright import query
    result = query("NEC47440772")
"""
import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional

from bs4 import BeautifulSoup, Tag
from playwright.sync_api import sync_playwright, Browser


SEARCH_URL = "https://e-nx.nipponexpress.com/faces/pages/sptrctrc/enx_sptrctrc_010.xhtml?"
DEFAULT_TRACKING_NUMBER = "NEC47440772"

# Auto-detect local Chromium driver placed in the project folder.
_CHROME_DIR = Path(__file__).resolve().parent / "chromium-1181" / "chrome-win"
_CHROME_EXE = _CHROME_DIR / "chrome.exe"

# JSF selectors
DROPDOWN_SELECTOR = '[id="enxSptrctrc010:trackingItems"]'
INPUT_SELECTOR = 'input[name="enxSptrctrc010:j_idt24"]'
SEARCH_BUTTON_SELECTOR = '[id="enxSptrctrc010:searchButton"]'
RESULT_TABLE_SELECTOR = 'table'

NO_DATA_PATTERNS = [
    re.compile(r"no data", re.IGNORECASE),
    re.compile(r"not found", re.IGNORECASE),
    re.compile(r"no records", re.IGNORECASE),
    re.compile(r"検索結果.*ありません", re.IGNORECASE),
    re.compile(r"該当データがありません", re.IGNORECASE),
]

# Resource patterns to block
BLOCKED_RESOURCE_TYPES = [
    "image",
    "font",
    "media",
]
BLOCKED_URL_PATTERNS = [
    "**/*.css",
    "**/*.woff*",
    "**/*.ttf",
    "**/*.otf",
    "**/jquery*.js",
    "**/primefaces*.js",
    "**/components.js",
    "**/core.js",
    "**/jquery-plugins.js",
    "**/enx_*.js",
    "**/enx_common.js",
    "**/enx_browsnoback.js",
    "**/ga.js",
    "**/analytics.js",
    "**/tracking.js",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.gif",
    "**/*.svg",
]

def _cell_text(cell: Tag) -> str:
    return " ".join(cell.get_text(separator=" ", strip=True).split())


def _table_to_dicts(table: Tag) -> List[Dict[str, str]]:
    """Convert a <table> to a list of row dicts."""
    rows: List[Dict[str, str]] = []

    header_cells: List[str] = []
    thead = table.find("thead")
    if thead:
        header_tr = thead.find("tr")
        if header_tr:
            header_cells = [_cell_text(th) for th in header_tr.find_all(["th", "td"])]

    if not header_cells:
        first_tr = table.find("tr")
        if first_tr:
            header_cells = [_cell_text(th) for th in first_tr.find_all("th")]

    if not header_cells:
        return rows

    # Replace empty headers with default names.
    header_cells = [name or f"Col_{i}" for i, name in enumerate(header_cells)]

    for tr in table.find_all("tr"):
        if tr.find_parent("thead"):
            continue
        tds = tr.find_all(["td", "th"])
        if not tds:
            continue
        if all(td.name == "th" for td in tds):
            continue

        values = [_cell_text(td) for td in tds]
        if not any(values):
            continue

        while len(values) < len(header_cells):
            values.append("")

        rows.append(dict(zip(header_cells, values)))

    return rows



def parse_tracking_html(html: str) -> Dict:
    """Parse the tracking HTML and return a dict with title and events."""
    soup = BeautifulSoup(html, "lxml")

    events: List[Dict[str, str]] = []
    for table in soup.find_all("table"):
        rows = _table_to_dicts(table)
        if rows:
            events = rows
            break

    text = soup.get_text(separator=" ", strip=True)
    no_data = any(pattern.search(text) for pattern in NO_DATA_PATTERNS)

    # If the only row is the "No records found" placeholder, clear the events.
    if len(events) == 1 and events[0].get("Status", "").lower() == "no records found.":
        events = []
        no_data = True

    return {
        "title": str(soup.title.string).strip() if soup.title and soup.title.string else "",
        "no_data": no_data,
        "events": events,
    }

def _block_resources(route):
    """Block unnecessary resources to speed up loading."""
    if route.request.resource_type in BLOCKED_RESOURCE_TYPES:
        route.abort()
        return
    for pattern in BLOCKED_URL_PATTERNS:
        if route.request.url.endswith(pattern.replace("**/*", "")) or pattern.replace("**/*", "") in route.request.url:
            route.abort()
            return
    route.continue_()


def _launch_browser(headless: bool = True):
    """Launch browser with JS disabled and minimal overhead."""
    p = sync_playwright().start()
    launch_kwargs = {
        "headless": headless,
        "args": [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--disable-images",
            "--blink-settings=imagesEnabled=false",
            "--disable-animations",
            "--disable-translate",
            "--disable-extensions",
            "--no-first-run",
            "--disable-background-timer-throttling",
        ],
    }
    if _CHROME_EXE.exists():
        launch_kwargs["executable_path"] = str(_CHROME_EXE)
    browser = p.chromium.launch(**launch_kwargs)
    return p, browser


def _query_with_existing_browser(browser, tracking_no: str) -> Dict:
    """Query a single tracking number using existing browser instance."""
    context = browser.new_context(
        java_script_enabled=False,
        bypass_csp=True,
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/115.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1280, "height": 720},
    )
    page = context.new_page()
    page.route("**/*", _block_resources)

    try:
        page.goto(SEARCH_URL, wait_until="commit", timeout=8000)
        page.wait_for_selector(DROPDOWN_SELECTOR, state="attached", timeout=3000)
        page.select_option(DROPDOWN_SELECTOR, index=1)
        page.wait_for_selector(INPUT_SELECTOR, state="attached", timeout=3000)
        page.fill(INPUT_SELECTOR, tracking_no)
        page.wait_for_selector(SEARCH_BUTTON_SELECTOR, state="attached", timeout=3000)
        page.click(SEARCH_BUTTON_SELECTOR)
        page.wait_for_load_state("networkidle", timeout=8000)
        html = page.content()
    finally:
        context.close()

    parsed = parse_tracking_html(html)
    return {
        "tracking_number": tracking_no,
        "title": parsed.get("title", ""),
        "no_data": parsed.get("no_data", False),
        "events": parsed.get("events", []),
    }


def query(tracking_no: str, headless: bool = True) -> Dict:
    """Query a single tracking number.

    This function launches a browser, performs the query, and closes the browser.
    For batch queries, use query_multiple() instead.

    Args:
        tracking_no: The tracking number to query.
        headless: Whether to run browser in headless mode. Default True.

    Returns:
        Dict with tracking_number, title, no_data, events.
    """
    p, browser = _launch_browser(headless)
    try:
        result = _query_with_existing_browser(browser, tracking_no)
        return result
    finally:
        browser.close()
        p.stop()


def query_multiple(tracking_numbers: List[str], headless: bool = True) -> List[Dict]:
    """Query multiple tracking numbers reusing single browser instance.

    Args:
        tracking_numbers: List of tracking numbers to query.
        headless: Whether to run browser in headless mode. Default True.

    Returns:
        List of result dicts, each containing tracking_number, title, no_data, events.
    """
    p, browser = _launch_browser(headless)
    results = []
    try:
        for tracking_no in tracking_numbers:
            result = _query_with_existing_browser(browser, tracking_no)
            results.append(result)
    finally:
        browser.close()
        p.stop()
    return results


if __name__ == '__main__':
    # Test with a single tracking number
    result = query("NEC47440772", headless=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))

    # Test with multiple tracking numbers
    print("\n--- Batch query test ---\n")
    tracking_numbers = [
        "NEC47440772", "NEC47507563", "NEC47440750",
        "NEC48825560", "NEC48822804", "NEC48824845", "NEC48822174"
    ]
    start = time.time()
    results = query_multiple(tracking_numbers, headless=True)
    elapsed = time.time() - start
    for res in results:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    print(f"\nTotal time for {len(tracking_numbers)} queries: {elapsed:.2f}s")
    print(f"Average per query: {elapsed/len(tracking_numbers):.2f}s")
