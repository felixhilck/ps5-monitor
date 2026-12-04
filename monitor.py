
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
    r"derzeit nicht vorrätig",
    r"nicht zum kauf erhältlich",
    r"nicht verfügbar",
    r"ausverkauft",
    r"out of stock",
    r"temporarily unavailable",
]

PURCHASE_BUTTONS = [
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
        and parsed.netloc.lower() == "direct.playstation.com"
        and parsed.path.startswith("/de-de/buy-consoles/")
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
        url = item["href"].split("?")[0].rstrip("/")

        if not is_product_url(url):
            continue

        if not is_ps5_product(title, url):
            continue

        products[url] = title or "PS5-Konsole"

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

        # Keine Weiterleitungen auf allgemeine PlayStation-Seiten zulassen.
        if not is_product_url(page.url):
            print("Status: unknown (Weiterleitung)")
            return {
                "title": title,
                "url": url,
                "status": "unknown",
            }

        body = page.locator("body").inner_text().lower()

        # Explizite Nicht-verfügbar-Meldungen haben Vorrang.
        if any(
            re.search(pattern, body, re.IGNORECASE)
            for pattern in OUT_OF_STOCK
        ):
            print("Status: unavailable")

            return {
                "title": title,
                "url": url,
                "status": "unavailable",
            }

        # Nur sichtbare, aktive Kauf-Buttons prüfen.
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

            if normalized in PURCHASE_BUTTONS:
                print(f"Status: available ({button})")

                return {
                    "title": title,
                    "url": url,
                    "status": "available",
                }

        print("Status: unknown (kein eindeutiger Kauf-Button)")

        return {
            "title": title,
            "url": url,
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
            print(f"Prüfe PS5-Übersicht: {CATEGORY_URL}")

            page.goto(
                CATEGORY_URL,
                wait_until="domcontentloaded",
                timeout=60000,
            )

            page.wait_for_timeout(5000)

            products = collect_products(page)

            print(
                f"Gefundene offizielle PS5-Produktseiten: "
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
                p for p in results
                if p["status"] == "available"
            ]

            if available:
                return "available", available

            if results and all(
                p["status"] == "unavailable"
                for p in results
            ):
                return "unavailable", []

            return "unknown", []

        finally:
            browser.close()


def main():
    parsed = urlparse(CATEGORY_URL)

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Ungültige PS5_URL")

    previous_available = set()

    if STATE_FILE.exists():
        try:
            previous = json.loads(
                STATE_FILE.read_text(encoding="utf-8")
            )

            previous_available = set(
                previous.get("available_urls", [])
            )

        except (json.JSONDecodeError, OSError):
            pass

    status, available_products = inspect_products()

    print(f"Erkannter Gesamtstatus: {status}")

    current_urls = {
        p["url"] for p in available_products
    }

    newly_available = [
        p for p in available_products
        if p["url"] not in previous_available
    ]

    # Bei unbekanntem Status den letzten bestätigten Zustand behalten.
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
            "🎮 PS5-Verfügbarkeit bei PlayStation Direct erkannt!",
            "",
            "Bitte sofort im Shop prüfen:",
        ]

        for product in newly_available[:10]:
            lines.append(
                f"- {product['title']}\n{product['url']}"
            )

        send_telegram("\n".join(lines))

        print(
            f"Telegram-Alarm gesendet: "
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
        print(f"FEHLER: {exc}", file=sys.stderr)
        sys.exit(1)
