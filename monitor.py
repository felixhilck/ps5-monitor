
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError


CATEGORY_URL = (
    os.environ.get("PS5_URL", "").strip()
    or "https://direct.playstation.com/de-de/hardware/ps5"
)

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = Path("state.json")


OUT_OF_STOCK = [
    "derzeit nicht vorrätig",
    "nicht zum kauf erhältlich",
    "nicht verfügbar",
    "ausverkauft",
    "out of stock",
    "temporarily unavailable",
]

PURCHASE_PHRASES = [
    "in den warenkorb",
    "add to cart",
    "jetzt kaufen",
    "buy now",
]


def send_telegram(message):
    response = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data={
            "chat_id": CHAT_ID,
            "text": message,
            "disable_web_page_preview": False,
        },
        timeout=20,
    )

    try:
        result = response.json()
    except ValueError:
        response.raise_for_status()
        raise RuntimeError("Ungültige Telegram-Antwort")

    if response.status_code != 200 or not result.get("ok"):
        raise RuntimeError(
            f"Telegram-Fehler: {result.get('description')}"
        )


def is_product_url(url):
    parsed = urlparse(url)

    return (
        parsed.scheme == "https"
        and parsed.netloc.lower() in (
            "playstation.com",
            "www.playstation.com",
            "direct.playstation.com",
        )
        and (
            "/product/" in parsed.path
            or "/api/pdp-redirect/" in parsed.path
        )
    )


def is_ps5_product(title, url):
    value = f"{title} {url}".lower()

    if not re.search(r"\bps5\b|playstation.?5", value):
        return False

    excluded = [
        "controller",
        "dualsense",
        "headset",
        "portal",
        "zubehör",
        "accessory",
        "spiel",
        "game",
        "charging",
        "cover",
        "faceplate",
    ]

    return not any(word in value for word in excluded)


def collect_products(page):
    candidates = page.locator("a[href]").evaluate_all("""
        elements => elements.map(a => ({
            title: (a.innerText || a.getAttribute("aria-label") || "").trim(),
            href: a.href
        }))
    """)

    products = {}

    for item in candidates:
        title = re.sub(r"\s+", " ", item["title"]).strip()
        url = item["href"].split("?")[0]

        if not is_product_url(item["href"]):
            continue

        if not is_ps5_product(title, item["href"]):
            continue

        products[item["href"]] = title or "PS5-Konsole"

    return products


def inspect_product(browser, url, title):
    page = browser.new_page(locale="de-DE")

    try:
        print(f"Prüfe Produkt: {title} – {url}")

        page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=45000,
        )

        page.wait_for_timeout(3000)

        final_url = page.url

        if "/product/" not in urlparse(final_url).path:
            print(
                f"Status: unknown "
                f"(keine Produktseite: {final_url})"
            )

            return {
                "title": title,
                "url": url,
                "status": "unknown",
            }

        body = page.locator("body").inner_text().lower()

        # Diagnose: explizite Nicht-verfügbar-Meldungen suchen.
        matched_phrase = next(
            (
                phrase
                for phrase in OUT_OF_STOCK
                if phrase in body
            ),
            None,
        )

        if matched_phrase:
            print(
                f"Status: unavailable "
                f"(Text: {matched_phrase})"
            )

            index = body.find(matched_phrase)

            print(
                "Kontext:",
                body[max(0, index - 150):index + 250],
            )

            return {
                "title": title,
                "url": final_url,
                "status": "unavailable",
            }

        # Nur sichtbare und aktive Kauf-Buttons prüfen.
        buttons = page.locator(
            "button, [role='button'], input[type='submit']"
        ).evaluate_all("""
            elements => elements.filter(el => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();

                return (
                    style.display !== "none" &&
                    style.visibility !== "hidden" &&
                    rect.width > 0 &&
                    rect.height > 0 &&
                    !el.disabled &&
                    el.getAttribute("aria-disabled") !== "true"
                );
            }).map(el => (
                el.innerText ||
                el.value ||
                el.getAttribute("aria-label") ||
                ""
            ).trim())
        """)

        for button in buttons:
            normalized = re.sub(
                r"\s+", " ", button
            ).strip().lower()

            if normalized in PURCHASE_PHRASES:
                print(
                    f"Status: available ({button})"
                )

                return {
                    "title": title,
                    "url": final_url,
                    "status": "available",
                }

        print(
            "Status: unknown "
            "(kein eindeutiger Kauf-Button)"
        )

        print(f"Gefundene Buttons: {buttons[:15]}")

        return {
            "title": title,
            "url": final_url,
            "status": "unknown",
        }

    except PlaywrightTimeoutError:
        print("Status: unknown (Timeout)")

        return {
            "title": title,
            "url": url,
            "status": "unknown",
        }

    finally:
        page.close()


def inspect_products():
    with sync_playwright() as p:
        browser = p.chromium.launch()

        page = browser.new_page(locale="de-DE")

        try:
            print(
                f"Prüfe PS5-Übersicht: {CATEGORY_URL}"
            )

            page.goto(
                CATEGORY_URL,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(5000)

            products = collect_products(page)

            print(
                "Gefundene offizielle PS5-Produktseiten: "
                f"{len(products)}"
            )

            if not products:
                return "unknown", []

            results = []

            for url, title in products.items():
                results.append(
                    inspect_product(browser, url, title)
                )

            available = [
                product
                for product in results
                if product["status"] == "available"
            ]

            if available:
                return "available", available

            if results and all(
                product["status"] == "unavailable"
                for product in results
            ):
                return "unavailable", []

            return "unknown", []

        finally:
            browser.close()


def load_previous_state():
    if not STATE_FILE.exists():
        return set()

    try:
        data = json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )

        return set(data.get("available_urls", []))

    except (json.JSONDecodeError, OSError, TypeError):
        return set()


def main():
    parsed = urlparse(CATEGORY_URL)

    if parsed.scheme not in ("http", "https"):
        raise ValueError("Ungültige PS5_URL")

    previous_available = load_previous_state()

    status, available_products = inspect_products()

    print(f"Erkannter Gesamtstatus: {status}")

    current_urls = {
        product["url"]
        for product in available_products
    }

    newly_available = [
        product
        for product in available_products
        if product["url"] not in previous_available
    ]

    # Bei unknown den letzten bestätigten Zustand behalten.
    if status == "available":
        saved_urls = current_urls

    elif status == "unavailable":
        saved_urls = set()

    else:
        saved_urls = previous_available

    STATE_FILE.write_text(
        json.dumps(
            {
                "status": status,
                "category_url": CATEGORY_URL,
                "available_urls": sorted(saved_urls),
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    if newly_available:
        lines = [
            "🎮 PS5-Verfügbarkeit bei PlayStation entdeckt!",
            "",
            "Bitte sofort im Shop prüfen:",
        ]

        for product in newly_available[:10]:
            lines.append(
                f"- {product['title']}\n{product['url']}"
            )

        send_telegram("\n".join(lines))

        print(
            "Telegram-Alarm gesendet: "
            f"{len(newly_available)} Produkt(e)."
        )

    elif status == "unknown":
        print(
            "Unklarer Status. Kein Alarm. "
            "Letzter bestätigter Zustand bleibt erhalten."
        )

    else:
        print("Keine neue Verfügbarkeit erkannt.")


if __name__ == "__main__":
    try:
        sys.exit(main())

    except Exception as exc:
        print(
            f"FEHLER: {exc}",
            file=sys.stderr,
        )
        sys.exit(1)
