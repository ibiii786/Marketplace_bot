import os
import random
import re
import urllib.parse
from typing import Any, Dict, List, Optional
import emoji
from playwright.sync_api import (
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

# Predefined pool of realistic desktop User-Agent headers
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.3; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
]

# Preset keywords and target cities for targeted market analysis
DEFAULT_KEYWORDS = [
    "iPhone 15",
    "PlayStation 5",
    "MacBook Pro",
    "Gaming PC",
    "Nintendo Switch",
    "Sofa Couch",
    "Dining Table",
    "Mountain Bike",
    "Electric Scooter",
    "Apple Watch",
]

DEFAULT_LOCATIONS = [
    "newyork",
    "losangeles",
    "chicago",
    "houston",
    "phoenix",
    "toronto",
]

SESSION_FILE_PATH = os.path.join("data", "facebook_session.json")


def is_session_saved(session_path: str = SESSION_FILE_PATH) -> bool:
    """
    Checks if a valid Facebook session state file exists on disk.
    """
    return os.path.exists(session_path) and os.path.getsize(session_path) > 10


def clear_saved_session(session_path: str = SESSION_FILE_PATH) -> bool:
    """
    Deletes the saved Facebook session state file.
    """
    if os.path.exists(session_path):
        try:
            os.remove(session_path)
            return True
        except Exception:
            return False
    return False


def interactive_facebook_login(
    session_path: str = SESSION_FILE_PATH,
    wait_timeout_seconds: int = 180,
) -> Dict[str, Any]:
    """
    Opens a visible Chromium browser window allowing the user to manually log in
    to their Facebook account (supporting 2FA, approvals, etc.).
    Once login is detected or finished, exports cookies and storage state to disk.
    """
    os.makedirs(os.path.dirname(os.path.abspath(session_path)), exist_ok=True)
    user_agent = get_random_user_agent()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--start-maximized",
            ],
        )
        context = browser.new_context(
            user_agent=user_agent,
            viewport=None,
            locale="en-US",
        )
        page = context.new_page()

        try:
            page.goto("https://www.facebook.com/login", timeout=45000)

            # Wait loop checking if user logs in successfully
            start_time = os.times().elapsed
            logged_in = False

            while (os.times().elapsed - start_time) < wait_timeout_seconds:
                current_url = page.url.lower()

                # Indicators of successful authentication
                is_logged_in_url = ("facebook.com" in current_url) and ("login" not in current_url) and ("checkpoint" not in current_url)
                has_nav = False
                try:
                    has_nav = page.locator('div[role="navigation"], [aria-label="Facebook"], [aria-label="Your profile"]').first.is_visible(timeout=1000)
                except Exception:
                    has_nav = False

                if is_logged_in_url or has_nav:
                    logged_in = True
                    page.wait_for_timeout(3000)  # Allow cookies to settle
                    break

                page.wait_for_timeout(2000)

            if logged_in:
                context.storage_state(path=session_path)
                return {
                    "success": True,
                    "message": "Facebook session successfully authenticated and saved locally!",
                }
            else:
                # Save whatever state exists in case user reached another page
                context.storage_state(path=session_path)
                if is_session_saved(session_path):
                    return {
                        "success": True,
                        "message": "Saved session state to disk.",
                    }
                return {
                    "success": False,
                    "message": "Login timeout reached without detecting active session.",
                }
        except Exception as e:
            return {
                "success": False,
                "message": f"Error during interactive login: {e}",
            }
        finally:
            context.close()
            browser.close()


def get_random_user_agent() -> str:
    """Returns a random user agent from the pool."""
    return random.choice(USER_AGENTS)


def build_marketplace_url(keyword: str, location: Optional[str] = None) -> str:
    """
    Constructs a Facebook Marketplace search URL.
    Encodes keyword and normalizes location slug.
    """
    encoded_query = urllib.parse.quote(keyword.strip())
    if location and location.strip():
        loc_slug = re.sub(r"[^a-zA-Z0-9]", "", location.strip().lower())
        return f"https://www.facebook.com/marketplace/{loc_slug}/search/?query={encoded_query}"
    return f"https://www.facebook.com/marketplace/search/?query={encoded_query}"


# Global stop flag for responsive cancellation from UI
_STOP_FLAG = False


def request_stop() -> None:
    """Signals any active scraping job to stop immediately and return collected items."""
    global _STOP_FLAG
    _STOP_FLAG = True


def reset_stop() -> None:
    """Resets the stop signal flag before starting a new scrape."""
    global _STOP_FLAG
    _STOP_FLAG = False


def is_stop_requested() -> bool:
    """Checks if a stop has been requested."""
    return _STOP_FLAG


def count_emojis_in_text(text: str) -> int:
    """
    Counts total emoji occurrences in a string using the emoji library.
    """
    if not text:
        return 0
    try:
        return emoji.emoji_count(text)
    except Exception:
        return 0


