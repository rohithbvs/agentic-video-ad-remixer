"""
Generates standardized 1080x1920 30fps H.264/AAC MP4 seed clips using FFmpeg lavfi
and registers them in PostgreSQL so the pipeline runs end-to-end out of the box.
"""
import subprocess
import tempfile
from pathlib import Path

from app.config import settings
from app.db import Asset, SessionLocal, init_db
from app.storage import storage

SEED_SPECS = [
    {
        "asset_id": "clip_tired_desk",
        "duration_sec": 5.0,
        "bg_color": "0xF2E8CF",  # Bright background (tests contrast pill!)
        "freq": 220,
        "visual_tags": ["remote-work", "fatigue", "desk", "hook"],
        "dominant_tone": "bright",
        "label": "SCENE: TIRED AT DESK",
    },
    {
        "asset_id": "clip_pour_water",
        "duration_sec": 6.0,
        "bg_color": "0x1D3557",
        "freq": 330,
        "visual_tags": ["product-demo", "hydration", "pouring", "close-up"],
        "dominant_tone": "dark",
        "label": "SCENE: ELECTROLYTE POUR",
    },
    {
        "asset_id": "clip_runner_morning",
        "duration_sec": 5.0,
        "bg_color": "0x2A9D8F",
        "freq": 392,
        "visual_tags": ["fitness", "running", "energy", "lifestyle"],
        "dominant_tone": "dark",
        "label": "SCENE: MORNING RUNNER",
    },
    {
        "asset_id": "clip_product_pack",
        "duration_sec": 5.0,
        "bg_color": "0x264653",
        "freq": 440,
        "visual_tags": ["packshot", "offer", "cta"],
        "dominant_tone": "dark",
        "label": "SCENE: STARTER PACK SHOT",
    },
    {
        "asset_id": "clip_skin_closeup",
        "duration_sec": 5.0,
        "bg_color": "0xF8EDEB",  # Bright pastel -> contrast check if pill=False
        "freq": 262,
        "visual_tags": ["skincare", "texture", "blemish", "close-up", "hook"],
        "dominant_tone": "bright",
        "label": "SCENE: UNFILTERED SKIN CLOSE-UP",
    },
    {
        "asset_id": "clip_serum_dropper",
        "duration_sec": 6.0,
        "bg_color": "0x2B2D42",
        "freq": 349,
        "visual_tags": ["skincare", "dropper", "formula", "macro", "product-demo"],
        "dominant_tone": "dark",
        "label": "SCENE: SERUM DROPPER SWIRL",
    },
    {
        "asset_id": "clip_morning_routine",
        "duration_sec": 5.0,
        "bg_color": "0x3D5A80",
        "freq": 392,
        "visual_tags": ["skincare", "routine", "application", "lifestyle"],
        "dominant_tone": "dark",
        "label": "SCENE: 2-STEP MORNING ROUTINE",
    },
    {
        "asset_id": "clip_serum_bundle",
        "duration_sec": 5.0,
        "bg_color": "0x1B4332",
        "freq": 440,
        "visual_tags": ["skincare", "packshot", "bundle", "cta"],
        "dominant_tone": "dark",
        "label": "SCENE: CLEAR SKIN STARTER SET",
    },
    {
        "asset_id": "clip_can_crack_closeup",
        "duration_sec": 5.0,
        "bg_color": "0xFFF3B0",  # Bright yellow/gold tone -> triggers V1 contrast check if pill=False
        "freq": 294,
        "visual_tags": ["energy-drink", "can-open", "macro", "asmr", "hook"],
        "dominant_tone": "bright",
        "label": "SCENE: ICE COLD CAN CRACK",
    },
    {
        "asset_id": "clip_coding_late_focus",
        "duration_sec": 6.0,
        "bg_color": "0x14213D",
        "freq": 349,
        "visual_tags": ["focus", "deep-work", "desk", "gaming", "lifestyle"],
        "dominant_tone": "dark",
        "label": "SCENE: DEEP WORK FOCUS MODE",
    },
    {
        "asset_id": "clip_citrus_splash_pour",
        "duration_sec": 5.0,
        "bg_color": "0xE85D04",
        "freq": 392,
        "visual_tags": ["ingredients", "citrus", "nootropics", "product-demo"],
        "dominant_tone": "dark",
        "label": "SCENE: L-THEANINE + CITRUS POUR",
    },
    {
        "asset_id": "clip_voltrush_variety_pack",
        "duration_sec": 5.0,
        "bg_color": "0x0B132B",
        "freq": 440,
        "visual_tags": ["packshot", "variety-pack", "offer", "cta"],
        "dominant_tone": "dark",
        "label": "SCENE: 12-CAN VARIETY PACK",
    },
    {
        "asset_id": "clip_track_sprint_start",
        "duration_sec": 5.0,
        "bg_color": "0xFFF3B0",  # Bright morning track light -> triggers V1 contrast check if pill=False
        "freq": 294,
        "visual_tags": ["sports", "track", "sprint", "athletics", "hook"],
        "dominant_tone": "bright",
        "label": "SCENE: TRACK SPRINTER WARMUP",
    },
    {
        "asset_id": "clip_heavy_squat_focus",
        "duration_sec": 6.0,
        "bg_color": "0x14213D",
        "freq": 349,
        "visual_tags": ["gym", "strength-training", "steady-heart-rate", "focus", "lifestyle"],
        "dominant_tone": "dark",
        "label": "SCENE: STEADY LIFTING NO JITTERS",
    },
    {
        "asset_id": "clip_electrolyte_citrus_pour",
        "duration_sec": 5.0,
        "bg_color": "0xE85D04",
        "freq": 392,
        "visual_tags": ["electrolytes", "l-theanine", "citrus", "clean-fuel", "product-demo"],
        "dominant_tone": "dark",
        "label": "SCENE: 150MG NATURAL CAFFEINE + ELECTROLYTES",
    },
    {
        "asset_id": "clip_voltrush_gym_pack",
        "duration_sec": 5.0,
        "bg_color": "0x0B132B",
        "freq": 440,
        "visual_tags": ["packshot", "gym-bag", "variety-pack", "offer", "cta"],
        "dominant_tone": "dark",
        "label": "SCENE: 12-CAN ATHLETE TRIAL PACK",
    },
]


