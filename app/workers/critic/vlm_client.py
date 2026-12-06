import json
from pathlib import Path
from typing import Dict
from app.config import settings
from app.schemas.critique import CritiqueResult, FrameEvaluation, VisualIssueType
from app.schemas.edl import EditDecisionList


def evaluate_keyframes_with_vlm(
    edl: EditDecisionList,
    keyframe_paths: Dict[str, Path],
    product_brief: dict,
) -> CritiqueResult:
    """
    Evaluates extracted keyframes via Gemini Multimodal VLM or deterministic Mock Critic.
    """
    if settings.llm_provider.lower() == "mock":
        return _mock_critique(edl)

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)
    contents: list = [
        "You are a strict Visual QA Critic for mobile vertical video ads (9:16).",
        "Inspect these rendered keyframes for text contrast/legibility, safe-zone placement, and brief alignment.",
        f"Product Brief: {json.dumps(product_brief)}",
        f"Rendered EDL: {edl.model_dump_json()}",
    ]
    for role, img_path in keyframe_paths.items():
        contents.append(f"Frame role: {role}")
        contents.append(
            types.Part.from_bytes(data=img_path.read_bytes(), mime_type="image/jpeg")
        )

    resp = client.models.generate_content(
        model=settings.gemini_model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=CritiqueResult,
            temperature=0.1,
        ),
    )
    return CritiqueResult.model_validate_json(resp.text)


def _mock_critique(edl: EditDecisionList) -> CritiqueResult:
    """
    Inspects the EDL deterministically: flags low contrast if any caption omits bg_pill=True.
    """
    checks = []
    failed_roles = []
    for seg in edl.segments:
        has_pill = seg.overlay.bg_pill if seg.overlay else True
        if not has_pill:
            failed_roles.append(seg.role.value)
            checks.append(
                FrameEvaluation(
                    frame_role=seg.role.value,
                    legible=False,
                    safe_zone_ok=True,
                    issues=[VisualIssueType.LOW_CONTRAST],
                )
            )
        else:
            checks.append(
                FrameEvaluation(
                    frame_role=seg.role.value,
                    legible=True,
                    safe_zone_ok=True,
                    issues=[],
                )
            )

    if failed_roles:
        return CritiqueResult(
            overall_score=0.62,
            passed=False,
            frame_checks=checks,
            actionable_fix=(
                f"Low text contrast detected on {failed_roles} over bright background; "
                "enable bg_pill=true on all text overlays."
            ),
        )

    return CritiqueResult(
        overall_score=0.92,
        passed=True,
        frame_checks=checks,
        actionable_fix=None,
    )
