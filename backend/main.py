import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.configs.settings import get_settings, transcript_agent_runtime_summary
from backend.controllers.admin_controller import router as admin_router
from backend.controllers.auth_controller import router as auth_router
from backend.controllers.health_controller import router as health_router
from backend.controllers.meeting_controller import router as meeting_router
from backend.controllers.metrics_controller import router as metrics_router
from backend.dtos.error_dto import ErrorResponse
from backend.providers.app_metrics_provider import MetricsMiddleware
from backend.providers.circuit_breaker import CircuitBreakerOpenError
from backend.middlewares.concurrency_middleware import ConcurrencyMiddleware
from backend.middlewares.in_flight_limit_middleware import InFlightLimitMiddleware
from backend.middlewares.request_id_middleware import RequestIdMiddleware
from backend.middlewares.rate_limit_middleware import RateLimitMiddleware
from backend.utils.exceptions import ApplicationError


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Uvicorn configures logging before entering the application lifespan,
        # so this diagnostic is visible at runtime without exposing secrets.
        logging.getLogger("uvicorn.error").info(
            "transcript_agent.runtime_config effective=%s",
            transcript_agent_runtime_summary(settings),
        )
        yield

    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(ConcurrencyMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Added last so it wraps everything else, including middleware that waits on Redis.
    app.add_middleware(InFlightLimitMiddleware, limit=settings.max_in_flight_requests)

    @app.exception_handler(ApplicationError)
    async def application_error_handler(_, exc: ApplicationError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(code=exc.code, message=exc.message).model_dump(),
        )

    @app.exception_handler(CircuitBreakerOpenError)
    async def circuit_breaker_handler(_, exc: CircuitBreakerOpenError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"code": "service_unavailable", "message": str(exc)},
            headers={"Retry-After": str(int(exc.remaining_seconds) + 1)},
        )

    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(auth_router, prefix=settings.api_prefix)
    app.include_router(admin_router, prefix=settings.api_prefix)
    app.include_router(meeting_router, prefix=settings.api_prefix)
    app.include_router(metrics_router)
    return app


app = create_app()
