# Low-Level Design: Worker 1 — Creative Planner (`app/workers/planner`)

## Responsibility
Consumes `ad.job.requested`, claims the job atomically in PostgreSQL, reasons over historical winning ad hooks + available standardized clips, enforces strict business/timestamp guardrails on the generated `EditDecisionList`, and publishes `ad.edl.generated`.

## Execution Steps
1. **Atomic State Guard (Compare-And-Swap):**
   Executes `UPDATE jobs SET status = 'PLANNING' WHERE job_id = :id AND status IN ('PENDING', 'CRITIQUE_RETRY')`. If 0 rows match, another worker or duplicate delivery already processed it—commit Kafka offset and skip.
2. **Context Assembly:**
   Loads `assets` catalog from Postgres (`asset_id`, `duration_sec`, `visual_tags`, `dominant_tone`). If retrying (`CRITIQUE_RETRY`), fetches the latest `Variant` (`edl_json` + `critic_feedback`) to inject into the repair prompt.
3. **Structured LLM Generation + In-Memory Guardrail Loop:**
   Calls Gemini Structured Outputs (`EditDecisionList` schema). Cross-checks against `validator.py`:
   - Every `asset_id` exists in Postgres `assets`.
   - `0 <= start_sec < end_sec <= asset.duration_sec` and segment length `>= 1.5s`.
   - Total video duration between `6.0s` and `35.0s`.
   - Caption length `<= 45` chars.
   If validation fails, feeds the exact error string back to the LLM (up to 2 self-correction retries) before raising.
4. **Persistence & Event Emit:**
   Inserts `Variant(version=N)`, sets `jobs.status = 'RENDERING'`, publishes `ad.edl.generated`, and commits the Kafka offset.
