import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse, urljoin

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# Category page: collect all PS5 console products, then inspect each product page.
CATEGORY_URL = (
    os.environ.get("PS5_URL", "").strip()
    or "https://direct.playstation.com/de-de/hardware/ps5"
)
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
STATE_FILE = Path("state.json")

IN_STOCK = [
    r"\bin den warenkorb\b",
    r"\bjetzt kaufen\b",
    r"\badd to cart\b",
    r"\bbuy now\b",
]
OUT_OF_STOCK = [
    r"\bderzeit nicht vorrätig\b",
    r"\bnicht zum kauf erhältlich\b",
    r"\bnicht verfügbar\b",
    r"\bausverkauft\b",
    r"\bout of stock\b",
    r"\btemporarily unavailable\b",
]

def send_telegram(message: str) -> None:
    response = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": False},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")

def classify(text: str) -> str:
    text = text.lower()
    unavailable = any(re.search(p, text, re.IGNORECASE) for p in OUT_OF_STOCK)
    available = any(re.search(p, text, re.IGNORECASE) for p in IN_STOCK)
    if available and not unavailable:
        return "available"
    if unavailable:
        return "unavailable"
    return "unknown"

def is_ps5_console(title: str, href: str) -> bool:
    value = f"{title} {href}".lower()
    # Keep console products and bundles; avoid games, controllers and accessories.
    if not re.search(r"\bps5\b|playstation.?5", value):
        return False
    excluded = (
        "controller", "dualsense", "headset", "portal", "zubehör",
        "accessor", "spiel", "game", "charging", "cover", "faceplate",
    )
    return not any(word in value for word in excluded)

def inspect_products():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            locale="de-DE",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        try:
            print(f"Prüfe PS5-Übersicht: {CATEGORY_URL}")
            page.goto(CATEGORY_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)

            candidates = page.locator("a[href]").evaluate_all("""els => els.map(a => ({
                title: (a.innerText || a.getAttribute('aria-label') || '').trim(),
                href: a.href
            }))""")

            products = {}
            for item in candidates:
                title = re.sub(r"\s+", " ", item["title"]).strip()
                href = item["href"].split("?")[0]
                parsed = urlparse(href)
                if parsed.scheme not in ("http", "https"):
                    continue
                if not is_ps5_console(title, href):
                    continue
                # Avoid links outside Sony's PlayStation Direct / PlayStation shop.
                if not (parsed.netloc.endswith("playstation.com")):
                    continue
                if href.rstrip("/") == page.url.rstrip("/"):
                    continue
                products[href] = title or "PS5-Konsole"

            print(f"Gefundene PS5-Produktlinks: {len(products)}")
            if not products:
                print("Keine PS5-Produktlinks auf der Übersichtsseite gefunden.")
                return "unknown", []

            results = []
            for href, title in products.items():
                detail = browser.new_page(locale="de-DE")
                try:
                    print(f"Prüfe Produkt: {title} – {href}")
                    detail.goto(href, wait_until="domcontentloaded", timeout=45000)
                    detail.wait_for_timeout(2500)
                    text = detail.locator("body").inner_text(timeout=15000).lower()
                    status = classify(text)
                    print(f"  Status: {status}")
                    results.append({"title": title, "url": href, "status": status})
                except PlaywrightTimeoutError:
                    print(f"  Status: unknown (Zeitüberschreitung)")
                    results.append({"title": title, "url": href, "status": "unknown"})
                finally:
                    detail.close()

            available = [r for r in results if r["status"] == "available"]
            if available:
                return "available", available
            if results and all(r["status"] == "unavailable" for r in results):
                return "unavailable", []
            return "unknown", []
        finally:
            browser.close()

def main() -> int:
    parsed = urlparse(CATEGORY_URL)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("PS5_URL muss eine gültige http(s)-URL sein.")

    status, available_products = inspect_products()
    print(f"Erkannter Gesamtstatus: {status}")

    previous_available = set()
    if STATE_FILE.exists():
        try:
            previous_data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            previous_available = set(previous_data.get("available_urls", []))
        except (json.JSONDecodeError, OSError):
            pass

    current_urls = {p["url"] for p in available_products}
    newly_available = [p for p in available_products if p["url"] not in previous_available]

    STATE_FILE.write_text(
        json.dumps(
            {"status": status, "category_url": CATEGORY_URL,
             "available_urls": sorted(current_urls)},
            ensure_ascii=False, indent=2
        ) + "\n",
        encoding="utf-8",
    )

    if newly_available:
        lines = [
            "🎮 Mögliche PS5-Verfügbarkeit bei PlayStation entdeckt!",
            "",
            "Bitte sofort selbst prüfen – die Erkennung kann ein Fehlalarm sein:",
        ]
        for product in newly_available[:10]:
            lines.append(f"- {product['title']}\n{product['url']}")
        send_telegram("\n".join(lines))
        print(f"Telegram-Alarm gesendet: {len(newly_available)} neues/n verfügbare/n Produkt/e.")
    elif status == "unknown":
        print("Kein eindeutiger Status. Es wurde kein Alarm ausgelöst.")
    else:
        print("Keine neue Verfügbarkeit erkannt.")

    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except PlaywrightTimeoutError as exc:
        print(f"Zeitüberschreitung beim Laden der PlayStation-Seite: {exc}", file=sys.stderr)
        sys.exit(1)
