from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from cart.routes import router as cart_router
from audit.routes import router as admin_router
from common.cache import close_cache
from config import settings
from dbconfig.db import create_db_and_tables, engine
from discount.routes import router as discount_router
from inventory.routes import router as inventory_router
from newsletter.routes import router as newsletter_router
from notification.routes import router as notification_router
from payments.routes import (
    paystack_webhook_router,
    router as payments_router,
)
from sales.routes import router as sales_router
from services.routes import router as services_router
from tenancy.admin_routes import router as tenancy_admin_router
from tenancy.routes import router as tenancy_router
from users.routes import router as users_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await create_db_and_tables()
    yield
    await close_cache()
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
settings.MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(settings.MEDIA_ROOT)), name="media")
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(tenancy_admin_router)
app.include_router(tenancy_router)
app.include_router(inventory_router)
app.include_router(discount_router)
app.include_router(cart_router)
app.include_router(sales_router)
app.include_router(services_router)
app.include_router(payments_router)
app.include_router(paystack_webhook_router)
app.include_router(notification_router)
app.include_router(newsletter_router)


@app.get("/health", tags=["health"])
async def health_check() -> dict[str, str]:
    return {"status": "ok"}
