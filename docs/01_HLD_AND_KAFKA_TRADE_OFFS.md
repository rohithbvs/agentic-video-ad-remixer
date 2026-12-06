# High-Level Design (HLD), Trade-Offs & System Walkthrough

## 1. End-to-End Architecture Diagram (Kafka KRaft + Shared Volume)

```text
┌───────────────┐   POST /jobs (idempotency_key)   ┌──────────────────────────┐
│  Client / UI  │ ───────────────────────────────► │     FastAPI Gateway      │
│               │ ◄─────────────────────────────── │  (Validation & Polling)  │
└───────────────┘   202 Accepted { job_id, state } └────────────┬─────────────┘
                                                                │ Produces event
                                                                ▼
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                          Apache Kafka (Single-Node KRaft)                           │
│  Topics (4 partitions each, partitioned by job_id):                                 │
│   1. ad.job.requested  ──► [Planner Consumer Group]                                 │
│   2. ad.edl.generated  ──► [Render Consumer Group] & [Future Analytics Consumer]    │
│   3. ad.render.ready   ──► [VLM Critic Consumer Group]                              │
│   4. ad.job.dlq        ──► [Dead-Letter Queue after exhausted retries]              │
└──────────────┬───────────────────────────┬───────────────────────────┬──────────────┘
               │                           │                           │
               ▼                           ▼                           ▼
   ┌───────────────────────┐   ┌───────────────────────┐   ┌───────────────────────┐
   │   Planner Worker      │   │    Render Worker      │   │    Critic Worker      │
   │ (LLM -> JSON EDL)     │   │ (FFmpeg -> MP4 + JPG) │   │ (VLM Keyframe Check)  │
   └───────────┬───────────┘   └───────────┬───────────┘   └───────────┬───────────┘
               └───────────────────────────┼───────────────────────────┘
                                           ▼
                         ┌───────────────────────────────────┐
                         │  PostgreSQL 16 + Shared Volume    │
                         │  • jobs, assets, variants tables  │
                         │  • /data/media/renders & frames   │
                         └───────────────────────────────────┘
```

## 2. Key Architectural Decisions & Interview Talking Points

### Why Split Planning, Rendering, and Critiquing?
- **Workload Isolation:** LLM/VLM calls are **I/O-bound** (high concurrency, rate-limit sensitive), whereas FFmpeg video rendering is **CPU/memory-bound** (low concurrency). Separating consumer groups prevents heavy video encodes from starving fast planning calls.
- **JSON Edit Decision List (EDL) as Contract:** Decouples stochastic LLM output from deterministic video execution. Failed renders can be replayed identically without spending LLM tokens, and FFmpeg filtergraphs can be unit-tested with static JSON fixtures.

### Kafka vs. Redis (Celery) Trade-offs for Video Pipelines
| Dimension | Redis + Celery | Apache Kafka (Chosen) |
| :--- | :--- | :--- |
| **Core Model** | Destructive work queue | Durable, replayable commit log |
| **Long Renders** | Visibility timeout expiry causes silent duplicate renders | Safe when `max.poll.interval.ms` > max render duration + manual offset commits |
| **Event Fan-Out** | Single consumer receives task | Multiple independent consumer groups (e.g., VLM Critic + Token/Cost Analytics) can read `ad.render.ready` without pipeline changes |
| **Retries / DLQ** | Built-in task decorator | Explicit retry counter + `ad.job.dlq` routing |

### Shared Local Volume vs. MinIO (S3)
- For single-host Docker Compose velocity, all containers mount `./data/media` via `LocalStorage` (`app/storage.py`).
- Because `LocalStorage` adheres to the `StorageBackend` protocol (storing relative object keys like `renders/{job_id}/v1.mp4` in Postgres), swapping to `S3Storage` (`boto3`) for multi-node horizontal scaling requires **zero** changes in worker business logic.

---

## 3. Sample Input & Output Walkthrough

### Sample Request (`POST /jobs`)
```json
{
  "idempotency_key": "campaign_hydraglow_variant_01",
  "product_brief": {
    "brand": "HydraGlow",
    "product": "Electrolyte Hydration Stick",
    "target_audience": "Busy remote workers & morning runners",
    "value_prop": "Zero sugar, 3x electrolytes, fixes 3 PM brain fog in 10 minutes",
    "cta": "Get 20% Off Starter Pack"
  },
  "winning_ad_benchmarks": [
    {
      "ad_id": "ad_104",
      "hook_text": "Still drinking 3 coffees before noon?",
      "thumbstop_rate": 0.42,
      "ctr": 0.028,
      "roas": 3.4
    },
    {
      "ad_id": "ad_209",
      "hook_text": "Why you crash at 3 PM every single day",
      "thumbstop_rate": 0.38,
      "ctr": 0.024,
      "roas": 3.1
    }
  ]
}
```

### Sample Response (`GET /jobs/{job_id}`)
Returns `status: "COMPLETED"`, the winning variant URL (`/media/renders/{job_id}/v2.mp4`), the exact JSON EDL used, and an `audit_trail` showing how Version 1 scored `0.62` due to low hook contrast and Version 2 self-healed to `0.91` by enabling `bg_pill=true`.

---

## 4. Known MVP Limitations & Production Roadmap
1. **Standardized Seed Assets Only:** Assumes `1080x1920`, `30fps`, `H.264/AAC`. *Production Fix:* Add an upfront Transcoding/Ingestion worker (`ffprobe` + scale/pad + silent audio injection + `pgvector` scene indexing).
2. **Fixed Timestamps vs. Voiceover Pacing:** Trims by timestamp rather than spoken TTS cadence. *Production Fix:* Generate ElevenLabs TTS with word-level timestamps first and lock segment durations to audio beats.
3. **Static Keyframe Critique:** Sampling 3 JPEGs misses temporal jump-cuts or audio pops. *Production Fix:* Send low-bitrate proxy MP4s to native video multimodal models for final high-budget sign-off.
4. **Static Benchmark Payload:** Winning ad metrics are passed in the API call rather than continuously synced from Meta/TikTok Ads APIs with attribution-window awareness.
