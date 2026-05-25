from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text

from src.app.core.config import settings


class Base(DeclarativeBase):
    pass


engine = create_async_engine(settings.database_url, future=True, echo=False)
SessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    from src.app.models import models  # noqa: F401
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("postgresql"):
            await _ensure_postgres_schema(conn)


async def get_session():
    async with SessionLocal() as session:
        yield session


async def _ensure_postgres_schema(conn) -> None:
    statements = [
        "ALTER TABLE IF EXISTS system_users ADD COLUMN IF NOT EXISTS department_code TEXT NOT NULL DEFAULT 'auto_claims'",
        "ALTER TABLE IF EXISTS system_users ADD COLUMN IF NOT EXISTS default_assistant_code TEXT NOT NULL DEFAULT 'AUTO_INSURANCE_AGENT'",
        "ALTER TABLE IF EXISTS system_users ADD COLUMN IF NOT EXISTS accessible_assistant_codes JSON NOT NULL DEFAULT '[]'::json",
        "ALTER TABLE IF EXISTS system_users ADD COLUMN IF NOT EXISTS profile_photo_url TEXT",
        "ALTER TABLE IF EXISTS system_users ADD COLUMN IF NOT EXISTS profile_photo_object_key TEXT",
        "ALTER TABLE IF EXISTS assistants ADD COLUMN IF NOT EXISTS department_code TEXT NOT NULL DEFAULT 'auto_claims'",
        "ALTER TABLE IF EXISTS assistants ADD COLUMN IF NOT EXISTS product_line TEXT",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS assistant_code TEXT NOT NULL DEFAULT 'AUTO_INSURANCE_AGENT'",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS department_code TEXT NOT NULL DEFAULT 'auto_claims'",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS insurance_type TEXT NOT NULL DEFAULT 'auto'",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS raw_description TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS incident_date TEXT",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS incident_description TEXT",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS participants_json JSON NOT NULL DEFAULT '[]'::json",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS client_data_json JSON NOT NULL DEFAULT '{}'::json",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS last_accepted_case_hash TEXT",
        "ALTER TABLE IF EXISTS insurance_case_records ADD COLUMN IF NOT EXISTS accepted_case_fingerprints_json JSON NOT NULL DEFAULT '[]'::json",
        "ALTER TABLE IF EXISTS chat_sessions ADD COLUMN IF NOT EXISTS case_record_id TEXT",
        "ALTER TABLE IF EXISTS chat_sessions ADD COLUMN IF NOT EXISTS assistant_code TEXT",
        "ALTER TABLE IF EXISTS analysis_requests ADD COLUMN IF NOT EXISTS user_id TEXT",
        "ALTER TABLE IF EXISTS knowledge_document_chunks ADD COLUMN IF NOT EXISTS storage_bucket TEXT",
        "ALTER TABLE IF EXISTS knowledge_document_chunks ADD COLUMN IF NOT EXISTS storage_key TEXT",
        "ALTER TABLE IF EXISTS knowledge_document_chunks ADD COLUMN IF NOT EXISTS storage_url TEXT",
        "ALTER TABLE IF EXISTS knowledge_document_chunks ADD COLUMN IF NOT EXISTS checksum TEXT",
    ]
    for statement in statements:
        await conn.execute(text(statement))
