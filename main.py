"""
main.py
-------
FastAPI-Anwendung für die automatisierte F1-News-Pipeline.

- Beim Start (Lifespan-Event): Datenbank initialisieren, sofort einen ersten
  Scrape-Durchlauf anstoßen und danach den Scraper alle 10 Minuten im
  Hintergrund laufen lassen (AsyncIOScheduler).
- GET /api/v1/news: liefert die neuesten 20 Artikel, absteigend nach
  Veröffentlichungsdatum sortiert.
- GET /api/v1/health: einfacher Health-Check.

Starten mit:
    uvicorn main:app --reload
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import AsyncIterator, List, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import F1News, get_session, init_db
from scraper import fetch_and_parse_news

SCRAPE_INTERVAL_MINUTES: int = 10

# Ein einzelner, modulweiter Scheduler — läuft im selben Event-Loop wie FastAPI.
scheduler = AsyncIOScheduler()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Lifespan-Handler: Setup beim Start, sauberes Herunterfahren beim Stop."""
    # 1) Datenbank/Tabellen sicherstellen
    await init_db()

    # 2) Wiederkehrenden Hintergrund-Job registrieren. next_run_time=jetzt
    #    sorgt dafür, dass direkt beim Start ein erster Durchlauf passiert,
    #    statt erst nach 10 Minuten auf die ersten Daten zu warten.
    scheduler.add_job(
        fetch_and_parse_news,
        trigger="interval",
        minutes=SCRAPE_INTERVAL_MINUTES,
        id="f1_news_scrape",
        next_run_time=datetime.now(),
        max_instances=1,   # verhindert überlappende Scrape-Durchläufe
        coalesce=True,     # verpasste Durchläufe (z.B. nach Downtime) bündeln statt nachzuholen
        replace_existing=True,
    )
    scheduler.start()

    yield  # --- Anwendung läuft ---

    # 3) Sauber herunterfahren
    scheduler.shutdown(wait=False)


app = FastAPI(
    title="F1 News API",
    description="Automatisierte News-Pipeline für Motorsport-Total.com (Formel 1).",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS: mobile Apps / PWAs laufen oft ohne festen Origin bzw. von file://
# oder wechselnden Hosts aus — daher hier bewusst alle Origins erlaubt.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class NewsItem(BaseModel):
    """Response-Schema für einen einzelnen News-Artikel."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    link: str
    summary: Optional[str] = None
    image_url: Optional[str] = None
    published_at: datetime
    fetched_at: datetime


@app.get("/api/v1/news", response_model=List[NewsItem])
async def get_news(session: AsyncSession = Depends(get_session)) -> List[F1News]:
    """Gibt die neuesten 20 News-Artikel zurück (absteigend nach
    Veröffentlichungsdatum sortiert)."""
    result = await session.execute(
        select(F1News).order_by(F1News.published_at.desc()).limit(20)
    )
    return list(result.scalars().all())


@app.get("/api/v1/health")
async def health_check() -> dict[str, str]:
    """Einfacher Health-Check-Endpunkt, u.a. nützlich für Uptime-Monitoring."""
    return {"status": "ok"}
