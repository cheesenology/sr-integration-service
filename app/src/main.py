from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from scalar_fastapi import get_scalar_api_reference

from src.config import app_config, cors_config
from src.database import close_db_pool, get_db_pool, init_db_pool
from src.exceptions import register_infrastructure_handlers
from src.features.albato_meta.errors import register_albato_meta_handlers
from src.features.big_integration.php_contract import register_big_integration_handlers
from src.features.buh_1c.errors import register_buh_1c_handlers
from src.features.kaspi.errors import register_kaspi_handlers
from src.features.mcp_gateway.deps import mcp_gateway
from src.features.mcp_gateway.gateway import MCP_PATH
from src.log_setup import configure_logging
from src.openapi import DESCRIPTION, TAGS
from src.partner_auth import PartnerCallLogMiddleware, register_partner_auth_handlers
from src.partner_auth.router import router as partner_token_router
from src.routers import main_router
from src.shared.cron_run import install_run_stop_signal

configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    await init_db_pool()
    install_run_stop_signal()
    async with mcp_gateway.running():
        yield
    await close_db_pool()


app = FastAPI(
    title="Smart Remont — Integrations",
    description=DESCRIPTION,
    version=app_config.version,
    lifespan=lifespan,
    redirect_slashes=False,
    openapi_tags=TAGS,
    openapi_url="/openapi.json" if app_config.api_docs_enabled else None,
    docs_url=None,
    redoc_url=None,
)
register_infrastructure_handlers(app)
register_big_integration_handlers(app)
register_kaspi_handlers(app)
register_albato_meta_handlers(app)
register_buh_1c_handlers(app)
register_partner_auth_handlers(app)
app.add_middleware(PartnerCallLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_config.allow_origins,
    allow_credentials=cors_config.allow_credentials,
    allow_methods=cors_config.allow_methods,
    allow_headers=cors_config.allow_headers,
)


app.include_router(partner_token_router)


@app.get("/health", tags=["Health"], summary="Liveness: процесс отвечает")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["Health"], summary="Readiness: есть связь с PostgreSQL")
async def health_ready() -> JSONResponse:
    try:
        pool = await get_db_pool()
        async with pool.acquire() as connection:
            await connection.fetchval("select 1")
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unavailable"},
        )
    return JSONResponse({"status": "ok"})


if app_config.api_docs_enabled:

    @app.get("/scalar", include_in_schema=False)
    async def scalar_docs() -> HTMLResponse:
        return get_scalar_api_reference(
            openapi_url=app.openapi_url,
            title=app.title,
            telemetry=False,
        )


app.include_router(main_router)
# The MCP server of the gateway (features/mcp_gateway): an ASGI app, not FastAPI routes.
app.add_route(MCP_PATH, mcp_gateway, include_in_schema=False)
