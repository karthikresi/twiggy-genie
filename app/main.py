from contextlib import asynccontextmanager
import asyncio
import os

from fastapi import FastAPI

from app.api import agent, auth, commerce, profile
from app.db.database import SessionLocal, engine
from app.db.database import Base
from app.models import auth as auth_models
from app.models import commerce as commerce_models
from app.services.dataset_importer import import_dataset
from app.core.config import settings
from app.services.order_simulator import advance_order_statuses
from app.mcp.server import mcp


async def _run_order_simulator():
    while True:
        db = SessionLocal()
        try:
            advance_order_statuses(db)
        finally:
            db.close()
        await asyncio.sleep(settings.order_status_interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            import_dataset(db)
        finally:
            db.close()
        simulator = None
        if settings.order_simulator_enabled and not os.getenv("VERCEL"):
            simulator = asyncio.create_task(_run_order_simulator())
        try:
            yield
        finally:
            if simulator:
                simulator.cancel()
                try:
                    await simulator
                except asyncio.CancelledError:
                    pass


app = FastAPI(
    title="Twiggy Genie Commerce API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(commerce.router)
app.include_router(agent.router)

# Keep initialization deterministic for test clients that do not enter the
# lifespan context. The lifespan repeats it safely through idempotent merges.
Base.metadata.create_all(bind=engine)
_startup_db = SessionLocal()
try:
    import_dataset(_startup_db)
finally:
    _startup_db.close()


@app.get("/health")
def health():
    return {"status": "ok"}


app.mount("/", mcp.streamable_http_app())