def main() -> None:
    init_db()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        with SessionLocal() as db:
            for spec in SEED_SPECS:
                out_mp4 = tmp_dir / f"{spec['asset_id']}.mp4"
                dur = spec["duration_sec"]
                # Escape ':' in label text — FFmpeg treats bare colons as option separators.
                label = spec["label"].replace(":", r"\:")
                cmd = [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={spec['bg_color']}:s=1080x1920:r=30:d={dur}",
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency={spec['freq']}:sample_rate=44100:duration={dur}",
                    "-vf",
                    (
                        f"drawtext=fontfile={settings.font_path}:text='{label}'"
                        ":fontsize=44:fontcolor=gray:x=(w-text_w)/2:y=960"
                    ),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    str(out_mp4),
                ]
                subprocess.run(cmd, check=True, capture_output=True)

                obj_key = f"seed_assets/{spec['asset_id']}.mp4"
                storage.save_file(out_mp4, obj_key)

                description = spec.get("description") or spec.get("label")
                existing = db.query(Asset).filter(Asset.asset_id == spec["asset_id"]).first()
                if existing:
                    existing.object_key = obj_key
                    existing.duration_sec = dur
                    existing.visual_tags = spec["visual_tags"]
                    existing.dominant_tone = spec["dominant_tone"]
                    existing.description = description
                else:
                    db.add(
                        Asset(
                            asset_id=spec["asset_id"],
                            object_key=obj_key,
                            duration_sec=dur,
                            visual_tags=spec["visual_tags"],
                            dominant_tone=spec["dominant_tone"],
                            description=description,
                        )
                    )
                print(f"Seeded standardized clip: {spec['asset_id']} ({dur}s)")
            db.commit()


if __name__ == "__main__":
    main()
