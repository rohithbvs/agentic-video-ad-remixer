# Low-Level Design: Worker 2 — Deterministic FFmpeg Engine (`app/workers/render`)

## Responsibility
Consumes `ad.edl.generated`, compiles the JSON EDL into a single-pass FFmpeg `filter_complex` command, renders a browser-ready vertical MP4 (`1080x1920`, `yuv420p`, `+faststart`), extracts 3 keyframes (`hook`, `body`, `cta`), saves artifacts via `StorageBackend`, and publishes `ad.render.ready`.

## Key Engineering Details
1. **Single-Pass `filter_complex` Graph (`ffmpeg_builder.py`):**
   - Per segment: `[idx:v]trim=start=S:end=E,setpts=PTS-STARTPTS,drawtext=...[v_idx]` and `[idx:a]atrim=start=S:end=E,asetpts=PTS-STARTPTS[a_idx]`.
   - Concatenation: `[v0][a0][v1][a1]...concat=n=K:v=1:a=1[outv][raw_a]`.
   - Audio Normalization: `[raw_a]loudnorm=I=-14:TP=-1.5:LRA=11[outa]`.
2. **Safe-Zone Coordinates:**
   - `top_safe` (`y=280`): Clears Instagram Reels / TikTok top status & live bar.
   - `center` (`y=(h-text_h)/2`): Mid-screen emphasis.
   - `bottom_safe` (`y=1450`): Clears bottom caption area and right-rail engagement icons.
3. **Disk Leak Protection:**
   All intermediate work runs inside `tempfile.TemporaryDirectory(prefix=f"render_{job_id}_")`, guaranteeing cleanup in `finally:` even on subprocess timeout (`60s`) or non-zero FFmpeg exit codes.
4. **Kafka Rebalance Prevention:**
   Configured with `max.poll.interval.ms = 300000` (5 mins) and manual single-message offset commits.
