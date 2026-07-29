# F1 News API

Automatisierte, asynchrone News-Pipeline für Formel-1-News von Motorsport-Total.com.

## Dateistruktur

```
f1-news-api/
├── main.py            # FastAPI-App, CORS, Endpunkte, Scheduler-Lifespan
├── database.py         # Async SQLAlchemy-Setup + F1News-Model
├── scraper.py           # RSS-Parsing + og:image-Scraping + DB-Persistenz
├── requirements.txt
├── render.yaml          # Render-Blueprint (korrekte Python-Runtime + Start Command)
└── f1_news.db          # wird automatisch beim ersten Start erzeugt
```

## Installation

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Starten

```bash
uvicorn main:app --reload
```

Die API läuft danach unter `http://127.0.0.1:8000`.

- `GET /api/v1/news` — die neuesten 20 Artikel (JSON)
- `GET /api/v1/health` — Health-Check
- `GET /docs` — interaktive Swagger-Dokumentation (automatisch von FastAPI)

Beim Start wird sofort ein erster Scrape-Durchlauf angestoßen, danach läuft
der Scraper automatisch alle 10 Minuten im Hintergrund weiter — ganz ohne
manuelles Eingreifen.

## Hinweis zur Feed-URL

Die eigentliche RSS-Feed-URL von Motorsport-Total.com liegt unter
`https://www.motorsport-total.com/rss/rss_formel-1.xml` (die bloße Domain
`https://motorsport-total.com` liefert nur die HTML-Startseite und lässt
sich nicht als Feed parsen). Diese korrekte URL ist in `scraper.py` als
`RSS_FEED_URL` hinterlegt.

## Deployment auf Render

Render hat dein Projekt vermutlich automatisch als **Node.js**-Projekt erkannt
(daher der Fehler `yarn start` / `Couldn't find a package.json`). Das lässt
sich auf zwei Wegen beheben:

### Weg A — bestehenden Service reparieren (schnell)

Im Render-Dashboard beim betroffenen Service → **Settings**:

1. **Language/Runtime** auf **Python 3** stellen (falls dort als Node
   geführt, muss der Service ggf. neu als "Python"-Web-Service angelegt
   werden — Render erlaubt keinen nachträglichen Runtime-Wechsel).
2. **Build Command**: `pip install -r requirements.txt`
3. **Start Command**: `uvicorn main:app --host 0.0.0.0 --port $PORT`
   (wichtig: `--host 0.0.0.0` und `$PORT`, nicht `127.0.0.1:8000` —
   sonst findet Render den Server nicht, selbst wenn er startet.)
4. **Manual Deploy** → **Deploy latest commit**.

### Weg B — sauberer Neuaufbau über render.yaml (empfohlen)

Die Datei `render.yaml` in diesem Projekt ist ein sogenanntes **Render
Blueprint** und konfiguriert Runtime, Build- und Start-Command automatisch
korrekt. Dazu im Render-Dashboard:

1. Bestehenden fehlerhaften Service löschen (oder ignorieren).
2. **New** → **Blueprint** → das GitHub-Repo mit diesem Projekt auswählen.
3. Render liest `render.yaml` automatisch aus und legt den Service mit den
   richtigen Einstellungen an — kein manuelles Konfigurieren mehr nötig.

### Nach erfolgreichem Deploy

Die von Render vergebene URL (z.B. `https://f1-news-api.onrender.com`) ist
die, die du in der PWA unter **Einstellungen → Eigenes News-Backend**
einträgst.

**Hinweis zum kostenlosen Render-Plan:** Free-Web-Services schlafen nach
15 Minuten Inaktivität ein und brauchen beim nächsten Aufruf ~30–60
Sekunden zum Aufwachen. Das betrifft auch den Scheduler — im Schlafzustand
läuft er nicht. Für einen wirklich durchgehend laufenden Hintergrund-Job
ist ein bezahlter Plan (oder ein externer Cron-Ping alle paar Minuten auf
`/api/v1/health`, um den Service wachzuhalten) nötig.