def scrape_marketplace_page(
    page: Page,
    target_url: str,
    rows_to_skip: int = 2,
    items_per_row: int = 4,
    scroll_cycles: int = 2,
) -> List[Dict[str, Any]]:
    """
    Navigates to the Marketplace URL, executes scrolling for lazy load,
    skips sponsored and sticky rows, and extracts organic listing data defensively.
    Aborts gracefully if stop is requested.
    """
    organic_listings: List[Dict[str, Any]] = []

    try:
        page.goto(target_url, timeout=30000, wait_until="domcontentloaded")
        try:
            page.wait_for_selector('div[role="main"]', timeout=15000)
        except PlaywrightTimeoutError:
            # Fallback if main role container takes longer or differs
            page.wait_for_timeout(3000)

        # Scroll down incrementally to trigger lazy loading
        for _ in range(scroll_cycles):
            if is_stop_requested():
                print("Scrape stopped by user during scroll.")
                break
            try:
                page.mouse.wheel(0, 2000)
                page.wait_for_timeout(2000)
            except Exception:
                break

        if is_stop_requested():
            return organic_listings

        # Locate listing cards
        listing_cards = page.locator('div[role="main"] div.x1i10hfl')
        count = listing_cards.count()

        if count == 0:
            # Fallback selector for marketplace link cards
            listing_cards = page.locator('a[href*="/marketplace/item/"]')
            count = listing_cards.count()

        items_to_skip = rows_to_skip * items_per_row
        for i in range(count):
            if is_stop_requested():
                print("Scrape stopped by user during listing extraction.")
                break

            if i < items_to_skip:
                continue

            card = listing_cards.nth(i)

            try:
                # Extract inner text for sponsored noise filtering
                try:
                    card_text = card.inner_text(timeout=2000)
                except Exception:
                    card_text = ""

                if "sponsored" in card_text.lower():
                    continue

                # Title extraction
                title = "Unknown Title"
                try:
                    title_elem = card.locator('span[dir="auto"]').first
                    extracted_title = title_elem.inner_text(timeout=2000).strip()
                    if extracted_title:
                        title = extracted_title
                except Exception:
                    title = "Unknown Title"

                # Price extraction & cleaning
                cleaned_price = 0.0
                try:
                    price_elem = card.locator('span:has-text("$")').first
                    raw_price = price_elem.inner_text(timeout=2000)
                    price_digits = re.sub(r"[^\d.]", "", raw_price)
                    if price_digits:
                        cleaned_price = float(price_digits)
                except Exception:
                    cleaned_price = 0.0

                # Image URL extraction
                image_url: Optional[str] = None
                try:
                    img_elem = card.locator("img").first
                    image_url = img_elem.get_attribute("src", timeout=2000)
                except Exception:
                    image_url = None

                # Description / snippet extraction
                description = ""
                try:
                    all_spans = card.locator("span").all_inner_texts()
                    # Filter out title and price to find additional description/location snippets
                    snippets = [
                        s.strip()
                        for s in all_spans
                        if s.strip() and s.strip() != title and "$" not in s
                    ]
                    description = " | ".join(snippets)
                except Exception:
                    description = ""

                # Emoji count across title and card text
                combined_text = f"{title} {card_text}"
                emoji_cnt = count_emojis_in_text(combined_text)

                if title != "Unknown Title" and cleaned_price > 0:
                    organic_listings.append(
                        {
                            "title": title,
                            "price": cleaned_price,
                            "image_url": image_url,
                            "description": description,
                            "emoji_count": emoji_cnt,
                        }
                    )
            except PlaywrightTimeoutError:
                continue
            except Exception:
                continue

    except Exception as e:
        print(f"Error scraping {target_url}: {e}")

    return organic_listings


def run_scrape_session(
    keyword: str,
    location: str,
    headless: bool = True,
    rows_to_skip: int = 2,
    items_per_row: int = 4,
    scroll_cycles: int = 2,
    session_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Spawns an isolated Playwright browser instance with realistic desktop headers,
    loads authenticated Facebook session state if available, executes scraping on
    the constructed URL, and returns organic listings.
    """
    reset_stop()
    target_url = build_marketplace_url(keyword, location)
    user_agent = get_random_user_agent()
    results: List[Dict[str, Any]] = []

    if session_path is None and is_session_saved(SESSION_FILE_PATH):
        session_path = SESSION_FILE_PATH

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context_kwargs: Dict[str, Any] = {
            "user_agent": user_agent,
            "viewport": {"width": 1440, "height": 900},
            "locale": "en-US",
        }
        if session_path and is_session_saved(session_path):
            context_kwargs["storage_state"] = session_path

        context: BrowserContext = browser.new_context(**context_kwargs)
        page = context.new_page()

        try:
            results = scrape_marketplace_page(
                page=page,
                target_url=target_url,
                rows_to_skip=rows_to_skip,
                items_per_row=items_per_row,
                scroll_cycles=scroll_cycles,
            )
        finally:
            context.close()
            browser.close()

    # Annotate results with search parameters
    for item in results:
        item["keyword"] = keyword
        item["location"] = location

    return results


def analyze_title_word_frequencies(listings: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """
    Analyzes frequency of recurring title words and computes their average price points.
    Filters common stopwords.
    """
    stopwords = {
        "a", "an", "the", "and", "or", "in", "on", "at", "to", "for", "with",
        "of", "by", "from", "is", "new", "used", "like", "condition", "-", "&",
    }
    word_stats: Dict[str, List[float]] = {}

    for item in listings:
        title = item.get("title", "")
        price = item.get("price", 0.0)
        # Tokenize and normalize
        words = re.findall(r"\b[A-Za-z0-9]{2,}\b", title.lower())
        seen_words = set(words) - stopwords
        for word in seen_words:
            if word not in word_stats:
                word_stats[word] = []
            word_stats[word].append(price)

    results: Dict[str, Dict[str, Any]] = {}
    for word, prices in word_stats.items():
        results[word] = {
            "count": len(prices),
            "avg_price": round(sum(prices) / len(prices), 2) if prices else 0.0,
        }

    return results
