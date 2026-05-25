import asyncio
import logging

from src.app.core.config import settings
from src.app.db.base import init_db
from src.app.services import db_ops
from src.app.services.analysis_processor import AnalysisProcessor
from src.app.services.seed import seed_everything

logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
logger = logging.getLogger(__name__)


async def main() -> None:
    await init_db()
    if settings.seed_data:
        await seed_everything()

    processor = AnalysisProcessor()
    logger.info("Worker started in DB polling mode")

    while True:
        try:
            req = await db_ops.claim_next_pending_request()
            if req is None:
                await asyncio.sleep(settings.worker_poll_interval_seconds)
                continue
            await processor.process_request(request_id=req.id)
        except Exception:
            logger.exception("Worker loop iteration failed")
            await asyncio.sleep(settings.worker_error_backoff_seconds)


if __name__ == "__main__":
    asyncio.run(main())
