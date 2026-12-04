# PS5-Verfügbarkeitsmonitor für PlayStation

Der Workflow prüft eine PlayStation-Produktseite alle fünf Minuten über GitHub Actions und schickt bei erkannter Verfügbarkeit eine Telegram-Nachricht. Der eigene Rechner muss dafür nicht laufen.

## Einrichtung

### 1. GitHub-Repository anlegen

1. Bei https://github.com anmelden.
2. Ein **neues öffentliches Repository** anlegen, z. B. `ps5-monitor`.
3. Die Dateien aus diesem Ordner in das Repository hochladen (Ordnerstruktur beibehalten) und committen.
4. In GitHub unter **Settings → Actions → General → Workflow permissions** sicherstellen, dass Schreibzugriff auf Inhalte erlaubt ist („Read and write permissions“).

Ein öffentliches Repository ist für diesen eng getakteten Zeitplan sinnvoll, weil GitHub Actions für Standard-Runner in öffentlichen Repositories kostenlos ist. Zeitpläne können dennoch verzögert starten; fünf Minuten sind kein garantierter Echtzeit-Takt.

### 2. Telegram-Bot erstellen

1. Telegram öffnen und nach **@BotFather** suchen.
2. `/newbot` senden und den Anweisungen folgen.
3. Den Bot-Token kopieren. **Nicht veröffentlichen und nicht in den Quellcode schreiben.**
4. Den neuen Bot öffnen und auf **Start** drücken oder `/start` senden.
5. Im Browser diese Adresse öffnen (TOKEN durch deinen Bot-Token ersetzen):
   `https://api.telegram.org/botTOKEN/getUpdates`
6. In der Antwort die Zahl bei `message` → `chat` → `id` suchen. Das ist deine Chat-ID.

### 3. GitHub-Secrets hinterlegen

Im Repository **Settings → Secrets and variables → Actions → New repository secret** öffnen und anlegen:

- `TELEGRAM_BOT_TOKEN` = Bot-Token aus BotFather
- `TELEGRAM_CHAT_ID` = deine Chat-ID

### 4. Produktseite festlegen

Unter **Settings → Secrets and variables → Actions → Variables → New repository variable** anlegen:

- Name: `PS5_URL`
- Value: die konkrete PlayStation-Produktseite, die überwacht werden soll

Als Ausgangspunkt kannst du die offizielle PS5-Übersichtsseite verwenden:
`https://direct.playstation.com/de-de/hardware/ps5`

Besser ist eine einzelne Produktdetailseite für genau das Modell, das du kaufen möchtest. Bei einer Übersichtsseite mit mehreren Modellen kann ein kaufbares Zubehör- oder Bundle-Angebot die Erkennung verfälschen.

### 5. Test starten

1. Repository → **Actions** öffnen.
2. „PS5 availability monitor“ auswählen.
3. **Run workflow** anklicken.
4. In den Logs prüfen, ob `Erkannter Status` sinnvoll ist.

Danach läuft die Prüfung automatisch alle fünf Minuten. Eine Telegram-Nachricht wird beim Wechsel zu „available“ gesendet. Ein unklarer Seitenstatus löst bewusst keinen Alarm aus.

### 6. Zuverlässiger 5-Minuten-Takt über cron-job.org

GitHubs eigener Zeitplan (`schedule`) startet oft verspätet oder gar nicht. Deshalb löst der kostenlose Dienst cron-job.org den Workflow alle fünf Minuten über die GitHub-API aus. Der GitHub-Zeitplan läuft nur noch alle 30 Minuten als Rückfallebene.

**a) GitHub-Token erstellen** (nur für dieses Repo, darf nur Workflows starten)

1. GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**
2. Name: `cron-job-ps5-monitor`, Ablaufdatum: möglichst lang (Erinnerung im Kalender setzen)
3. **Repository access → Only select repositories → `ps5-monitor`**
4. **Permissions → Repository permissions → Actions: Read and write** (sonst nichts)
5. Token kopieren. Er wird nur einmal angezeigt.

**b) Cronjob anlegen** auf https://console.cron-job.org (kostenloses Konto)

- URL: `https://api.github.com/repos/felixhilck/ps5-monitor/actions/workflows/ps5-monitor.yml/dispatches`
- Zeitplan: alle 5 Minuten
- Erweitert → Request-Methode: **POST**
- Header:
  - `Authorization`: `Bearer <TOKEN>`
  - `Accept`: `application/vnd.github+json`
  - `X-GitHub-Api-Version`: `2022-11-28`
  - `Content-Type`: `application/json`
- Request-Body: `{"ref":"main"}`
- Benachrichtigung bei Fehlschlag aktivieren

Erfolg erkennt man an der Antwort **204** in der Verlaufsansicht von cron-job.org und an neuen Läufen mit dem Auslöser `workflow_dispatch` unter **Actions**. Bei **401** ist der Token falsch oder abgelaufen, bei **403/404** fehlt die Berechtigung „Actions: Read and write“ oder das Repo ist nicht ausgewählt.

## Wichtige Hinweise

- Die Erkennung basiert auf sichtbaren Texten wie „In den Warenkorb“ und „Derzeit nicht vorrätig“. PlayStation kann Texte oder Seitentechnik ändern; dann müssen die Suchbegriffe in `monitor.py` angepasst werden.
- Ein Alarm ist ein Hinweis, keine Kaufgarantie. Bitte Verfügbarkeit und Checkout selbst auf PlayStation prüfen.
- Die Website kann automatisierte Abrufe blockieren oder begrenzen. Der Workflow ist bewusst auf fünf Minuten begrenzt; bitte nicht häufiger ausführen.
- GitHub Actions kann geplante Läufe verzögern. Der Fünf-Minuten-Takt ist das kürzeste zulässige Intervall, aber keine garantierte Ausführungszeit.
- Der Workflow speichert den letzten Status in `state.json`, damit nicht bei jedem Lauf erneut eine Nachricht geschickt wird.
