import logging
from app.config import settings
from app.kafka_client import run_consumer_loop
from app.workers.planner.service import process_job_requested

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

if __name__ == "__main__":
    run_consumer_loop(
        group_id="planner-workers",
        topic=settings.topic_job_requested,
        handler=process_job_requested,
        max_poll_interval_ms=120000,
    )
