from __future__ import annotations

import json
from typing import Any

from aiokafka import AIOKafkaProducer

from src.app.core.config import settings


class KafkaPublisher:
    def __init__(self) -> None:
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        if self._producer is not None:
            return
        self._producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            key_serializer=lambda v: v.encode("utf-8"),
            value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
        )
        await self._producer.start()

    async def stop(self) -> None:
        if self._producer is None:
            return
        await self._producer.stop()
        self._producer = None

    async def publish(self, topic: str, key: str, value: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        if self._producer is None:
            raise RuntimeError("KafkaPublisher has not been started")
        prepared_headers = [(k, str(v).encode("utf-8")) for k, v in (headers or {}).items()]
        await self._producer.send_and_wait(topic, key=key, value=value, headers=prepared_headers)
