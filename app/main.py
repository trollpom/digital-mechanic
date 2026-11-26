import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from app.config import Settings
from app.domain import (
    Catalog,
    ChatRequest,
    ConfirmRequest,
    ContextRequest,
    Diagnosis,
    Reference,
    TicketRequest,
    TicketResponse,
    ticket_priority,
)
from app.store import BrowserContext, Draft, Store, StoreConflict


logger = logging.getLogger(__name__)
COOKIE_NAME = "motormind_session"
ML_UNAVAILABLE = "Сервис диагностики недоступен. Проверьте соединение и повторите запрос."
TOIR_UNKNOWN = "ТОиР мог принять заявку. Номер не подтверждён, повторная отправка заблокирована."


def create_app(
    settings: Settings | None = None,
    *,
    mock_transport: httpx.AsyncBaseTransport | None = None,
    agent=None,
    knowledge=None,
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from app.agent import Agent
        from app.deepseek import DeepSeek
        from app.knowledge import KnowledgeBase

        data = app.state
        data.catalog = Catalog.load(settings.vehicles_path, settings.fault_types_path)
        data.knowledge = knowledge if knowledge is not None else KnowledgeBase(settings.index_path, settings.manuals_dir)
        data.store = Store(settings.database_path)
        async with (
            httpx.AsyncClient(timeout=settings.mock_timeout, transport=mock_transport) as mock_client,
            httpx.AsyncClient(timeout=settings.deepseek_timeout) as model_client,
        ):
            data.mock_client = mock_client
            if agent is not None:
                data.agent = agent
            else:
                provider = None
                if settings.deepseek_api_key:
                    provider = DeepSeek(
                        api_key=settings.deepseek_api_key,
                        base_url=settings.deepseek_base_url,
                        model=settings.deepseek_model,
                        timeout_seconds=settings.deepseek_timeout,
                        client=model_client,
                    )
                data.agent = Agent(data.knowledge, provider)
            yield

    app = FastAPI(title="MotorMind AI", lifespan=lifespan)

    @app.middleware("http")
    async def api_cache_control(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/manuals/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(StoreConflict)
    async def store_conflict(_request: Request, error: StoreConflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    def catalog() -> Catalog:
        if app.state.catalog is None:
            raise HTTPException(503, "Каталог заказчика не загружен.")
        return app.state.catalog

    def require_vehicle(vehicle_id: str) -> dict:
        vehicle = catalog().by_id.get(vehicle_id)
        if vehicle is None:
            raise HTTPException(404, "Машина отсутствует в каталоге.")
        return vehicle

    def require_pair(payload: ContextRequest) -> dict:
        vehicle = require_vehicle(payload.vehicle_id)
        if (payload.vehicle_id, payload.session_id) not in catalog().pairs:
            raise HTTPException(404, "Проверка не найдена у выбранной машины.")
        return vehicle

    def set_cookie(response: Response, context: BrowserContext):
        response.set_cookie(
            COOKIE_NAME, context.browser_id, httponly=True,
            secure=settings.secure_cookies, samesite="lax", max_age=60 * 60 * 24 * 7,
        )

    def active_context(
        request: Request, response: Response, payload: ContextRequest, *, allow_new: bool,
    ) -> BrowserContext:
        store: Store = app.state.store
        context = store.get_context(request.cookies.get(COOKIE_NAME))
        if context is None and allow_new:
            context = store.select_context(None, payload.vehicle_id, payload.session_id)
            set_cookie(response, context)
        if context is None or (context.vehicle_id, context.session_id) != (payload.vehicle_id, payload.session_id):
            raise StoreConflict("Выберите эту машину и проверку перед выполнением действия.")
        return context

    def same_origin(request: Request):
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise HTTPException(403, "Действие доступно внутри приложения.")

    async def mock_health(base_url: str) -> bool:
        try:
            async with asyncio.timeout(1.5):
                response = await app.state.mock_client.get(f"{base_url.rstrip('/')}/health")
                return response.status_code == 200 and response.json().get("status") == "ok"
        except (httpx.HTTPError, TimeoutError, ValueError, AttributeError):
            return False

    @app.get("/api/health")
    async def health():
        mock_ml, mock_toir = await asyncio.gather(mock_health(settings.mock_ml_url), mock_health(settings.mock_toir_url))
        checks = {
            "catalog": app.state.catalog is not None,
            "knowledge": app.state.knowledge.ready,
            "mock_ml": mock_ml,
            "mock_toir": mock_toir,
        }
        return {
            "status": "ok" if all(checks.values()) else "degraded",
            **checks,
            "model_configured": bool(settings.deepseek_api_key) or agent is not None,
        }

    @app.get("/api/vehicles")
    def vehicles():
        return {"vehicles": catalog().vehicles}

    @app.post("/api/context")
    def select_context(payload: ContextRequest, request: Request, response: Response):
        same_origin(request)
        require_pair(payload)
        context = app.state.store.select_context(request.cookies.get(COOKIE_NAME), payload.vehicle_id, payload.session_id)
        set_cookie(response, context)
        return {**payload.model_dump(), "revision": context.revision}

    async def fetch_diagnosis(context: BrowserContext) -> Diagnosis:
        payload = {"vehicle_id": context.vehicle_id, "session_id": context.session_id}
        try:
            async with asyncio.timeout(settings.mock_timeout):
                response = await app.state.mock_client.post(
                    f"{settings.mock_ml_url.rstrip('/')}/diagnose", json=payload,
                )
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise HTTPException(504, ML_UNAVAILABLE) from exc
        except httpx.TransportError as exc:
            raise HTTPException(503, ML_UNAVAILABLE) from exc
        if response.status_code == 404:
            raise HTTPException(404, "Сервис диагностики не нашёл эту машину или проверку.")
        if response.status_code != 200:
            logger.warning("ML вернул неожиданный статус %s", response.status_code)
            raise HTTPException(502, "Сервис диагностики не выдал результат. Повторите запрос позже.")
        try:
            result = Diagnosis.model_validate_json(response.content)
        except ValidationError as exc:
            raise HTTPException(502, "Ответ сервиса диагностики не соответствует контракту.") from exc
        if (result.vehicle_id, result.session_id) != (context.vehicle_id, context.session_id):
            raise HTTPException(502, "Сервис диагностики вернул результат для другой проверки.")
        if result.anomaly_type is not None and catalog().faults.get(result.anomaly_type) != result.anomaly_title:
            raise HTTPException(502, "Код и название отклонения не совпали со справочником диагностики.")
        app.state.store.set_diagnosis(context, result)
        return result

    def reference_url(reference: Reference) -> str:
        url = app.state.knowledge.reference_url(reference.manual, reference.pdf_page)
        if settings.public_pdf_origin and url.startswith("/"):
            return f"{settings.public_pdf_origin.rstrip('/')}{url}"
        return url

    def checked_reference(engine: str, citation) -> Reference:
        if not isinstance(citation, dict):
            citation = asdict(citation) if is_dataclass(citation) else citation.model_dump()
        reference = Reference(manual=citation["manual"], pdf_page=citation["pdf_page"])
        if not app.state.knowledge.validate_reference(engine, reference.manual, reference.pdf_page):
            raise ValueError("Страница не относится к руководствам выбранного двигателя")
        return reference

    def draft_json(draft: Draft) -> dict:
        return {
            "id": draft.id, "version": draft.version,
            **draft.payload.model_dump(),
            "references": [
                {**reference.model_dump(), "url": reference_url(reference)}
                for reference in draft.payload.references
            ],
            "priority_reason": draft.priority_reason,
        }

    async def run_turn(
        request: Request, response: Response, payload: ContextRequest,
        message: str, intent: Literal["diagnose", "chat", "draft"],
    ):
        same_origin(request)
        vehicle = require_pair(payload)
        context = active_context(request, response, payload, allow_new=True)
        diagnosis = context.diagnosis
        fetched = False

        async def diagnose() -> dict:
            nonlocal diagnosis, fetched
            if not fetched:
                diagnosis = await fetch_diagnosis(context)
                fetched = True
            assert diagnosis is not None
            return diagnosis.model_dump()

        if intent == "diagnose":
            await diagnose()
        can_draft = intent != "diagnose" and diagnosis is not None and diagnosis.ticket_eligible
        result = await app.state.agent.respond(
            vehicle=vehicle, session_id=context.session_id, message=message,
            diagnosis=diagnosis.model_dump() if diagnosis is not None else None,
            intent=intent, diagnose=diagnose, can_draft=can_draft, history=context.history,
        )

        sources = []
        invalid_source = False
        engine = vehicle["engine_model"]
        for citation in result.sources:
            try:
                reference = checked_reference(engine, citation)
            except (ValueError, KeyError, TypeError, AttributeError):
                invalid_source = True
                break
            item = asdict(citation) if is_dataclass(citation) else dict(citation)
            sources.append({**item, **reference.model_dump(), "url": reference_url(reference)})
        text = result.text
        if invalid_source:
            logger.warning("Отброшен неподтверждённый ответ документации для %s", engine)
            text = "Не удалось подтвердить ответ страницами руководства для выбранного двигателя."
            sources = []

        draft = None
        if result.draft is not None and not invalid_source and can_draft and diagnosis is not None and diagnosis.ticket_eligible:
            proposal = result.draft
            try:
                references = [checked_reference(engine, citation) for citation in proposal.references]
                urgency, reason = ticket_priority(diagnosis)
                ticket = TicketRequest(
                    **payload.model_dump(include={"vehicle_id", "session_id"}), anomaly_type=diagnosis.anomaly_type,
                    conclusion=proposal.conclusion, urgency=urgency,
                    operations=proposal.operations, spare_parts=proposal.spare_parts, references=references,
                )
            except (ValueError, KeyError, TypeError, AttributeError):
                text += "\n\nЧерновик не сформирован. Для работ нет подтверждённого основания в руководстве."
            else:
                record = app.state.store.save_draft(context, ticket, reason)
                if record.state == "ready":
                    draft = draft_json(record)
                elif record.state == "created":
                    text = f"Заявка {record.ticket_id} для этой проверки уже создана."
                else:
                    text = "Для этой проверки уже начата отправка. Её повтор не создаст новую заявку."

        app.state.store.append_turn(context, message, text)
        return {
            "diagnosis": diagnosis.model_dump() if diagnosis is not None else None,
            "text": text, "sources": sources, "draft": draft,
            "trace": result.trace, "mode": result.mode,
            "usage": getattr(result, "usage", []),
        }

    @app.post("/api/diagnose")
    async def diagnose_route(payload: ContextRequest, request: Request, response: Response):
        return await run_turn(request, response, payload, "Получить результат диагностики", "diagnose")

    @app.post("/api/chat")
    async def chat_route(payload: ChatRequest, request: Request, response: Response):
        return await run_turn(request, response, payload, payload.message, "chat")

    @app.post("/api/tickets/draft")
    async def prepare_route(payload: ContextRequest, request: Request, response: Response):
        return await run_turn(request, response, payload, "Создать заявку на дефектовку", "draft")

    @app.post("/api/tickets/confirm", response_model=TicketResponse)
    async def confirm_ticket(payload: ConfirmRequest, request: Request, response: Response):
        same_origin(request)
        vehicle = require_pair(payload)
        context = active_context(request, response, payload, allow_new=False)
        store: Store = app.state.store
        record = store.get_draft(context, payload.draft_id, payload.version)
        if record.state == "ready" and not all(
            app.state.knowledge.validate_reference(vehicle["engine_model"], ref.manual, ref.pdf_page)
            for ref in record.payload.references
        ):
            raise StoreConflict("Ссылки больше не подтверждаются для этого двигателя. Подготовьте заявку снова.")

        record = store.claim_send(context, payload.draft_id, payload.version, settings.mock_timeout)
        if record.state == "created":
            return {"ticket_id": record.ticket_id, "status": "created"}
        try:
            async with asyncio.timeout(settings.mock_timeout):
                upstream = await app.state.mock_client.post(
                    f"{settings.mock_toir_url.rstrip('/')}/tickets", json=record.payload.model_dump(),
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            store.finish_send(record, "ready")
            raise HTTPException(503, "Не удалось подключиться к ТОиР. Подтвердите черновик после восстановления связи.") from exc
        except (httpx.TimeoutException, TimeoutError) as exc:
            store.finish_send(record, "unknown")
            raise HTTPException(504, TOIR_UNKNOWN) from exc
        except httpx.TransportError as exc:
            store.finish_send(record, "unknown")
            raise HTTPException(502, TOIR_UNKNOWN) from exc
        except asyncio.CancelledError:
            store.finish_send(record, "unknown")
            raise

        if upstream.status_code in (400, 404, 418, 422):
            store.finish_send(record, "ready")
            logger.warning("ТОиР отклонил черновик %s со статусом %s", record.id, upstream.status_code)
            raise HTTPException(502, f"ТОиР отклонил заявку (HTTP {upstream.status_code}). Номер не присвоен.")
        try:
            if upstream.status_code != 201:
                raise ValueError(f"Неожиданный ответ ТОиР: {upstream.status_code}")
            ticket = TicketResponse.model_validate_json(upstream.content)
        except ValueError as exc:
            store.finish_send(record, "unknown")
            raise HTTPException(502, TOIR_UNKNOWN) from exc
        store.finish_send(record, "created", ticket.ticket_id)
        return ticket

    @app.get("/api/vehicles/{vehicle_id}/tickets")
    def vehicle_tickets(vehicle_id: str, request: Request):
        require_vehicle(vehicle_id)
        return {"tickets": app.state.store.tickets(request.cookies.get(COOKIE_NAME), vehicle_id)}

    @app.api_route("/api/manuals/{manual}", methods=["GET", "HEAD"], include_in_schema=False)
    def manual_pdf(manual: str):
        path = app.state.knowledge.resolve_manual(manual)
        if path is None or not path.is_file():
            raise HTTPException(404, "Руководство не найдено.")
        return FileResponse(path, media_type="application/pdf", headers={
            "Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff",
        })

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Маршрут API не найден.")
        base = settings.web_dist_dir.resolve()
        file = (base / path).resolve()
        if not file.is_relative_to(base):
            raise HTTPException(404, "Файл не найден.")
        if file.is_file():
            return FileResponse(file)
        if path.startswith("assets/"):
            raise HTTPException(404, "Файл не найден.")
        index = base / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        raise HTTPException(503, "Веб-интерфейс ещё не собран. API доступен по /docs.")

    return app


app = create_app()
