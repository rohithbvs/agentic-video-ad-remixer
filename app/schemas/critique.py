from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field


class VisualIssueType(str, Enum):
    LOW_CONTRAST = "low_contrast"
    TEXT_OVERFLOW = "text_overflow"
    SAFE_ZONE_VIOLATION = "safe_zone"
    VISUAL_MISMATCH = "visual_mismatch"


class FrameEvaluation(BaseModel):
    frame_role: str = Field(..., description="'hook', 'body', or 'cta'")
    legible: bool
    safe_zone_ok: bool
    issues: List[VisualIssueType] = Field(default_factory=list)


class CritiqueResult(BaseModel):
    overall_score: float = Field(..., ge=0.0, le=1.0)
    passed: bool
    frame_checks: List[FrameEvaluation]
    actionable_fix: Optional[str] = Field(
        None,
        description="Concrete EDL fix instruction if failed (e.g. 'Set bg_pill=true on hook segment')",
    )
