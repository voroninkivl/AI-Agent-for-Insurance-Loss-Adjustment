from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.app.api.routes import router
from src.app.core.config import settings
from src.app.db.base import init_db
from src.app.services.seed import seed_everything


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    if settings.seed_data and settings.app_role == "api":
        await seed_everything()
    yield


app = FastAPI(title="Insurance AI MVP", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
