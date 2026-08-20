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

    # The source page leaves its last two tracking-event headers blank. Use
    # business-readable names based on their values and the source field IDs.
    empty_header_names = {
        3: "Reference / Flight Details",
        4: "Routing / Remarks",
    }
    header_cells = [
        name or empty_header_names.get(i, f"Column {i + 1}")
        for i, name in enumerate(header_cells)
    ]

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



TRACKING_INFORMATION_FIELDS = {
    "H.BL/AWB": "hbl_awb",
    "AWB Date": "awb_date",
    "Mode of Transport": "mode_of_transport",
    "Latest Status": "latest_status",
    "Port of Departure": "port_of_departure",
    "Port of Destination": "port_of_destination",
    "NO. OF PACKAGES": "number_of_packages",
    "WEIGHT": "weight",
}


def _parse_search_information(soup: BeautifulSoup) -> Dict[str, str]:
    """Parse Search Reference and Search No. from the result page header."""
    information: Dict[str, str] = {}
    fields = {
        "Search Reference": "search_reference",
        "Search No.": "search_number",
    }

    for item in soup.select(".tracking_information_header_search_wrap"):
        values = [_cell_text(span) for span in item.select(".info_search_label")]
        if len(values) < 2:
            continue
        label = values[0].rstrip(" :")
        field_name = fields.get(label)
        if field_name:
            information[field_name] = values[1]

    return information


def _parse_tracking_information(soup: BeautifulSoup) -> Dict[str, str]:
    """Parse the overview fields below the Tracking Information heading."""
    information: Dict[str, str] = {}

    for item in soup.select(".info_item"):
        label_element = item.select_one(".info_label")
        if not label_element:
            continue

        label = _cell_text(label_element)
        field_name = TRACKING_INFORMATION_FIELDS.get(label)
        if not field_name:
            # Ignore labels outside the Tracking Information overview.
            continue

        # Read the complete item rather than only info_text. Units such as
        # "kgs" are rendered in a sibling element on the source page.
        value = _cell_text(item)
        if value.startswith(label):
            value = value[len(label):].strip()
        information[field_name] = value

    return information


def _parse_flight_schedule(soup: BeautifulSoup) -> List[Dict[str, str]]:
    """Parse actual and planned departure/arrival schedule cards."""
    schedule: List[Dict[str, str]] = []

    for box in soup.select(".box"):
        stage_element = box.find("span", class_="info_label", recursive=False)
        if not stage_element:
            continue
        stage = _cell_text(stage_element)

        for detail in box.select(":scope > .box_detail"):
            status_image = detail.select_one("img.status_image")
            status_src = status_image.get("src", "") if status_image else ""
            schedule_type = "actual" if "actual" in status_src else "planned"

            location_element = detail.select_one(".city_air")
            location = _cell_text(location_element) if location_element else ""

            flight_element = detail.select_one(".display_flex .flight_no_date_air")
            flight_number = _cell_text(flight_element) if flight_element else ""

            event = ""
            date_time = ""
            for candidate in detail.select(".flight_no_date_air"):
                candidate_text = _cell_text(candidate)
                date_match = re.search(r"\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}", candidate_text)
                if not date_match:
                    continue
                date_time = date_match.group(0)
                event_element = candidate.find("span")
                event = _cell_text(event_element) if event_element else candidate_text[:date_match.start()].strip()
                break

            schedule.append({
                "stage": stage,
                "schedule_type": schedule_type,
                "location": location,
                "flight_number": flight_number,
                "event": event,
                "date_time": date_time,
            })

    return schedule


def parse_tracking_html(html: str) -> Dict:
    """Parse overview, flight schedule and tracking events from the result page."""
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
        "search_information": _parse_search_information(soup),
        "tracking_information": _parse_tracking_information(soup),
        "flight_schedule": _parse_flight_schedule(soup),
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
        "search_information": parsed.get("search_information", {}),
        "tracking_information": parsed.get("tracking_information", {}),
        "flight_schedule": parsed.get("flight_schedule", []),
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
        Dict with tracking_number, title, no_data, tracking information,
        flight schedule and events.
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
        List of result dicts containing overview, flight schedule and events.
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
