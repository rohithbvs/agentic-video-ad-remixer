import json
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote
from uuid import UUID

logger = logging.getLogger("remixer.google_ads")

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.assets_service import asset_to_dict, ingest_upload, resolve_job_assets
from app.config import settings
from app.db import Asset, Job, SessionLocal, Variant, init_db
from app import google_ads_publish as gads
from app.kafka_client import bus
from app.schemas.api import (
    AdBenchmark,
    AssetOut,
    AuditEntry,
    CreateJobRequest,
    GoogleAdsPublishOut,
    JobStatusResponse,
    ProductBrief,
    SelectedVariantOut,
)
from app.schemas.edl import EditDecisionList
from app.storage import storage

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    Path(settings.media_root).mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="Agentic Video Ad Remixer",
    description="Event-driven LLM Creative Planner + FFmpeg Renderer + Multimodal VLM Critic",
    version="0.1.0",
    lifespan=lifespan,
)

Path(settings.media_root).mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=settings.media_root), name="media")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="ui-static")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _normalize_asset_ids(asset_ids: Optional[List[str]]) -> Optional[List[str]]:
    if not asset_ids:
        return None
    cleaned = [a.strip() for a in asset_ids if a and a.strip()]
    return cleaned or None


def _create_job_record(db: Session, req: CreateJobRequest) -> tuple[Job, bool]:
    existing = db.query(Job).filter(Job.idempotency_key == req.idempotency_key).first()
    if existing:
        return existing, True

    asset_ids = _normalize_asset_ids(req.asset_ids)
    # Validate availability up front (full catalog or explicit subset).
    try:
        resolve_job_assets(db, asset_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    payload = req.model_dump(mode="json")
    payload["asset_ids"] = asset_ids

    job = Job(
        idempotency_key=req.idempotency_key,
        status="PENDING",
        request_payload=payload,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    bus.publish(
        topic=settings.topic_job_requested,
        key=str(job.job_id),
        payload={"job_id": str(job.job_id)},
    )
    return job, False


def _assets_used_for_job(db: Session, job: Job) -> tuple[Optional[List[str]], List[AssetOut], bool]:
    raw_ids = job.request_payload.get("asset_ids") if job.request_payload else None
    asset_ids = _normalize_asset_ids(raw_ids if isinstance(raw_ids, list) else None)
    used_full = asset_ids is None
    try:
        assets = resolve_job_assets(db, asset_ids)
    except ValueError:
        # Job may reference deleted assets; fall back to empty list for UI.
        return asset_ids, [], used_full
    return asset_ids, [AssetOut(**{k: v for k, v in asset_to_dict(a).items() if k != "object_key"}) for a in assets], used_full


def _build_job_status(db: Session, job: Job) -> JobStatusResponse:
    audit = [
        AuditEntry(
            version=v.version,
            critic_score=v.critic_score,
            passed=v.critic_passed,
            feedback=v.critic_feedback,
            video_url=storage.public_url(v.render_object_key) if v.render_object_key else None,
        )
        for v in job.variants
    ]

    selected_out = None
    if job.selected_version is not None:
        chosen = next((v for v in job.variants if v.version == job.selected_version), None)
        if chosen:
            edl_obj = EditDecisionList.model_validate(chosen.edl_json)
            selected_out = SelectedVariantOut(
                version=chosen.version,
                video_url=storage.public_url(chosen.render_object_key) if chosen.render_object_key else None,
                duration_sec=edl_obj.total_duration,
                critic_score=chosen.critic_score,
                strategy_rationale=edl_obj.strategy_rationale,
                edl=edl_obj,
            )

    asset_ids, assets_used, used_full = _assets_used_for_job(db, job)
    payload = job.request_payload or {}
    brief_raw = payload.get("product_brief") or {}
    benches_raw = payload.get("winning_ad_benchmarks") or []
    product_brief = None
    benchmarks = []
    try:
        if brief_raw:
            product_brief = ProductBrief.model_validate(brief_raw)
    except Exception:
        product_brief = None
    try:
        benchmarks = [AdBenchmark.model_validate(b) for b in benches_raw] if benches_raw else []
    except Exception:
        benchmarks = []

    publish_out = None
    publish_raw = payload.get("google_ads_publish")
    if isinstance(publish_raw, dict) and publish_raw:
        try:
            publish_out = GoogleAdsPublishOut.model_validate(publish_raw)
        except Exception:
            publish_out = None

    return JobStatusResponse(
        job_id=job.job_id,
        idempotency_key=job.idempotency_key,
        status=job.status,
        attempts=len(job.variants),
        quality_warning=job.quality_warning,
        error_message=job.error_message,
        selected_variant=selected_out,
        audit_trail=audit,
        asset_ids=asset_ids,
        assets_used=assets_used,
        used_full_catalog=used_full,
        product_brief=product_brief,
        winning_ad_benchmarks=benchmarks,
        google_ads_publish=publish_out,
    )


def _current_job_asset_id_list(db: Session, job: Job) -> list[str]:
    """Explicit job asset list; snapshots full catalog IDs when asset_ids is null."""
    raw = (job.request_payload or {}).get("asset_ids")
    normalized = _normalize_asset_ids(raw if isinstance(raw, list) else None)
    if normalized is not None:
        return list(normalized)
    return [a.asset_id for a in resolve_job_assets(db, None)]


@app.get("/")
def ui_home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health_check():
    return {"status": "ok", "llm_provider": settings.llm_provider}


@app.get("/jobs")
def list_jobs(limit: int = 20, db: Session = Depends(get_db)):
    limit = max(1, min(limit, 100))
    jobs = db.query(Job).order_by(Job.created_at.desc()).limit(limit).all()
    out = []
    for j in jobs:
        payload = j.request_payload or {}
        brief = payload.get("product_brief") or {}
        brand = brief.get("brand") if isinstance(brief, dict) else None
        product = brief.get("product") if isinstance(brief, dict) else None
        out.append(
            {
                "job_id": str(j.job_id),
                "idempotency_key": j.idempotency_key,
                "status": j.status,
                "quality_warning": j.quality_warning,
                "created_at": j.created_at.isoformat() if j.created_at else None,
                "asset_ids": payload.get("asset_ids"),
                "brand": brand,
                "product": product,
            }
        )
    return out


@app.get("/assets", response_model=List[AssetOut])
def list_assets(db: Session = Depends(get_db)):
    assets = db.query(Asset).order_by(Asset.asset_id).all()
    return [AssetOut(**{k: v for k, v in asset_to_dict(a).items() if k != "object_key"}) for a in assets]


@app.post("/assets", status_code=status.HTTP_201_CREATED, response_model=AssetOut)
async def upload_asset(
    file: UploadFile = File(...),
    asset_id: Optional[str] = Form(None),
    dominant_tone: Optional[str] = Form("dark"),
    visual_tags: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """
    Upload an image or video into the shared catalog.
    Images are converted to a short vertical MP4; videos are normalized to 1080x1920.
    """
    tags = None
    if visual_tags:
        tags = [t.strip() for t in visual_tags.split(",") if t.strip()]
    asset = await ingest_upload(
        db,
        file,
        asset_id=asset_id,
        visual_tags=tags,
        dominant_tone=dominant_tone,
        description=description,
    )
    return AssetOut(**{k: v for k, v in asset_to_dict(asset).items() if k != "object_key"})


@app.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
def create_remix_job(req: CreateJobRequest, db: Session = Depends(get_db)):
    job, deduped = _create_job_record(db, req)
    return {"job_id": str(job.job_id), "status": job.status, "deduplicated": deduped}


@app.post("/jobs/upload", status_code=status.HTTP_202_ACCEPTED)
async def create_remix_job_with_uploads(
    idempotency_key: str = Form(...),
    product_brief: str = Form(..., description="JSON object for ProductBrief"),
    winning_ad_benchmarks: str = Form(..., description="JSON array of AdBenchmark"),
    asset_ids: Optional[str] = Form(None, description="Optional JSON array of existing asset_ids"),
    files: Optional[List[UploadFile]] = File(None),
    upload_dominant_tone: Optional[str] = Form("dark"),
    upload_visual_tags: Optional[str] = Form(None),
    upload_description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """
    Create a job and optionally upload new media in the same request.
    New uploads are added to the shared catalog, then combined with any existing asset_ids.
    If neither files nor asset_ids are provided, the full catalog is used.
    """
    try:
        brief = json.loads(product_brief)
        benchmarks = json.loads(winning_ad_benchmarks)
        existing_ids = json.loads(asset_ids) if asset_ids else None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in form fields: {exc}") from exc

    if existing_ids is not None and not isinstance(existing_ids, list):
        raise HTTPException(status_code=400, detail="asset_ids must be a JSON array")

    tags = None
    if upload_visual_tags:
        tags = [t.strip() for t in upload_visual_tags.split(",") if t.strip()]

    uploaded_ids: List[str] = []
    for upload in files or []:
        if not upload.filename:
            continue
        asset = await ingest_upload(
            db,
            upload,
            visual_tags=tags,
            dominant_tone=upload_dominant_tone,
            description=upload_description,
        )
        uploaded_ids.append(asset.asset_id)

    combined = list(existing_ids or []) + uploaded_ids
    req = CreateJobRequest(
        idempotency_key=idempotency_key,
        product_brief=brief,
        winning_ad_benchmarks=benchmarks,
        asset_ids=combined or None,
    )
    job, deduped = _create_job_record(db, req)
    return {
        "job_id": str(job.job_id),
        "status": job.status,
        "deduplicated": deduped,
        "uploaded_asset_ids": uploaded_ids,
        "asset_ids": (job.request_payload or {}).get("asset_ids"),
    }


@app.post("/jobs/{job_id}/feedback", status_code=status.HTTP_202_ACCEPTED, response_model=JobStatusResponse)
async def submit_job_feedback(
    job_id: UUID,
    feedback: str = Form(..., min_length=3),
    files: Optional[List[UploadFile]] = File(None),
    asset_ops: Optional[str] = Form(
        None,
        description='JSON array aligned with files: {"op":"add"} or {"op":"replace","replace_asset_id":"..."}',
    ),
    upload_dominant_tone: Optional[str] = Form("dark"),
    upload_visual_tags: Optional[str] = Form(None),
    upload_description: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """
    User-driven retry: text feedback + optional asset add/replace, then CRITIQUE_RETRY.
    """
    job = db.query(Job).filter(Job.job_id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in {"COMPLETED", "FAILED"}:
        raise HTTPException(
            status_code=409,
            detail=f"Feedback only allowed when job is COMPLETED or FAILED (current={job.status})",
        )

    feedback_text = feedback.strip()
    if len(feedback_text) < 3:
        raise HTTPException(status_code=400, detail="feedback must be at least 3 characters")

    upload_files = [f for f in (files or []) if f.filename]
    ops: list = []
    if asset_ops:
        try:
            ops = json.loads(asset_ops)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid asset_ops JSON: {exc}") from exc
        if not isinstance(ops, list):
            raise HTTPException(status_code=400, detail="asset_ops must be a JSON array")
    if upload_files and len(ops) not in (0, len(upload_files)):
        raise HTTPException(
            status_code=400,
            detail="asset_ops length must match files length (or be omitted to default all to add)",
        )
    if not ops and upload_files:
        ops = [{"op": "add"} for _ in upload_files]

    tags = None
    if upload_visual_tags:
        tags = [t.strip() for t in upload_visual_tags.split(",") if t.strip()]

    try:
        asset_ids = _current_job_asset_id_list(db, job)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    uploaded_ids: List[str] = []
    for idx, upload in enumerate(upload_files):
        op = ops[idx] if idx < len(ops) else {"op": "add"}
        if not isinstance(op, dict):
            raise HTTPException(status_code=400, detail=f"asset_ops[{idx}] must be an object")
        kind = (op.get("op") or "add").lower()
        asset = await ingest_upload(
            db,
            upload,
            visual_tags=tags,
            dominant_tone=upload_dominant_tone,
            description=upload_description,
        )
        uploaded_ids.append(asset.asset_id)
        if kind == "add":
            if asset.asset_id not in asset_ids:
                asset_ids.append(asset.asset_id)
        elif kind == "replace":
            replace_id = op.get("replace_asset_id")
            if not replace_id or replace_id not in asset_ids:
                raise HTTPException(
                    status_code=400,
                    detail=f"replace_asset_id '{replace_id}' is not in this job's asset list",
                )
            asset_ids = [asset.asset_id if aid == replace_id else aid for aid in asset_ids]
        else:
            raise HTTPException(status_code=400, detail=f"Unknown asset op '{kind}' (use add|replace)")

    variant_count = db.query(Variant).filter(Variant.job_id == job_id).count()
    payload = dict(job.request_payload or {})
    payload["asset_ids"] = asset_ids
    payload["user_feedback"] = feedback_text
    payload["user_retry_count"] = int(payload.get("user_retry_count") or 0) + 1
    # Allow exactly one more planned version beyond current count for this user feedback.
    payload["max_versions_override"] = max(
        int(payload.get("max_versions_override") or 0),
        variant_count + 1,
        settings.max_versions,
    )

    user_feedback_line = f"USER FEEDBACK: {feedback_text}"
    latest = (
        db.query(Variant)
        .filter(Variant.job_id == job_id)
        .order_by(Variant.version.desc())
        .first()
    )
    if latest:
        prior = (latest.critic_feedback or "").strip()
        latest.critic_feedback = (
            f"{user_feedback_line}\n(previous critic note: {prior})" if prior else user_feedback_line
        )

    job.request_payload = payload
    flag_modified(job, "request_payload")
    job.status = "CRITIQUE_RETRY"
    job.selected_version = None
    job.quality_warning = False
    job.error_message = None
    db.commit()
    db.refresh(job)

    bus.publish(
        topic=settings.topic_job_requested,
        key=str(job.job_id),
        payload={"job_id": str(job.job_id), "user_feedback": True},
    )

    # Re-load relationships for response
    job = db.query(Job).filter(Job.job_id == job_id).one()
    return _build_job_status(db, job)


@app.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job_status(job_id: UUID, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.job_id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _build_job_status(db, job)


@app.get("/google-ads/status")
def google_ads_status():
    return gads.auth_status()


@app.get("/oauth/google/ads/start")
def google_ads_oauth_start():
    try:
        state = secrets.token_urlsafe(24)
        # authorization_url() also persists PKCE code_verifier for the callback.
        url = gads.authorization_url(state)
        return RedirectResponse(url)
    except (gads.GoogleAdsConfigError, gads.GoogleAdsAuthError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/oauth2/callback/google")
def google_ads_oauth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    def _err_redirect(msg: str) -> RedirectResponse:
        logger.error("Google Ads OAuth failed: %s (state=%s)", msg, state)
        return RedirectResponse(f"/?google_ads=error&detail={quote(msg, safe='')}")

    if error:
        return _err_redirect(error)
    if not code:
        return _err_redirect("Missing OAuth code")
    try:
        # Rebuild the public callback URL so redirect_uri matches the OAuth client config.
        from urllib.parse import parse_qs, urlencode, urlparse

        parsed = urlparse(str(request.url))
        flat = {k: v[-1] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        auth_response = f"{settings.google_oauth_redirect_uri}?{urlencode(flat)}"
        logger.info("Google Ads OAuth callback exchanging code (state=%s)", state)
        gads.exchange_code_for_token(
            code,
            state=state,
            authorization_response=auth_response,
        )
        logger.info("Google Ads OAuth connected successfully")
    except gads.GoogleAdsAuthError as exc:
        return _err_redirect(str(exc))
    except Exception as exc:
        return _err_redirect(f"OAuth exchange failed: {exc}")
    return RedirectResponse("/?google_ads=connected#output")


@app.post("/google-ads/disconnect")
def google_ads_disconnect():
    removed = gads.disconnect()
    return {"disconnected": removed, **gads.auth_status()}


@app.post("/jobs/{job_id}/publish/google-ads", response_model=JobStatusResponse)
def publish_job_to_google_ads(job_id: UUID, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.job_id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "COMPLETED":
        raise HTTPException(status_code=400, detail="Only COMPLETED jobs can be published to Google Ads")
    if job.selected_version is None:
        raise HTTPException(status_code=400, detail="Job has no selected variant to publish")

    chosen = next((v for v in job.variants if v.version == job.selected_version), None)
    if not chosen or not chosen.render_object_key:
        raise HTTPException(status_code=400, detail="Selected variant has no rendered MP4")

    video_path = storage.get_path(chosen.render_object_key)
    payload = dict(job.request_payload or {})
    brief = payload.get("product_brief") or {}
    brand = brief.get("brand") if isinstance(brief, dict) else ""
    product = brief.get("product") if isinstance(brief, dict) else ""

    try:
        cid = gads.customer_id()
    except gads.GoogleAdsConfigError:
        cid = "".join(ch for ch in settings.google_ads_customer_id if ch.isdigit())
    payload["google_ads_publish"] = {"status": "publishing", "customer_id": cid}
    job.request_payload = payload
    flag_modified(job, "request_payload")
    db.commit()

    try:
        result = gads.publish_mp4_to_google_ads(
            video_path=video_path,
            brand=brand or "",
            product=product or "",
            job_id=str(job.job_id),
            description=(brief.get("value_prop") if isinstance(brief, dict) else None) or "",
        )
        payload["google_ads_publish"] = {
            "status": "published",
            "youtube_video_id": result.youtube_video_id,
            "youtube_url": result.youtube_url,
            "asset_resource_name": result.asset_resource_name,
            "upload_resource_name": result.upload_resource_name,
            "video_title": result.video_title,
            "customer_id": result.customer_id,
            "published_at": result.published_at,
        }
    except gads.GoogleAdsAuthError as exc:
        payload["google_ads_publish"] = {"status": "error", "error": str(exc)}
        job.request_payload = payload
        flag_modified(job, "request_payload")
        db.commit()
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (gads.GoogleAdsConfigError, gads.GoogleAdsPublishError) as exc:
        payload["google_ads_publish"] = {"status": "error", "error": str(exc)}
        job.request_payload = payload
        flag_modified(job, "request_payload")
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        payload["google_ads_publish"] = {"status": "error", "error": str(exc)}
        job.request_payload = payload
        flag_modified(job, "request_payload")
        db.commit()
        raise HTTPException(status_code=500, detail=f"Google Ads publish failed: {exc}") from exc

    job.request_payload = payload
    flag_modified(job, "request_payload")
    db.commit()
    db.refresh(job)
    job = db.query(Job).filter(Job.job_id == job_id).one()
    return _build_job_status(db, job)
