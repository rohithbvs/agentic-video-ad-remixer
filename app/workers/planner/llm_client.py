import json
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from app.assets_service import extract_preview_jpeg
from app.config import settings
from app.schemas.edl import (
    ClipSegment,
    EditDecisionList,
    SegmentRole,
    TextOverlay,
    TextPosition,
)
from app.storage import storage


def generate_edl_with_llm(
    request_payload: dict,
    assets_catalog: List[dict],
    version: int,
    previous_edl: Optional[dict] = None,
    critic_feedback: Optional[str] = None,
    validation_error: Optional[str] = None,
) -> tuple[EditDecisionList, str]:
    """
    Generates a structured EditDecisionList via Gemini or deterministic Mock mode.
    Gemini path is multimodal: catalog metadata + a JPEG preview frame per asset.
    """
    if settings.llm_provider.lower() == "mock":
        return _mock_generate_edl(request_payload, assets_catalog, version, critic_feedback)

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)
    catalog_for_prompt = [
        {
            "asset_id": a["asset_id"],
            "duration_sec": a["duration_sec"],
            "visual_tags": a.get("visual_tags") or [],
            "dominant_tone": a.get("dominant_tone"),
            "description": a.get("description"),
        }
        for a in assets_catalog
    ]
    prompt_parts = [
        "You are an expert performance-marketing Creative Strategist.",
        "Design a high-converting vertical short-form video ad EditDecisionList (EDL).",
        f"Product Brief & Winning Benchmarks:\n{json.dumps(request_payload, indent=2)}",
        f"Available Standardized Video Clips (metadata):\n{json.dumps(catalog_for_prompt, indent=2)}",
        "Each clip below is followed by a representative JPEG frame so you can see the visual content.",
        "Use asset_id values exactly as provided. Prefer clips whose visuals match the brief.",
        "Rules: total duration 6s-30s, 3 segments (hook, body, cta), captions <= 45 chars.",
    ]
    if critic_feedback:
        if previous_edl:
            prompt_parts.append(
                f"REVISION REQUEST / CRITIQUE:\n{critic_feedback}\n"
                f"Previous EDL:\n{json.dumps(previous_edl, indent=2)}\n"
                "Apply the feedback while preserving persuasive quality."
            )
        else:
            prompt_parts.append(
                f"REVISION REQUEST / CRITIQUE:\n{critic_feedback}\n"
                "Apply this feedback when designing the EDL."
            )
    if validation_error:
        prompt_parts.append(
            f"YOUR LAST OUTPUT FAILED VALIDATION: {validation_error}. Correct it strictly."
        )

    contents: list = ["\n\n".join(prompt_parts)]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for asset in assets_catalog:
            asset_id = asset["asset_id"]
            object_key = asset.get("object_key")
            contents.append(
                f"Preview frame for asset_id={asset_id} "
                f"(tone={asset.get('dominant_tone')}, tags={asset.get('visual_tags')}, "
                f"description={asset.get('description') or 'n/a'})"
            )
            if not object_key:
                contents.append("(no media object_key available for this asset)")
                continue
            video_path = storage.get_path(object_key)
            if not video_path.exists():
                contents.append(f"(missing media file for {asset_id})")
                continue
            jpg_path = tmp_dir / f"{asset_id}.jpg"
            at = min(0.5, max(0.1, float(asset.get("duration_sec") or 1.0) * 0.35))
            extract_preview_jpeg(video_path, jpg_path, at_sec=at)
            contents.append(
                types.Part.from_bytes(data=jpg_path.read_bytes(), mime_type="image/jpeg")
            )

        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=EditDecisionList,
                temperature=0.3,
            ),
        )
    edl = EditDecisionList.model_validate_json(resp.text)
    return edl, settings.gemini_model


def _mock_generate_edl(
    request_payload: dict,
    assets_catalog: List[dict],
    version: int,
    critic_feedback: Optional[str],
) -> tuple[EditDecisionList, str]:
    """
    Zero-key deterministic planner.
    On version=1 (when SIMULATE_V1_CRITIQUE_FAIL=true), sets bg_pill=False on a bright clip
    so you can watch the full VLM Critic self-healing retry produce version=2 with bg_pill=True!
    """
    by_id: Dict[str, dict] = {a["asset_id"]: a for a in assets_catalog}
    ids = list(by_id.keys())
    hook_id = "clip_tired_desk" if "clip_tired_desk" in by_id else ids[0]
    body_id = "clip_pour_water" if "clip_pour_water" in by_id else ids[min(1, len(ids) - 1)]
    cta_id = "clip_product_pack" if "clip_product_pack" in by_id else ids[-1]

    brief = request_payload.get("product_brief", {})
    cta_copy = brief.get("cta", "Shop Starter Pack ->")[:45]

    use_pill_on_hook = True
    if version == 1 and settings.simulate_v1_critique_fail and not critic_feedback:
        use_pill_on_hook = False

    edl = EditDecisionList(
        strategy_rationale=(
            "Adapted top ROAS '3 PM crash' pain-point question hook paired with rapid demo and clear CTA."
            if version == 1
            else "Applied VLM Critic fix: enabled dark contrast bg_pill on bright hook frame for instant legibility."
        ),
        hook_pattern_used="Relatable Pain-Point Question",
        segments=[
            ClipSegment(
                sequence_order=1,
                role=SegmentRole.HOOK,
                asset_id=hook_id,
                start_sec=0.0,
                end_sec=min(3.5, by_id[hook_id]["duration_sec"]),
                overlay=TextOverlay(
                    text="Crashing at 3 PM after 3 coffees?",
                    position=TextPosition.TOP_SAFE,
                    bg_pill=use_pill_on_hook,
                    font_size=54,
                ),
            ),
            ClipSegment(
                sequence_order=2,
                role=SegmentRole.BODY,
                asset_id=body_id,
                start_sec=0.5,
                end_sec=min(4.5, by_id[body_id]["duration_sec"]),
                overlay=TextOverlay(
                    text="3x Electrolytes. Zero Sugar.",
                    position=TextPosition.CENTER,
                    bg_pill=True,
                    font_size=56,
                ),
            ),
            ClipSegment(
                sequence_order=3,
                role=SegmentRole.CTA,
                asset_id=cta_id,
                start_sec=0.0,
                end_sec=min(3.5, by_id[cta_id]["duration_sec"]),
                overlay=TextOverlay(
                    text=cta_copy,
                    position=TextPosition.BOTTOM_SAFE,
                    bg_pill=True,
                    font_size=54,
                ),
            ),
        ],
    )
    return edl, "mock-planner-v1"
