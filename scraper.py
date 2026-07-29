"""
scraper.py
----------
Asynchroner Scraper für die Formel-1-News von Motorsport-Total.com.

Ablauf pro Durchlauf:
1. RSS-Feed laden und parsen (feedparser).
2. Für jeden Eintrag prüfen, ob der Link bereits in der Datenbank existiert.
3. Bildquelle bestimmen — bevorzugt direkt aus dem RSS-Eintrag selbst
   (enclosure/media:content), inkl. Auflösungs-Upgrade auf eine HD-Variante.
   Nur wenn der Feed-Eintrag kein Bild mitliefert, wird als Fallback die
   Artikelseite geladen und das og:image-Meta-Tag ausgelesen.
4. Neue Artikel speichern; doppelte Links (IntegrityError) werden elegant
   übersprungen statt einen Fehler zu werfen.

Wichtig: Jede externe Anfrage (Feed oder Artikelseite) ist einzeln
abgesichert. Ein Ausfall der Quellseite darf niemals den Scheduler oder das
gesamte Backend zum Absturz bringen — im schlimmsten Fall liefert ein
Durchlauf einfach 0 neue Artikel und wird beim nächsten Intervall erneut
versucht.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from time import mktime, struct_time
from typing import Optional

import feedparser
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database import F1News, async_session_maker

logger = logging.getLogger("f1_news.scraper")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# Hinweis: "https://motorsport-total.com" allein ist nur die HTML-Startseite
# und liefert kein gültiges RSS-XML — feedparser würde dort 0 Einträge
# finden. Der tatsächliche, offizielle Formel-1-RSS-Feed dieser Domain
# liegt unter folgendem Pfad und wird deshalb hier verwendet:
RSS_FEED_URL: str = "https://www.motorsport-total.com/rss/rss_formel-1.xml"

REQUEST_TIMEOUT: float = 10.0
USER_AGENT: str = "Mozilla/5.0 (compatible; F1NewsBot/1.0; +https://example.com/bot-info)"

# Motorsport-Total liefert Vorschaubilder oft mit einer Größenangabe im
# Dateinamen (z.B. "...bild_w100_h100..."). Dieses Pattern tauschen wir
# gegen eine hochauflösende Variante, damit Karten/Header-Bilder in der App
# scharf statt verpixelt aussehen.
_RESOLUTION_PATTERN = re.compile(r"_w\d+_h\d+")
_HD_RESOLUTION = "_w1200_h600"


def _upgrade_image_resolution(url: str) -> str:
    """Ersetzt eine erkannte Vorschaubild-Größenangabe durch eine HD-Variante.
    Bleibt die URL unverändert, falls das Muster nicht vorkommt (z.B. bei
    Bildern von einer anderen Quelle als Motorsport-Total)."""
    return _RESOLUTION_PATTERN.sub(_HD_RESOLUTION, url)


def _extract_rss_image(entry: "feedparser.FeedParserDict") -> Optional[str]:
    """Liest ein Artikelbild direkt aus dem RSS-Eintrag aus (enclosure- oder
    media:content-Tag) — kein zusätzlicher HTTP-Request nötig. Das ist der
    bevorzugte, schnellste und zuverlässigste Weg, da er nicht davon abhängt,
    dass die Artikelseite separat erreichbar ist."""
    # Klassisches <enclosure url="..." type="image/...">
    for enclosure in entry.get("enclosures", []) or []:
        url = enclosure.get("href") or enclosure.get("url")
        enc_type = (enclosure.get("type") or "").lower()
        if url and ("image" in enc_type or not enc_type):
            return _upgrade_image_resolution(url)

    # <media:content url="..."> (Media-RSS-Namespace)
    media_content = entry.get("media_content") or []
    if media_content:
        url = media_content[0].get("url")
        if url:
            return _upgrade_image_resolution(url)

    # <media:thumbnail url="...">
    media_thumb = entry.get("media_thumbnail") or []
    if media_thumb:
        url = media_thumb[0].get("url")
        if url:
            return _upgrade_image_resolution(url)

    return None


async def _extract_og_image(client: httpx.AsyncClient, article_url: str) -> Optional[str]:
    """Fallback, falls der RSS-Eintrag selbst kein Bild mitliefert: lädt die
    Artikelseite und extrahiert das og:image-Meta-Tag.

    Wirft absichtlich nie eine Exception nach außen: Schlägt das Laden oder
    Parsen fehl, wird der Artikel einfach ohne Bild gespeichert.
    """
    try:
        response = await client.get(
            article_url,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
    except (httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("Artikelseite nicht erreichbar (%s): %s", article_url, exc)
        return None

    try:
        soup = BeautifulSoup(response.text, "lxml")
        og_image_tag = soup.find("meta", attrs={"property": "og:image"})
        if og_image_tag is not None:
            content = og_image_tag.get("content")
            if content:
                return _upgrade_image_resolution(str(content))
    except Exception as exc:  # Absichtlich breit: Parsing-Edgecases dürfen nie crashen
        logger.warning("og:image konnte nicht geparst werden (%s): %s", article_url, exc)

    return None


def _parse_published_date(entry: "feedparser.FeedParserDict") -> datetime:
    """Bestmögliche Extraktion des Veröffentlichungsdatums aus einem
    Feed-Eintrag. Fällt auf die aktuelle Zeit zurück, falls nichts brauchbar
    geparst werden kann."""
    for key in ("published_parsed", "updated_parsed"):
        value: Optional[struct_time] = entry.get(key)
        if value:
            try:
                return datetime.fromtimestamp(mktime(value))
            except (TypeError, ValueError, OverflowError):
                continue
    return datetime.utcnow()


async def fetch_and_parse_news() -> int:
    """Haupteinstiegspunkt des Scrapers.

    Lädt den RSS-Feed, überspringt bereits bekannte Artikel, reichert neue
    Artikel mit einem Vorschaubild an (bevorzugt direkt aus dem Feed, sonst
    per og:image-Fallback von der Artikelseite) und speichert sie in der
    Datenbank.

    Gibt die Anzahl der neu eingefügten Artikel zurück. Diese Funktion wirft
    bewusst *keine* Exceptions nach außen — jeder Fehlerfall wird geloggt und
    führt höchstens dazu, dass in diesem Durchlauf weniger/keine neuen
    Artikel gespeichert werden.
    """
    logger.info("Starte News-Scrape von %s", RSS_FEED_URL)

    try:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            try:
                feed_response = await client.get(
                    RSS_FEED_URL,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": USER_AGENT},
                )
                feed_response.raise_for_status()
            except (httpx.HTTPError, httpx.TimeoutException) as exc:
                logger.error("RSS-Feed nicht erreichbar, überspringe diesen Durchlauf: %s", exc)
                return 0

            parsed_feed = feedparser.parse(feed_response.content)
            entries = parsed_feed.entries or []

            if not entries:
                logger.warning("RSS-Feed lieferte keine Einträge.")
                return 0

            inserted_count = 0

            async with async_session_maker() as session:
                # Alle bekannten Links in einer Anfrage laden, statt pro
                # Artikel einzeln nachzufragen (deutlich weniger DB-Roundtrips).
                existing_links_result = await session.execute(select(F1News.link))
                existing_links: set[str] = {row[0] for row in existing_links_result.all()}

                for entry in entries:
                    link: Optional[str] = entry.get("link")
                    title: Optional[str] = entry.get("title")

                    if not link or not title:
                        continue
                    if link in existing_links:
                        continue  # schon in der Datenbank — überspringen

                    summary: str = entry.get("summary", "") or ""
                    published_at: datetime = _parse_published_date(entry)

                    # Bevorzugt: Bild direkt aus dem RSS-Eintrag (kein Extra-Request).
                    image_url: Optional[str] = _extract_rss_image(entry)
                    if not image_url:
                        # Fallback: Artikelseite laden und og:image auslesen.
                        image_url = await _extract_og_image(client, link)

                    news_item = F1News(
                        title=title,
                        link=link,
                        summary=summary,
                        image_url=image_url,
                        published_at=published_at,
                    )
                    session.add(news_item)

                    try:
                        await session.commit()
                        inserted_count += 1
                        existing_links.add(link)
                        logger.info("Neuer Artikel gespeichert: %s", title)
                    except IntegrityError:
                        # Unique-Constraint auf 'link' — z.B. weil ein
                        # paralleler Lauf den Artikel gerade eingefügt hat.
                        # Elegant überspringen, kein Fehler nach außen.
                        await session.rollback()
                        continue
                    except Exception as exc:  # jeder andere DB-Fehler darf den Scraper nie stoppen
                        await session.rollback()
                        logger.error("DB-Fehler beim Speichern von '%s': %s", link, exc)
                        continue

            logger.info("Scrape abgeschlossen: %d neue(r) Artikel.", inserted_count)
            return inserted_count

    except Exception as exc:
        # Letztes Sicherheitsnetz: absolut jeder unerwartete Fehler landet
        # hier und wird nur geloggt — der Scheduler/das Backend läuft weiter.
        logger.exception("Unerwarteter Fehler im News-Scraper: %s", exc)
        return 0
