import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

URL = os.environ.get("PS5_URL", "").strip() or "https://www.playstation.com/de-de/ps5/1-tb-disc/"
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
STATE_FILE = Path("state.json")

# Phrases observed on PlayStation's German product pages. Adjust if Sony changes its wording.
OUT_OF_STOCK = [
    r"derzeit nicht vorrätig",
    r"nicht zum kauf erhältlich",
    r"nicht verfügbar",
    r"ausverkauft",
    r"out of stock",
    r"temporarily unavailable",
]
IN_STOCK = [
    r"in den warenkorb",
    r"jetzt kaufen",
    r"add to cart",
    r"buy now",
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


def get_page_text() -> str:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="de-DE", user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ))
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            return page.locator("body").inner_text(timeout=20000).lower()
        finally:
            browser.close()


def classify(text: str) -> str:
    unavailable = any(re.search(pattern, text, re.IGNORECASE) for pattern in OUT_OF_STOCK)
    available = any(re.search(pattern, text, re.IGNORECASE) for pattern in IN_STOCK)

    # Avoid a false positive if an out-of-stock message is also present on the page.
    if available and not unavailable:
        return "available"
    if unavailable:
        return "unavailable"
    return "unknown"


def main() -> int:
    parsed = urlparse(URL)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("PS5_URL muss eine gültige http(s)-URL sein.")

    print(f"Prüfe: {URL}")
    text = get_page_text()
    status = classify(text)
    print(f"Erkannter Status: {status}")

    previous = "unknown"
    if STATE_FILE.exists():
        try:
            previous = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("status", "unknown")
        except (json.JSONDecodeError, OSError):
            pass

    STATE_FILE.write_text(
        json.dumps({"status": status, "url": URL}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if status == "available" and previous != "available":
        send_telegram(
            "🎮 Mögliche PS5-Verfügbarkeit bei PlayStation entdeckt!\n\n"
            "Bitte sofort selbst prüfen – die Erkennung kann ein Fehlalarm sein:\n" + URL
        )
        print("Telegram-Alarm gesendet.")
    elif status == "unknown":
        print("Kein eindeutiger Verfügbarkeitsstatus. Es wurde kein Alarm ausgelöst.")
    else:
        print("Keine neue Verfügbarkeit erkannt.")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PlaywrightTimeoutError as exc:
        print(f"Zeitüberschreitung beim Laden der PlayStation-Seite: {exc}", file=sys.stderr)
        sys.exit(1)
