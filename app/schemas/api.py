from typing import List, Optional
from uuid import UUID
from pydantic import BaseModel, Field
from app.schemas.edl import EditDecisionList


class ProductBrief(BaseModel):
    brand: str
    product: str
    target_audience: str
    value_prop: str
    cta: str


class AdBenchmark(BaseModel):
    ad_id: str
    hook_text: str
    thumbstop_rate: float = Field(..., ge=0.0, le=1.0)
    ctr: float = Field(..., ge=0.0, le=1.0)
    roas: float = Field(..., ge=0.0)


class CreateJobRequest(BaseModel):
    idempotency_key: str = Field(..., min_length=4, max_length=128)
    product_brief: ProductBrief
    winning_ad_benchmarks: List[AdBenchmark] = Field(..., min_length=1)
    # Optional: if omitted/empty, planner uses the full shared catalog (seeds + uploads).
    # If provided, planner uses ONLY these asset_ids (no merge with other seeds).
    asset_ids: Optional[List[str]] = Field(
        default=None,
        description="Optional subset of shared catalog asset_ids for this job",
    )


class AssetOut(BaseModel):
    asset_id: str
    duration_sec: float
    visual_tags: List[str]
    dominant_tone: str
    description: Optional[str] = None
    video_url: str


class AuditEntry(BaseModel):
    version: int
    critic_score: Optional[float]
    passed: Optional[bool]
    feedback: Optional[str]
    video_url: Optional[str]


class SelectedVariantOut(BaseModel):
    version: int
    video_url: Optional[str]
    duration_sec: float
    critic_score: Optional[float]
    strategy_rationale: str
    edl: EditDecisionList


class GoogleAdsPublishOut(BaseModel):
    status: str
    youtube_video_id: Optional[str] = None
    youtube_url: Optional[str] = None
    asset_resource_name: Optional[str] = None
    upload_resource_name: Optional[str] = None
    video_title: Optional[str] = None
    customer_id: Optional[str] = None
    published_at: Optional[str] = None
    error: Optional[str] = None


class JobStatusResponse(BaseModel):
    job_id: UUID
    idempotency_key: str
    status: str
    attempts: int
    quality_warning: bool
    error_message: Optional[str] = None
    selected_variant: Optional[SelectedVariantOut] = None
    audit_trail: List[AuditEntry] = Field(default_factory=list)
    asset_ids: Optional[List[str]] = None
    assets_used: List[AssetOut] = Field(default_factory=list)
    used_full_catalog: bool = True
    product_brief: Optional[ProductBrief] = None
    winning_ad_benchmarks: List[AdBenchmark] = Field(default_factory=list)
    google_ads_publish: Optional[GoogleAdsPublishOut] = None
