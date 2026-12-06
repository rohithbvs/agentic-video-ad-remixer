# UI feedback + asset-aware retry

## Goal

After a job shows output (COMPLETED / FAILED / quality warning), the user can submit **text feedback** and optionally **upload assets** that either **add** to the job’s asset set or **replace** a chosen existing job asset, then kick off another plan → render → critique cycle on the **same job**.

## Flow

1. UI → API: `POST /jobs/{id}/feedback`
2. API: ingest uploads, update `asset_ids`, set user feedback on latest variant
3. API: status = `CRITIQUE_RETRY`
4. API → Kafka: `ad.job.requested`
5. Planner: plan next version with feedback + asset catalog
6. Render: produce MP4 + keyframes
7. Critic: score; may COMPLETE or auto-retry within limits

## Current hooks reused

- Planner already injects `previous_edl` + `critic_feedback` into Gemini (`app/workers/planner/llm_client.py`, `app/workers/planner/service.py`)
- Planner only claims jobs in `PENDING` / `CRITIQUE_RETRY`
- Job asset scope lives in `jobs.request_payload.asset_ids` (null = full catalog)
- Shared catalog ingest already exists (`POST /assets`, `app/assets_service.py`)

## API

Add multipart endpoint **`POST /jobs/{job_id}/feedback`** in `app/main.py`.

### Form fields

- `feedback` (text, required, min length ~3)
- `files` (optional list of uploads)
- `upload_dominant_tone`, `upload_visual_tags`, `upload_description` (same as existing upload metadata)
- `asset_ops` JSON array, one entry per uploaded file (aligned by index), each:
  - `{ "op": "add" }`
  - or `{ "op": "replace", "replace_asset_id": "<existing_job_asset_id>" }`

### Behavior

1. Only allow when job status is `COMPLETED` or `FAILED` (not mid-pipeline).
2. Ingest each file into the **shared** catalog (existing `ingest_upload`).
3. Update `request_payload.asset_ids`:
   - If currently `null` (full catalog), snapshot the job’s previously resolved `assets_used` IDs first, then apply ops so replace/add is well-defined.
   - `add` → append new `asset_id`
   - `replace` → swap `replace_asset_id` with the new id in the list (error if unknown)
4. Store user feedback on the **latest variant’s** `critic_feedback` (tag as `USER FEEDBACK: ...`) so planner’s existing `critic_feedback` path picks it up without a new DB column.
5. Clear `selected_version` / `quality_warning` as needed; set status `CRITIQUE_RETRY`; publish `ad.job.requested`.
6. Return updated job status payload.

## Planner / version limit

- Keep same job; next version = max(existing) + 1
- Automatic VLM retries still respect `MAX_VERSIONS`
- User-initiated feedback: each feedback submit sets `request_payload["max_versions_override"] = current_variant_count + 1` (allows exactly one more version per feedback submit)
- Critic compares against override if present, else `settings.max_versions`

## Planner feedback text

- Write user text into latest variant `critic_feedback` as: `USER FEEDBACK: <text>`
- Planner already passes `critic_feedback` + `previous_edl` into Gemini

## UI (`app/static/index.html`)

In job tracker, when status is `COMPLETED` or `FAILED`:

- Textarea for user feedback
- File input + metadata (tone / tags / description)
- Per-file control: **Add as new** vs **Replace existing** (dropdown of current `assets_used` / EDL asset_ids)
- Submit → `POST /jobs/{id}/feedback`, then resume polling

## Assumptions

1. Same job continues (new version), not a brand-new job
2. Replace = remap the job’s asset list to a **new** catalog id (do not overwrite the old file in place)
3. Each user feedback submit allows **one** more version past the automatic `MAX_VERSIONS` cap

## Out of scope

- Editing product brief / benchmarks on retry
- Overwriting media bytes of an existing `asset_id` in-place
- Multi-step version branching / forking a new job

## Verification

- Complete a job, submit text-only feedback → new version planned with that feedback visible in `critic_feedback` / planner prompt path
- Feedback with add upload → new asset appears in job `assets_used` and catalog
- Feedback with replace of e.g. `clip_skin_closeup` → that id removed from job `asset_ids`, new id present; planner catalog reflects swap
- Automatic critic retries still stop at `MAX_VERSIONS` unless user feedback raised override

## Implementation todos

1. Add `POST /jobs/{id}/feedback` multipart: text, uploads, add/replace ops, update payload + `CRITIQUE_RETRY`
2. Per-feedback `max_versions_override` so user retries can create one more version
3. Ensure planner uses updated `asset_ids` + USER `critic_feedback` / previous EDL
4. Job tracker feedback panel: text, upload, add vs replace, poll after submit
