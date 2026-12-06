from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, model_validator


class SegmentRole(str, Enum):
    HOOK = "hook"
    BODY = "body"
    CTA = "cta"


class TextPosition(str, Enum):
    TOP_SAFE = "top_safe"       # y=280 (avoids TikTok/Reels top UI bar)
    CENTER = "center"           # y=(h-text_h)/2
    BOTTOM_SAFE = "bottom_safe" # y=1450 (avoids bottom caption & right icons)


class TextOverlay(BaseModel):
    text: str = Field(..., min_length=2, max_length=45, description="Short punchy on-screen caption")
    position: TextPosition = TextPosition.TOP_SAFE
    bg_pill: bool = Field(default=True, description="Semi-transparent dark contrast pill")
    font_size: int = Field(default=56, ge=36, le=78)


class ClipSegment(BaseModel):
    sequence_order: int = Field(..., ge=1)
    role: SegmentRole
    asset_id: str = Field(..., description="Must match an asset_id in Postgres assets table")
    start_sec: float = Field(..., ge=0.0)
    # Use ge (not gt): google-genai Schema rejects JSON-Schema exclusiveMinimum
    end_sec: float = Field(..., ge=0.0)
    # Required (not Optional): google-genai schema transform breaks on anyOf[$ref, null]
    overlay: TextOverlay

    @model_validator(mode="after")
    def validate_segment_bounds(self) -> "ClipSegment":
        if self.end_sec <= self.start_sec:
            raise ValueError(f"end_sec ({self.end_sec}) must be > start_sec ({self.start_sec})")
        if (self.end_sec - self.start_sec) < 1.5:
            raise ValueError("Each clip segment must be at least 1.5 seconds long")
        return self


class EditDecisionList(BaseModel):
    strategy_rationale: str = Field(..., description="Why this hook & visual flow was chosen")
    hook_pattern_used: str = Field(..., description="e.g., Pain-Point Question, Contrarian Claim")
    segments: List[ClipSegment] = Field(..., min_length=2, max_length=5)
    voiceover_script: Optional[str] = Field(None, max_length=300)

    @property
    def total_duration(self) -> float:
        return round(sum(s.end_sec - s.start_sec for s in self.segments), 2)
