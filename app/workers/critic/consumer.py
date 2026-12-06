import logging
from app.config import settings
from app.kafka_client import run_consumer_loop
from app.workers.critic.service import process_render_ready

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

if __name__ == "__main__":
    run_consumer_loop(
        group_id="critic-workers",
        topic=settings.topic_render_ready,
        handler=process_render_ready,
        max_poll_interval_ms=120000,
    )
