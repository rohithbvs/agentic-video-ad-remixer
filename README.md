# Agentic Video Ad Remixer

Event-driven **AI creative strategy + automated vertical ad video editing**: product brief in → planned EDL → FFmpeg MP4 → multimodal VLM critique with self-healing retries → optional Google Ads asset upload.

## Demo

GitHub README does **not** inline-play committed MP4s (the `<video>` tag is sanitized). Use the preview below — click to open/play the recording:

[![Demo — click to play](docs/demo-poster.jpg)](docs/demo.mp4)

**[▶ Play demo video](docs/demo.mp4)** (~1.2 MB) · UI walkthrough: submit brief → pipeline → output / refine → Google Ads publish

> Tip for a true in-README player: upload the same clip to YouTube/Loom and paste that link, or drag-drop the MP4 into a GitHub issue comment (GitHub hosts an embeddable URL you can paste here).

---

## Features

### Core pipeline
- **Idempotent job API** (`POST /jobs`, `POST /jobs/upload`) with Postgres-backed job/variant state
- **Planner worker** — Gemini (or mock) produces a structured `EditDecisionList` (hook / body / CTA) from brief + winning-ad benchmarks + asset catalog (metadata + preview JPEGs)
- **Render worker** — deterministic FFmpeg `filter_complex` → `1080×1920` H.264/AAC MP4 + hook/body/CTA keyframe JPEGs
- **Critic worker** — multimodal VLM scores keyframes; fails trigger **self-healing retry** up to `MAX_VERSIONS` (or `max_versions_override`)
- **Kafka (KRaft)** topics: `ad.job.requested` → `ad.edl.generated` → `ad.render.ready` (+ `ad.job.dlq`)
- **Docker Compose** stack: Postgres 16, Kafka, FastAPI gateway, planner / render / critic workers

### Assets & catalog
- Shared asset catalog (seed clips + user uploads)
- Optional `asset_ids` per job (none → full catalog; some → **only those**)
- Image/video upload normalized to vertical MP4; silent AAC added when source has no audio
- Asset metadata: tone, tags, description (used by planner)

### Studio UI (`http://localhost:8000`)
- **Home** — product brief + benchmarks JSON + asset picker / upload (required product-info validation)
- **Output & Refine** — auto-select latest job, video preview, audit trail, EDL, product brief panel
- **User feedback retry** — text feedback + add/replace assets → another plan→render→critique cycle
- **Asset Catalog** — browse/upload shared clips

### Google Ads publish
- OAuth connect (no developer token — sunset 2026-09-09)
- On `COMPLETED` jobs: upload selected MP4 via Ads `YouTubeVideoUpload` → create `YoutubeVideoAsset` in the asset library

### Ops & quality
- Mock LLM mode for zero-key end-to-end runs
- Circuit breaker / quality warning when max versions exhausted
- Unit tests for EDL validation & FFmpeg filtergraph builder

---

## Architecture (HLD)

```text
UI / POST /jobs  →  Postgres + Kafka ad.job.requested
                 →  Planner  → EDL JSON + ad.edl.generated
                 →  Render   → MP4/keyframes + ad.render.ready
                 →  Critic   → score / CRITIQUE_RETRY or COMPLETED
UI feedback      →  CRITIQUE_RETRY (same job, next version)
UI publish       →  Google Ads YouTube upload + video asset
```

**Why this shape:** LLM/VLM work is I/O-bound; FFmpeg is CPU-bound — separate Kafka consumer groups isolate them. The EDL JSON is the contract between stochastic planning and deterministic render (replayable, unit-testable). Shared volume storage keeps Compose simple; `StorageBackend` can swap to S3 later without worker rewrites.

Full HLD, Kafka vs Celery trade-offs, and sample I/O:  
→ [`docs/01_HLD_AND_KAFKA_TRADE_OFFS.md`](docs/01_HLD_AND_KAFKA_TRADE_OFFS.md)

### Low-level design (LLD)

| Doc | Worker | Focus |
|-----|--------|--------|
| [`docs/02_LLD_PLANNER_WORKER.md`](docs/02_LLD_PLANNER_WORKER.md) | Planner | Context assembly, structured LLM EDL, validation guardrails |
| [`docs/03_LLD_RENDER_WORKER.md`](docs/03_LLD_RENDER_WORKER.md) | Render | FFmpeg filtergraph, concat, keyframes, loudnorm |
| [`docs/04_LLD_CRITIC_WORKER.md`](docs/04_LLD_CRITIC_WORKER.md) | Critic | VLM scoring, pass threshold, retry / complete |

---

## Quickstart (Local Docker Compose)

1. **Configure Environment**
   ```bash
   cp .env.example .env
   # Leave LLM_PROVIDER=mock for an instant zero-key test run,
   # or set LLM_PROVIDER=gemini and GEMINI_API_KEY=your_key for live AI calls.
   ```

2. **Start Infrastructure & Workers**
   ```bash
   docker compose up --build -d
   ```

3. **Generate Seed Clips & Seed Database**
   ```bash
   docker compose exec api python scripts/init_seed_assets.py
   ```

4. **Open the UI or run the CLI demo**
   - UI: http://localhost:8000/  
   - API docs: http://localhost:8000/docs  
   ```bash
   bash scripts/run_demo.sh
   ```
   Once `status == COMPLETED`, open `http://localhost:8000/media/renders/<job_id>/v1.mp4` (or later `vN.mp4`).

---

## Repo Structure

```text
├── AGENTS.md                        # Context & roadmap for local AI coding agents
├── docker-compose.yml               # Postgres 16 + Kafka (KRaft) + FastAPI + 3 workers
├── Dockerfile                       # Python 3.11 + FFmpeg + DejaVu fonts
├── docs/
│   ├── demo.mp4                     # Screen-recording UI demo
│   ├── 01_HLD_AND_KAFKA_TRADE_OFFS.md
│   ├── 02_LLD_PLANNER_WORKER.md
│   ├── 03_LLD_RENDER_WORKER.md
│   └── 04_LLD_CRITIC_WORKER.md
├── scripts/
│   ├── init_seed_assets.py          # Synthetic 1080x1920 seed clips + DB rows
│   ├── sample_request.json          # Sample brief + benchmarks
│   └── run_demo.sh                  # End-to-end POST + poll
├── app/
│   ├── main.py                      # FastAPI gateway + UI + Google Ads OAuth/publish
│   ├── config.py                    # Settings, Kafka topics, thresholds
│   ├── db.py                        # SQLAlchemy models
│   ├── kafka_client.py              # Producer/consumer + DLQ
│   ├── assets_service.py            # Upload normalize + catalog resolve
│   ├── google_ads_publish.py        # OAuth + YouTubeVideoUpload + asset mutate
│   ├── static/index.html            # Remixer Studio UI
│   ├── schemas/                     # API / EDL / Critique contracts
│   └── workers/
│       ├── planner/                 # LLM → structured EDL
│       ├── render/                  # FFmpeg → MP4 + keyframes
│       └── critic/                  # VLM critique → complete or retry
└── tests/
    └── test_pipeline_units.py
```

## Running Unit Tests Locally

```bash
pytest tests/
```
