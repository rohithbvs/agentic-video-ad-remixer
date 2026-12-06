import subprocess
from pathlib import Path
from typing import Dict, List

from app.config import settings
from app.schemas.edl import EditDecisionList, TextPosition

Y_COORDS = {
    TextPosition.TOP_SAFE: "280",
    TextPosition.CENTER: "(h-text_h)/2",
    TextPosition.BOTTOM_SAFE: "1450",
}


def escape_drawtext(text: str) -> str:
    """Escapes special characters (\, :, ', %) for FFmpeg drawtext filtergraphs."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _probe_has_audio(path: Path) -> bool:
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


def build_ffmpeg_command(
    edl: EditDecisionList,
    asset_paths: Dict[str, Path],
    output_path: Path,
    font_path: str = settings.font_path,
) -> List[str]:
    """
    Compiles an EditDecisionList into a single-pass FFmpeg filter_complex CLI invocation.

    Clips without an audio stream get a silent anullsrc input so concat never fails with
    'matches no streams'.
    """
    inputs: List[str] = []
    filter_chains: List[str] = []
    concat_streams: List[str] = []
    next_input_idx = 0

    for seg_i, seg in enumerate(edl.segments):
        clip_path = asset_paths[seg.asset_id]
        has_audio = _probe_has_audio(clip_path)

        v_input_idx = next_input_idx
        inputs.extend(["-i", str(clip_path)])
        next_input_idx += 1

        a_input_idx = v_input_idx
        if not has_audio:
            inputs.extend(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=44100",
                ]
            )
            a_input_idx = next_input_idx
            next_input_idx += 1

        v_chain = f"[{v_input_idx}:v]trim=start={seg.start_sec}:end={seg.end_sec},setpts=PTS-STARTPTS"
        if seg.overlay:
            safe_txt = escape_drawtext(seg.overlay.text)
            y_expr = Y_COORDS[seg.overlay.position]
            box_part = ":box=1:boxcolor=black@0.68:boxborderw=18" if seg.overlay.bg_pill else ""
            v_chain += (
                f",drawtext=fontfile={font_path}:text='{safe_txt}'"
                f":fontsize={seg.overlay.font_size}:fontcolor=white"
                f":x=(w-text_w)/2:y={y_expr}{box_part}"
            )

        v_lbl = f"[v{seg_i}]"
        a_lbl = f"[a{seg_i}]"
        filter_chains.append(f"{v_chain}{v_lbl}")
        filter_chains.append(
            f"[{a_input_idx}:a]atrim=start={seg.start_sec}:end={seg.end_sec},asetpts=PTS-STARTPTS{a_lbl}"
        )
        concat_streams.append(f"{v_lbl}{a_lbl}")

    n = len(edl.segments)
    filter_chains.append(f"{''.join(concat_streams)}concat=n={n}:v=1:a=1[outv][raw_a]")
    filter_chains.append("[raw_a]loudnorm=I=-14:TP=-1.5:LRA=11[outa]")

    return [
        "ffmpeg",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(filter_chains),
        "-map",
        "[outv]",
        "-map",
        "[outa]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
