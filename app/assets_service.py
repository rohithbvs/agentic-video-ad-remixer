"""Shared asset catalog helpers: probe duration, ingest uploads, register in Postgres."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Asset
from app.storage import storage

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
DEFAULT_IMAGE_DURATION_SEC = 5.0


def _slugify(name: str) -> str:
    base = Path(name).stem.lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    return (base or "asset")[:48]


def probe_duration_sec(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
        data = json.loads(proc.stdout or "{}")
        dur = float(data.get("format", {}).get("duration") or 0.0)
    except (subprocess.CalledProcessError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=f"Could not probe media duration: {exc}") from exc
    if dur <= 0:
        raise HTTPException(status_code=400, detail="Media duration must be > 0")
    return round(dur, 3)


def _probe_has_audio(path: Path) -> bool:
    """True if the media file has at least one audio stream."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_type",
        "-of",
        "csv=p=0",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, check=True, capture_output=True, text=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
    return "audio" in (res.stdout or "").lower()


def _normalize_to_vertical_mp4(src: Path, dst: Path, duration_sec: float | None = None) -> None:
    """Force 1080x1920 30fps H.264/AAC so the render worker can concatenate safely.

    Always emits an AAC audio track. Image uploads and video-without-audio get silence
    via anullsrc so FFmpeg concat in the render worker never hits 'matches no streams'.
    """
    vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30"
    cmd = ["ffmpeg", "-y"]
    suffix = src.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        dur = duration_sec or DEFAULT_IMAGE_DURATION_SEC
        cmd += ["-loop", "1", "-t", str(dur), "-i", str(src)]
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        cmd += ["-t", str(dur), "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(dst)]
    elif _probe_has_audio(src):
        cmd += ["-i", str(src), "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", str(dst)]
    else:
        # Video with no audio track — add stereo silence so render concat is safe.
        cmd += [
            "-i",
            str(src),
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-vf",
            vf,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ac",
            "2",
            "-shortest",
            str(dst),
        ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or str(exc))[-500:]
        raise HTTPException(status_code=400, detail=f"FFmpeg failed to normalize upload: {err}") from exc


def allocate_asset_id(db: Session, preferred: str | None, filename: str) -> str:
    base = _slugify(preferred or filename)
    candidate = base
    n = 1
    while db.query(Asset).filter(Asset.asset_id == candidate).first() is not None:
        n += 1
        candidate = f"{base}_{n}"
    return candidate


def asset_to_dict(asset: Asset) -> dict:
    return {
        "asset_id": asset.asset_id,
        "duration_sec": asset.duration_sec,
        "visual_tags": asset.visual_tags,
        "dominant_tone": asset.dominant_tone,
        "description": asset.description,
        "video_url": storage.public_url(asset.object_key),
        "object_key": asset.object_key,
    }


def extract_preview_jpeg(video_path: Path, out_jpg: Path, at_sec: float | None = None) -> Path:
    """Grab a single JPEG frame from a catalog MP4 for multimodal planner prompts."""
    if at_sec is None:
        # Slightly into the clip avoids black first frames on some encodes.
        at_sec = 0.4
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(max(0.0, at_sec)),
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(out_jpg),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or str(exc))[-400:]
        raise RuntimeError(f"Failed to extract preview frame from {video_path.name}: {err}") from exc
    if not out_jpg.exists() or out_jpg.stat().st_size == 0:
        raise RuntimeError(f"Empty preview frame for {video_path.name}")
    return out_jpg


async def ingest_upload(
    db: Session,
    upload: UploadFile,
    *,
    asset_id: str | None = None,
    visual_tags: list[str] | None = None,
    dominant_tone: str | None = None,
    description: str | None = None,
) -> Asset:
    filename = upload.filename or f"upload_{uuid.uuid4().hex[:8]}"
    suffix = Path(filename).suffix.lower()
    if suffix not in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Upload an image or video.",
        )

    tone = (dominant_tone or "dark").lower()
    if tone not in {"bright", "dark"}:
        raise HTTPException(status_code=400, detail="dominant_tone must be 'bright' or 'dark'")

    tags = visual_tags or ["user-upload"]
    desc = (description or "").strip() or None
    new_id = allocate_asset_id(db, asset_id, filename)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        raw_path = tmp_dir / f"raw{suffix}"
        data = await upload.read()
        if not data:
            raise HTTPException(status_code=400, detail="Empty upload")
        raw_path.write_bytes(data)

        normalized = tmp_dir / f"{new_id}.mp4"
        _normalize_to_vertical_mp4(raw_path, normalized)
        duration = probe_duration_sec(normalized)
        if duration < 1.5:
            raise HTTPException(status_code=400, detail="Asset must be at least 1.5 seconds after normalization")

        object_key = f"user_assets/{new_id}.mp4"
        storage.save_file(normalized, object_key)

    asset = Asset(
        asset_id=new_id,
        object_key=object_key,
        duration_sec=duration,
        visual_tags=tags,
        dominant_tone=tone,
        description=desc,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset


def resolve_job_assets(db: Session, asset_ids: list[str] | None) -> list[Asset]:
    """
    None/empty asset_ids -> full shared catalog (seeds + uploads).
    Non-empty -> exactly those IDs (no merge).
    Raises ValueError when the requested set cannot be resolved.
    """
    if asset_ids:
        assets = (
            db.query(Asset)
            .filter(Asset.asset_id.in_(asset_ids))
            .order_by(Asset.asset_id)
            .all()
        )
        found = {a.asset_id for a in assets}
        missing = [aid for aid in asset_ids if aid not in found]
        if missing:
            raise ValueError(f"Unknown asset_ids: {missing}")
        # Preserve caller order
        by_id = {a.asset_id: a for a in assets}
        return [by_id[aid] for aid in asset_ids]

    assets = db.query(Asset).order_by(Asset.asset_id).all()
    if not assets:
        raise ValueError(
            "No assets found. Upload clips or run `python scripts/init_seed_assets.py`."
        )
    return assets
