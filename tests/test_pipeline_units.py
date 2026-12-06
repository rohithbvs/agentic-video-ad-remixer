from pathlib import Path
import pytest
from app.schemas.edl import (
    ClipSegment,
    EditDecisionList,
    SegmentRole,
    TextOverlay,
    TextPosition,
)
from app.workers.planner.validator import validate_edl_against_catalog
from app.workers.render.ffmpeg_builder import build_ffmpeg_command, escape_drawtext
from app.workers.critic.vlm_client import _mock_critique


def _sample_edl(hook_pill: bool = True) -> EditDecisionList:
    return EditDecisionList(
        strategy_rationale="Test rationale",
        hook_pattern_used="Question Hook",
        segments=[
            ClipSegment(
                sequence_order=1,
                role=SegmentRole.HOOK,
                asset_id="clip_tired_desk",
                start_sec=0.0,
                end_sec=3.5,
                overlay=TextOverlay(
                    text="3 PM: Still tired?",
                    position=TextPosition.TOP_SAFE,
                    bg_pill=hook_pill,
                ),
            ),
            ClipSegment(
                sequence_order=2,
                role=SegmentRole.CTA,
                asset_id="clip_product_pack",
                start_sec=0.0,
                end_sec=3.5,
                overlay=TextOverlay(
                    text="Get 20% Off",
                    position=TextPosition.BOTTOM_SAFE,
                    bg_pill=True,
                ),
            ),
        ],
    )


def test_edl_catalog_validation_passes():
    edl = _sample_edl()
    validate_edl_against_catalog(edl, {"clip_tired_desk": 5.0, "clip_product_pack": 5.0})


def test_edl_catalog_rejects_unknown_asset():
    edl = _sample_edl()
    with pytest.raises(ValueError, match="Unknown asset_id"):
        validate_edl_against_catalog(edl, {"clip_tired_desk": 5.0})


def test_ffmpeg_builder_escapes_and_compiles():
    assert "\\:" in escape_drawtext("3 PM: Crash")
    assert "\\%" in escape_drawtext("20% Off")

    edl = _sample_edl()
    cmd = build_ffmpeg_command(
        edl=edl,
        asset_paths={
            "clip_tired_desk": Path("/tmp/a.mp4"),
            "clip_product_pack": Path("/tmp/b.mp4"),
        },
        output_path=Path("/tmp/out.mp4"),
    )
    joined = " ".join(cmd)
    assert "-filter_complex" in cmd
    assert "concat=n=2:v=1:a=1[outv][raw_a]" in joined
    assert "loudnorm" in joined
    assert "+faststart" in cmd


def test_mock_critic_flags_missing_contrast_pill():
    bad = _mock_critique(_sample_edl(hook_pill=False))
    assert not bad.passed
    assert bad.overall_score < 0.75

    good = _mock_critique(_sample_edl(hook_pill=True))
    assert good.passed
    assert good.overall_score >= 0.90
