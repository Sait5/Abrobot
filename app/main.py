import re
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .db import Campaign, Stream, database_path, make_sessions
from .editor import InvalidEdit, edit, merge_remote, remote_payload
from .keitaro import DEMO_CATALOG, Keitaro, TrackerError, read_config

STATIC = Path(__file__).with_name("static")
PositiveId = Annotated[int, Field(gt=0)]


class NewCampaign(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    countries: list[str] = Field(min_length=1, max_length=30)
    offer_id: PositiveId
    domains: PositiveId
    groups: PositiveId
    sources: PositiveId

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Введите название кампании без управляющих символов.")
        return value

    @field_validator("countries")
    @classmethod
    def normalize_countries(cls, values):
        cleaned = [value.strip().upper() for value in values]
        if any(not re.fullmatch(r"[A-Z]{2}", value) for value in cleaned):
            raise ValueError("Используйте двубуквенные коды стран, например AU.")
        return list(dict.fromkeys(cleaned))


class OfferEdit(BaseModel):
    action: Literal["add", "remove", "restore", "pin", "unpin"]
    offer_id: PositiveId
    share: int | None = Field(default=None, ge=1, le=100)


def campaign_view(campaign):
    return {"id": campaign.id, "remote_id": campaign.remote_id, "name": campaign.name,
            "countries": campaign.countries, "settings": campaign.settings}


def stream_view(stream):
    return {"id": stream.id, "name": stream.name, "editable": stream.editable,
            "dirty": stream.draft is not None,
            "offers": stream.published if stream.draft is None else stream.draft}


def active_weights(offers):
    return {item["offer_id"]: item["share"] for item in offers if item.get("state", "active") == "active"}


def create_app(path=None, *, tracker=None, use_environment=False):
    sessions = make_sessions(path or database_path())
    mutation_lock = Lock()
    if use_environment:
        key, prefix = read_config()
        tracker = Keitaro(key, prefix) if key else None

    @asynccontextmanager
    async def lifespan(_):
        yield
        if tracker:
            tracker.client.close()
        sessions.kw["bind"].dispose()

    app = FastAPI(title="Adrobot", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.middleware("http")
    async def protect_local_ui(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            (origin and origin != f"{request.url.scheme}://{request.url.netloc}")
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": "Запрос с другого сайта отклонён."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(TrackerError)
    async def tracker_error(_, error):
        return JSONResponse({"detail": str(error)}, status_code=502)

    @app.exception_handler(InvalidEdit)
    async def invalid_edit(_, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    def session():
        with sessions() as database:
            yield database

    def catalog():
        return tracker.catalog() if tracker else DEMO_CATALOG

    def allowed_campaign(database, campaign_id):
        campaign = database.get(Campaign, campaign_id)
        if not campaign or bool(tracker) != (campaign.remote_id is not None):
            raise HTTPException(404, "Кампания не найдена.")
        if tracker and not campaign.name.startswith(tracker.prefix):
            raise HTTPException(404, "Кампания не найдена.")
        return campaign

    def list_streams(database, campaign):
        return database.scalars(select(Stream).where(Stream.campaign_id == campaign.id).order_by(Stream.position, Stream.id)).all()

    def update_snapshot(database, campaign, incoming):
        previous = {stream.remote_id: stream for stream in list_streams(database, campaign)}
        for row in incoming:
            stream = previous.pop(row["id"], None)
            if stream is None:
                stream = Stream(campaign_id=campaign.id, remote_id=row["id"], published=[])
                database.add(stream)
            elif stream.draft is not None and active_weights(remote_payload(stream.published)) != active_weights(row.get("offers") or []):
                raise HTTPException(409, "Поток изменён в эмуляторе. Отмените черновик и повторите загрузку.")
            stream.name = row["name"]
            stream.position = row.get("position", 0)
            stream.published = merge_remote(stream.published, row.get("offers") or [])
            stream.editable = bool(stream.published) or row.get("schema") == "landings"
        for stream in previous.values():
            if stream.draft is not None:
                raise HTTPException(409, "Поток удалён в эмуляторе. Сначала отмените его черновик.")
            database.delete(stream)

    def import_campaign(database, remote_id, countries=None):
        row = tracker.campaign(remote_id)
        campaign = database.scalar(select(Campaign).where(Campaign.remote_id == remote_id))
        if campaign is None:
            campaign = Campaign(remote_id=remote_id, countries=countries or [])
            database.add(campaign)
        campaign.name = row["name"]
        campaign.settings = {"domains": row.get("domain_id"), "groups": row.get("group_id"), "sources": row.get("traffic_source_id")}
        database.flush()
        update_snapshot(database, campaign, tracker.streams(remote_id))
        database.commit()
        return campaign

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/catalog")
    def get_catalog():
        return {**catalog(), "mode": "emulator" if tracker else "demo", "prefix": tracker.prefix if tracker else ""}

    @app.get("/api/campaigns")
    def get_campaigns(database: Session = Depends(session)):
        mode = Campaign.remote_id.is_not(None) if tracker else Campaign.remote_id.is_(None)
        rows = database.scalars(select(Campaign).where(mode).order_by(Campaign.id.desc()))
        return [campaign_view(row) for row in rows if not tracker or row.name.startswith(tracker.prefix)]

    @app.get("/api/remote-campaigns")
    def get_remote_campaigns():
        return tracker.campaigns() if tracker else []

    @app.post("/api/remote-campaigns/{remote_id}")
    def pull_campaign(remote_id: PositiveId, database: Session = Depends(session)):
        if not tracker:
            raise HTTPException(404, "Эмулятор не подключён.")
        with mutation_lock:
            return campaign_view(import_campaign(database, remote_id))

    @app.post("/api/campaigns", status_code=201)
    def add_campaign(data: NewCampaign, database: Session = Depends(session)):
        settings = data.model_dump(include={"domains", "groups", "sources"})
        choices = catalog()
        for key, value in {**settings, "offers": data.offer_id}.items():
            if value not in {item["id"] for item in choices[key]}:
                raise HTTPException(422, "Одна из выбранных настроек недоступна. Обновите страницу.")

        with mutation_lock:
            if tracker:
                remote_id = tracker.create(data.name, data.countries, data.offer_id, settings)
                return campaign_view(import_campaign(database, remote_id, data.countries))
            campaign = Campaign(name=data.name, countries=data.countries, settings=settings)
            database.add(campaign)
            database.flush()
            database.add_all([
                Stream(campaign_id=campaign.id, position=1, name="Гео → Google", editable=False, published=[]),
                Stream(campaign_id=campaign.id, position=2, name="Офферы", editable=True,
                       published=edit([], "add", data.offer_id)),
            ])
            database.commit()
            return campaign_view(campaign)

    @app.get("/api/campaigns/{campaign_id}/streams")
    def get_streams(campaign_id: PositiveId, database: Session = Depends(session)):
        campaign = allowed_campaign(database, campaign_id)
        return [stream_view(row) for row in list_streams(database, campaign)]

    @app.post("/api/campaigns/{campaign_id}/streams/{stream_id}/{operation}")
    def change_stream(campaign_id: PositiveId, stream_id: PositiveId,
                      operation: Literal["edit", "cancel", "publish"], data: OfferEdit | None = None,
                      database: Session = Depends(session)):
        with mutation_lock:
            campaign = allowed_campaign(database, campaign_id)
            stream = database.get(Stream, stream_id)
            if not stream or stream.campaign_id != campaign.id or not stream.editable:
                raise HTTPException(404, "Редактируемый поток не найден.")
            if operation == "edit":
                if data is None:
                    raise HTTPException(422, "Укажите операцию над оффером.")
                if data.action == "add" and data.offer_id not in {row["id"] for row in catalog()["offers"]}:
                    raise HTTPException(422, "Оффер отсутствует в каталоге.")
                current = stream.published if stream.draft is None else stream.draft
                updated = edit(current, data.action, data.offer_id, data.share)
                stream.draft = None if updated == stream.published else updated
            elif operation == "cancel":
                stream.draft = None
            elif stream.draft is not None:
                if tracker:
                    incoming = next((row for row in tracker.streams(campaign.remote_id) if row["id"] == stream.remote_id), None)
                    desired = remote_payload(stream.draft)
                    actual = active_weights(incoming.get("offers") or []) if incoming else None
                    if actual == active_weights(desired):
                        pass  # A previous request may have succeeded before the local commit.
                    elif actual != active_weights(remote_payload(stream.published)):
                        raise HTTPException(409, "Поток изменён в эмуляторе. Отмените черновик и повторите загрузку.")
                    else:
                        tracker.update_offers(stream.remote_id, desired)
                stream.published, stream.draft = stream.draft, None
            database.commit()
            return stream_view(stream)

    return app


app = create_app(use_environment=True)
