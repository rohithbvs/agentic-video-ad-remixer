# Agentic Video Ad Remixer

An event-driven backend pipeline tailored for **AI Creative Strategy & Automated Ad Video Editing** (built around GetCrux's core problem space). Given a product brief and historical winning ad metrics, the pipeline plans a new video ad variant via structured LLMs, deterministically renders a vertical `1080x1920` MP4 via FFmpeg, and runs a self-healing multimodal VLM critique loop over Apache Kafka.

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

3. **Generate Standardized Seed Clips & Seed Database**
   Generates 4 real `1080x1920` `30fps` `H.264/AAC` synthetic test clips via FFmpeg and registers them in PostgreSQL:
   ```bash
   docker compose exec api python scripts/init_seed_assets.py
   ```

4. **Submit a Sample Remix Job**
   ```bash
   bash scripts/run_demo.sh
   ```
   Once `status == COMPLETED`, open `http://localhost:8000/media/renders/<job_id>/v1.mp4` (or `v2.mp4` if self-healed) in your browser!

## Repo Structure

```text
├── AGENTS.md                        # Context & roadmap for local AI coding agents (Claude Code / Cursor)
├── docker-compose.yml               # Postgres 16 + Kafka (KRaft) + FastAPI + 3 Kafka Workers
├── Dockerfile                       # Python 3.11 + FFmpeg + DejaVu Sans Bold fonts
├── docs/                            # Complete Architecture HLD, Worker LLDs & Interview Notes
│   ├── 01_HLD_AND_KAFKA_TRADE_OFFS.md
│   ├── 02_LLD_PLANNER_WORKER.md
│   ├── 03_LLD_RENDER_WORKER.md
│   └── 04_LLD_CRITIC_WORKER.md
├── scripts/
│   ├── init_seed_assets.py          # Creates standardized 1080x1920 30fps MP4 clips + DB rows
│   ├── sample_request.json          # Sample HydraGlow ad brief + historical ROAS/CTR benchmarks
│   └── run_demo.sh                  # End-to-end POST + poll curl script
├── app/
│   ├── main.py                      # FastAPI gateway (idempotent POST /jobs, GET /jobs/{id})
│   ├── config.py                    # Settings, Kafka topics, MAX_VERSIONS circuit breaker
│   ├── db.py                        # SQLAlchemy 2.0 models & atomic CAS state transitions
│   ├── kafka_client.py              # Confluent-Kafka producer/consumer wrapper + DLQ routing
│   ├── storage.py                   # StorageBackend protocol + shared-volume LocalStorage
│   ├── schemas/                     # Pydantic contracts (API, EditDecisionList, CritiqueResult)
│   └── workers/
│       ├── planner/                 # Worker 1: Context -> Structured LLM -> Guardrail Validator
│       ├── render/                  # Worker 2: Pure-Python FFmpeg filter_complex -> MP4 + Keyframes
│       └── critic/                  # Worker 3: Multimodal VLM keyframe check -> Complete or Retry
└── tests/
    └── test_pipeline_units.py       # Unit tests for EDL validation & FFmpeg filtergraph builder
```

## Running Unit Tests Locally
```bash
pytest tests/
```
