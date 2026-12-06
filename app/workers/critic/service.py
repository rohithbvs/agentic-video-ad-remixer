import logging
import uuid
from app.config import settings
from app.db import Job, SessionLocal, Variant
from app.kafka_client import bus
from app.schemas.edl import EditDecisionList
from app.storage import storage
from app.workers.critic.vlm_client import evaluate_keyframes_with_vlm
from sqlalchemy.orm.attributes import flag_modified

logger = logging.getLogger(__name__)


def _effective_max_versions(job: Job) -> int:
    payload = job.request_payload or {}
    override = payload.get("max_versions_override")
    try:
        override_n = int(override) if override is not None else 0
    except (TypeError, ValueError):
        override_n = 0
    return max(settings.max_versions, override_n)


def process_render_ready(payload: dict) -> None:
    job_id = uuid.UUID(payload["job_id"])
    version = int(payload["version"])

    trigger_retry = False

    with SessionLocal() as db:
        variant = (
            db.query(Variant)
            .filter(Variant.job_id == job_id, Variant.version == version)
            .first()
        )
        if not variant:
            raise ValueError(f"Variant missing for job_id={job_id} version={version}")

        if variant.critic_score is not None:
            logger.info("Skipping critique for job=%s v=%d (already scored)", job_id, version)
            return

        job = db.query(Job).filter(Job.job_id == job_id).one()
        edl = EditDecisionList.model_validate(variant.edl_json)
        keyframe_paths = {
            role: storage.get_path(obj_key)
            for role, obj_key in (variant.keyframe_keys or {}).items()
        }

        critique = evaluate_keyframes_with_vlm(
            edl=edl,
            keyframe_paths=keyframe_paths,
            product_brief=job.request_payload.get("product_brief", {}),
        )

        passed = critique.passed and (critique.overall_score >= settings.critic_pass_threshold)
        variant.critic_score = critique.overall_score
        variant.critic_passed = passed
        # Preserve leading USER FEEDBACK if present (from a prior user retry that wrote onto a
        # previous variant — this variant is new, so use VLM note only unless payload still has it).
        user_fb = (job.request_payload or {}).get("user_feedback")
        vlm_note = critique.actionable_fix or "Passed legibility & safe-zone checks"
        if user_fb and not passed:
            variant.critic_feedback = f"USER FEEDBACK: {user_fb}\nVLM: {vlm_note}"
        else:
            variant.critic_feedback = vlm_note

        max_versions = _effective_max_versions(job)

        if passed:
            job.status = "COMPLETED"
            job.selected_version = version
            job.quality_warning = False
            # Clear one-shot user feedback after a successful pass.
            payload_data = dict(job.request_payload or {})
            payload_data.pop("user_feedback", None)
            job.request_payload = payload_data
            flag_modified(job, "request_payload")
            logger.info("Job %s v=%d PASSED critique (score=%.2f)", job_id, version, critique.overall_score)
        elif version < max_versions:
            job.status = "CRITIQUE_RETRY"
            trigger_retry = True
            logger.info(
                "Job %s v=%d FAILED critique (score=%.2f) -> triggering self-healing retry (limit=%d)",
                job_id,
                version,
                critique.overall_score,
                max_versions,
            )
        else:
            # Hard circuit breaker: pick highest-scoring variant across all versions
            all_variants = db.query(Variant).filter(Variant.job_id == job_id).all()
            best = max(all_variants, key=lambda v: v.critic_score or 0.0)
            job.status = "COMPLETED"
            job.selected_version = best.version
            job.quality_warning = True
            payload_data = dict(job.request_payload or {})
            payload_data.pop("user_feedback", None)
            job.request_payload = payload_data
            flag_modified(job, "request_payload")
            logger.warning(
                "Job %s hit MAX_VERSIONS=%d; selected best v=%d (score=%.2f) with quality_warning",
                job_id,
                max_versions,
                best.version,
                best.critic_score or 0.0,
            )

        db.commit()

    if trigger_retry:
        bus.publish(
            topic=settings.topic_job_requested,
            key=str(job_id),
            payload={"job_id": str(job_id), "retry_from_version": version},
        )
