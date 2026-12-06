import logging
import uuid
from app.assets_service import resolve_job_assets
from app.config import settings
from app.db import Job, SessionLocal, Variant, claim_job_transition
from app.kafka_client import bus
from app.workers.planner.llm_client import generate_edl_with_llm
from app.workers.planner.validator import validate_edl_against_catalog

logger = logging.getLogger(__name__)


def process_job_requested(payload: dict) -> None:
    job_id = uuid.UUID(payload["job_id"])

    with SessionLocal() as db:
        claimed = claim_job_transition(
            db, job_id=job_id, allowed_from=["PENDING", "CRITIQUE_RETRY"], target_status="PLANNING"
        )
        if not claimed:
            logger.info("Skipping job_id=%s (already claimed or not in PENDING/CRITIQUE_RETRY)", job_id)
            return

        job = db.query(Job).filter(Job.job_id == job_id).one()
        requested_ids = job.request_payload.get("asset_ids") or None
        if isinstance(requested_ids, list) and len(requested_ids) == 0:
            requested_ids = None
        try:
            assets = resolve_job_assets(db, requested_ids)
        except ValueError as exc:
            job.status = "FAILED"
            job.error_message = str(exc)
            db.commit()
            raise RuntimeError(job.error_message) from exc
        assets_catalog = [
            {
                "asset_id": a.asset_id,
                "duration_sec": a.duration_sec,
                "visual_tags": a.visual_tags,
                "dominant_tone": a.dominant_tone,
                "description": a.description,
                "object_key": a.object_key,
            }
            for a in assets
        ]
        asset_durations = {a.asset_id: a.duration_sec for a in assets}
        logger.info(
            "Planning job_id=%s with %d assets (%s)",
            job_id,
            len(assets),
            "explicit subset" if requested_ids else "full catalog",
        )

        prev_variant = (
            db.query(Variant)
            .filter(Variant.job_id == job_id)
            .order_by(Variant.version.desc())
            .first()
        )
        next_version = (prev_variant.version + 1) if prev_variant else 1
        prev_edl = prev_variant.edl_json if prev_variant else None
        # Prefer explicit user feedback from request_payload (UI retry), else latest critic note.
        user_feedback = (job.request_payload or {}).get("user_feedback")
        critic_feedback = None
        if user_feedback:
            critic_feedback = f"USER FEEDBACK: {user_feedback}"
            if prev_variant and prev_variant.critic_feedback:
                critic_feedback = f"{critic_feedback}\nPrior note: {prev_variant.critic_feedback}"
        elif prev_variant:
            critic_feedback = prev_variant.critic_feedback

        last_val_err = None
        edl = None
        model_used = ""

        for attempt in range(3):
            try:
                edl, model_used = generate_edl_with_llm(
                    request_payload=job.request_payload,
                    assets_catalog=assets_catalog,
                    version=next_version,
                    previous_edl=prev_edl,
                    critic_feedback=critic_feedback,
                    validation_error=last_val_err,
                )
                validate_edl_against_catalog(edl, asset_durations)
                break
            except Exception as exc:
                last_val_err = str(exc)
                edl = None
                logger.warning("Planner validation retry %d/3 for job=%s: %s", attempt + 1, job_id, exc)

        if edl is None:
            job.status = "FAILED"
            job.error_message = f"Planner failed validation: {last_val_err}"
            db.commit()
            raise RuntimeError(job.error_message)

        variant = Variant(
            job_id=job_id,
            version=next_version,
            edl_json=edl.model_dump(mode="json"),
            llm_model=model_used,
        )
        db.add(variant)
        job.status = "RENDERING"
        db.commit()

    bus.publish(
        topic=settings.topic_edl_generated,
        key=str(job_id),
        payload={"job_id": str(job_id), "version": next_version},
    )
    logger.info("Planned job_id=%s version=%d -> emitted ad.edl.generated", job_id, next_version)
