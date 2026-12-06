import logging
import subprocess
import tempfile
import uuid
from pathlib import Path

from app.config import settings
from app.db import Asset, Job, SessionLocal, Variant
from app.kafka_client import bus
from app.schemas.edl import EditDecisionList
from app.storage import storage
from app.workers.render.ffmpeg_builder import build_ffmpeg_command

logger = logging.getLogger(__name__)


def _extract_keyframe(video_path: Path, timestamp_sec: float, dest_jpg: Path) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{max(0.0, timestamp_sec):.2f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(dest_jpg),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=20)


def process_edl_generated(payload: dict) -> None:
    job_id = uuid.UUID(payload["job_id"])
    version = int(payload["version"])

    with SessionLocal() as db:
        variant = (
            db.query(Variant)
            .filter(Variant.job_id == job_id, Variant.version == version)
            .first()
        )
        if not variant:
            raise ValueError(f"Variant not found for job_id={job_id} version={version}")

        if variant.render_object_key is not None:
            logger.info("Skipping render for job=%s v=%d (already rendered)", job_id, version)
            return

        edl = EditDecisionList.model_validate(variant.edl_json)
        needed_ids = {s.asset_id for s in edl.segments}
        assets = db.query(Asset).filter(Asset.asset_id.in_(needed_ids)).all()
        asset_paths = {a.asset_id: storage.get_path(a.object_key) for a in assets}

        with tempfile.TemporaryDirectory(prefix=f"render_{job_id}_v{version}_") as tmp_dir:
            tmp = Path(tmp_dir)
            out_mp4 = tmp / f"v{version}.mp4"

            cmd = build_ffmpeg_command(edl=edl, asset_paths=asset_paths, output_path=out_mp4)
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if res.returncode != 0:
                job = db.query(Job).filter(Job.job_id == job_id).one()
                job.status = "FAILED"
                job.error_message = f"FFmpeg error: {res.stderr[-500:]}"
                db.commit()
                raise RuntimeError(job.error_message)

            # Calculate midpoint of Hook, Body, and CTA segments for keyframe inspection
            sample_points = {}
            elapsed = 0.0
            for seg in edl.segments:
                seg_len = seg.end_sec - seg.start_sec
                sample_points[seg.role.value] = elapsed + (seg_len * 0.5)
                elapsed += seg_len

            keyframe_keys = {}
            for role, ts in sample_points.items():
                jpg_local = tmp / f"{role}.jpg"
                _extract_keyframe(out_mp4, ts, jpg_local)
                obj_key = f"keyframes/{job_id}/v{version}/{role}.jpg"
                storage.save_file(jpg_local, obj_key)
                keyframe_keys[role] = obj_key

            render_key = f"renders/{job_id}/v{version}.mp4"
            storage.save_file(out_mp4, render_key)

        variant.render_object_key = render_key
        variant.keyframe_keys = keyframe_keys
        job = db.query(Job).filter(Job.job_id == job_id).one()
        job.status = "CRITIQUING"
        db.commit()

    bus.publish(
        topic=settings.topic_render_ready,
        key=str(job_id),
        payload={"job_id": str(job_id), "version": version},
    )
    logger.info("Rendered job_id=%s version=%d -> emitted ad.render.ready", job_id, version)
