from contextlib import asynccontextmanager
from functools import partial

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool

from clinical_organizer.credentials import CredentialVault, InvalidCertificate
from clinical_organizer.database import Conflict, Missing, Store, open_pool
from clinical_organizer.dps import load_schema
from clinical_organizer.gateway import Gateway, MockGateway, RestrictedGateway, UpstreamError
from clinical_organizer.nfse import AppService, catalog_router, router
from clinical_organizer.service import Service
from clinical_organizer.settings import Settings


def build_service(settings: Settings, store: Store, gateway: Gateway | None = None) -> Service:
    return Service(
        store,
        CredentialVault(settings.encryption_key, settings.mode),
        gateway or (MockGateway() if settings.mode == "mock" else RestrictedGateway()),
        load_schema(settings.dps_xsd),
    )


async def error_response(
    _request: Request, error: Exception, *, status: int, detail: str | None = None
) -> JSONResponse:
    return JSONResponse({"detail": detail or str(error)}, status_code=status)


def create_app(settings: Settings | None = None, gateway: Gateway | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings.from_env()
        pool = await run_in_threadpool(open_pool, config.database_url)
        try:
            app.state.api_token = config.api_token
            app.state.service = build_service(config, Store(pool, config.mode), gateway)
            yield
        finally:
            await run_in_threadpool(pool.close)

    app = FastAPI(title="Clinical Organizer NFS-e", lifespan=lifespan)
    errors = {
        RequestValidationError: (422, "Invalid request. Check the request schema."),
        InvalidCertificate: (422, None),
        Missing: (404, None),
        Conflict: (409, None),
        UpstreamError: (502, None),
        psycopg.Error: (503, "Database unavailable."),
        PoolTimeout: (503, "Database unavailable."),
    }
    for exception_type, (status, detail) in errors.items():
        app.add_exception_handler(
            exception_type, partial(error_response, status=status, detail=detail)
        )

    @app.middleware("http")
    async def prevent_fiscal_response_caching(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def ready(service: AppService) -> dict[str, str]:
        try:
            service.store.ready()
        except Missing:
            return JSONResponse({"detail": "Database migrations are pending."}, status_code=503)
        return {"status": "ready", "mode": service.store.mode}

    app.include_router(router, prefix="/api/v1")
    app.include_router(catalog_router, prefix="/api/v1")
    return app


app = create_app()
