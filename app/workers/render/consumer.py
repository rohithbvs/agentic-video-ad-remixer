import logging
from app.config import settings
from app.kafka_client import run_consumer_loop
from app.workers.render.service import process_edl_generated

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

if __name__ == "__main__":
    # 5-minute poll interval prevents consumer eviction during CPU-bound FFmpeg renders
    run_consumer_loop(
        group_id="render-workers",
        topic=settings.topic_edl_generated,
        handler=process_edl_generated,
        max_poll_interval_ms=300000,
    )
