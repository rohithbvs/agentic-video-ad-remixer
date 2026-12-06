from typing import Dict
from app.schemas.edl import EditDecisionList


def validate_edl_against_catalog(
    edl: EditDecisionList, asset_durations: Dict[str, float]
) -> None:
    """Deterministic business-rule validator executed after Pydantic parsing."""
    expected_orders = list(range(1, len(edl.segments) + 1))
    actual_orders = [s.sequence_order for s in edl.segments]
    if actual_orders != expected_orders:
        raise ValueError(
            f"sequence_order must be contiguous {expected_orders}, got {actual_orders}"
        )

    for seg in edl.segments:
        if seg.asset_id not in asset_durations:
            valid_ids = sorted(asset_durations.keys())
            raise ValueError(
                f"Unknown asset_id '{seg.asset_id}'. Available assets: {valid_ids}"
            )
        max_dur = asset_durations[seg.asset_id]
        if seg.end_sec > max_dur:
            raise ValueError(
                f"Segment '{seg.asset_id}' end_sec ({seg.end_sec}s) exceeds clip duration ({max_dur}s)"
            )

    if not (6.0 <= edl.total_duration <= 35.0):
        raise ValueError(
            f"Total ad duration ({edl.total_duration}s) must be between 6.0s and 35.0s"
        )
