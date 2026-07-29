"""
database.py
------------
Asynchrone Datenbankschicht auf Basis von SQLAlchemy 2.0 (async engine) und
SQLite (über den aiosqlite-Treiber). Definiert das F1News-Model sowie
Hilfsfunktionen zum Initialisieren der Datenbank und zum Erzeugen von
Sessions (als FastAPI-Dependency nutzbar).
"""

from __future__ import annotations

from datetime import datetime
from typing import AsyncGenerator, Optional

from sqlalchemy import DateTime, String, Text, UniqueConstraint
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# SQLite-Datei liegt im selben Verzeichnis wie die App.
DATABASE_URL: str = "sqlite+aiosqlite:///./f1_news.db"

# echo=False im Produktivbetrieb; für Debugging kurzzeitig auf True setzen.
engine = create_async_engine(DATABASE_URL, echo=False, future=True)

async_session_maker = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    class_=AsyncSession,
)


class Base(DeclarativeBase):
    """Deklarative Basisklasse für alle ORM-Modelle."""


class F1News(Base):
    """Ein einzelner, gescrapter Formel-1-News-Artikel."""

    __tablename__ = "f1_news"
    __table_args__ = (UniqueConstraint("link", name="uq_f1_news_link"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    link: Mapped[str] = mapped_column(String(1000), nullable=False, unique=True, index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    image_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)

    def __repr__(self) -> str:  # pragma: no cover - nur fürs Debugging
        return f"<F1News id={self.id} title={self.title!r}>"


async def init_db() -> None:
    """Legt beim Start alle Tabellen an, falls sie noch nicht existieren."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI-Dependency: liefert eine kurzlebige, sauber geschlossene
    AsyncSession pro Request."""
    async with async_session_maker() as session:
        yield session
