import json
import logging
import time
from typing import Callable
from confluent_kafka import Consumer, KafkaError, Producer
from app.config import settings

logger = logging.getLogger(__name__)


class KafkaEventBus:
    def __init__(self, bootstrap_servers: str = settings.kafka_bootstrap_servers):
        self.bootstrap_servers = bootstrap_servers
        self._producer: Producer | None = None

    @property
    def producer(self) -> Producer:
        if self._producer is None:
            self._producer = Producer({"bootstrap.servers": self.bootstrap_servers})
        return self._producer

    def publish(self, topic: str, key: str, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.producer.produce(topic=topic, key=key.encode("utf-8"), value=data)
        self.producer.flush(timeout=10.0)


bus = KafkaEventBus()


def run_consumer_loop(
    group_id: str,
    topic: str,
    handler: Callable[[dict], None],
    max_poll_interval_ms: int = 120000,
) -> None:
    """
    At-least-once Kafka consumer loop with manual offset commit and DLQ fallback.
    """
    conf = {
        "bootstrap.servers": settings.kafka_bootstrap_servers,
        "group.id": group_id,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        "max.poll.interval.ms": max_poll_interval_ms,
        "partition.assignment.strategy": "cooperative-sticky",
    }
    consumer = Consumer(conf)
    consumer.subscribe([topic])
    logger.info("Started consumer group=%s on topic=%s", group_id, topic)

    try:
        while True:
            msg = consumer.poll(timeout=1.0)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() != KafkaError._PARTITION_EOF:
                    logger.error("Kafka error: %s", msg.error())
                continue

            raw_val = msg.value().decode("utf-8")
            key = msg.key().decode("utf-8") if msg.key() else "unknown"
            payload = json.loads(raw_val)

            succeeded = False
            last_err = ""
            for attempt in range(1, 4):
                try:
                    handler(payload)
                    succeeded = True
                    break
                except Exception as exc:
                    last_err = str(exc)
                    logger.warning(
                        "Handler error on topic=%s key=%s attempt=%d/3: %s",
                        topic,
                        key,
                        attempt,
                        exc,
                    )
                    time.sleep(min(2**attempt, 6))

            if not succeeded:
                logger.error("Routing key=%s from %s to DLQ: %s", key, topic, last_err)
                bus.publish(
                    settings.topic_dlq,
                    key=key,
                    payload={"source_topic": topic, "error": last_err, "original": payload},
                )

            consumer.commit(message=msg, asynchronous=False)
    finally:
        consumer.close()
