import os
from pathlib import Path

from sqlalchemy import JSON, ForeignKey, String, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    remote_id: Mapped[int | None] = mapped_column(unique=True)
    name: Mapped[str] = mapped_column(String(120))
    countries: Mapped[list] = mapped_column(JSON)
    settings: Mapped[dict] = mapped_column(JSON)


class Stream(Base):
    __tablename__ = "streams"

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"), index=True)
    remote_id: Mapped[int | None] = mapped_column(unique=True)
    position: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    editable: Mapped[bool]
    published: Mapped[list] = mapped_column(JSON)
    draft: Mapped[list | None] = mapped_column(JSON(none_as_null=True))


def database_path() -> Path:
    return Path(os.getenv("ADROBOT_DB_FILE", "adrobot.sqlite3")).resolve()


def make_engine(path: Path):
    engine = create_engine(URL.create("sqlite", database=str(path)))

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA foreign_keys = ON")

    return engine


def make_sessions(path: Path):
    return sessionmaker(make_engine(path), expire_on_commit=False)
