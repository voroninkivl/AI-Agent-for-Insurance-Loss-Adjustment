import asyncio
import logging

from src.app.core.config import settings
from src.app.db.base import init_db
from src.app.services import db_ops
from src.app.services.kafka_service import KafkaPublisher

logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
logger = logging.getLogger(__name__)


async def main() -> None:
    await init_db()
    publisher = KafkaPublisher()
    await publisher.start()
    logger.info("Outbox publisher started")
    try:
        while True:
            events = await db_ops.claim_pending_outbox_events(limit=100)
            if not events:
                await asyncio.sleep(1.0)
                continue
            for event in events:
                try:
                    await publisher.publish(
                        topic=event.topic_name,
                        key=event.event_key,
                        value=event.payload_json,
                        headers={k: str(v) for k, v in (event.headers_json or {}).items()},
                    )
                    await db_ops.mark_outbox_published(event.id)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Failed to publish outbox event %s", event.id)
                    await db_ops.mark_outbox_failed(event.id, str(exc))
            await asyncio.sleep(0.1)
    finally:
        await publisher.stop()


if __name__ == "__main__":
    asyncio.run(main())
