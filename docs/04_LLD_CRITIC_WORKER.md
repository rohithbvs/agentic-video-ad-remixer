# Low-Level Design: Worker 3 — Multimodal VLM Critic (`app/workers/critic`)

## Responsibility
Consumes `ad.render.ready`, loads the 3 extracted JPEG keyframes (`hook.jpg`, `body.jpg`, `cta.jpg`), evaluates visual legibility, contrast, and safe-zone compliance via a Multimodal VLM (`CritiqueResult`), and either marks the job `COMPLETED` or triggers a bounded self-healing retry (`CRITIQUE_RETRY`).

## Key Engineering Details
1. **Structured Critique Rubric:**
   Evaluates `LOW_CONTRAST` (e.g., white text on bright background without `bg_pill=True`), `TEXT_OVERFLOW`, `SAFE_ZONE_VIOLATION`, and `VISUAL_MISMATCH`.
2. **Bounded Circuit Breaker (`MAX_VERSIONS = 2`):**
   - If `overall_score >= 0.75` and `passed == True`: Marks `jobs.status = 'COMPLETED'` and selects current version.
   - If `overall_score < 0.75` and `version < MAX_VERSIONS`: Saves `critic_feedback`, updates `jobs.status = 'CRITIQUE_RETRY'`, and publishes back to `ad.job.requested`.
   - If `version >= MAX_VERSIONS` and still `< 0.75`: Halts loop, selects the variant with `MAX(critic_score)` across all attempts, sets `quality_warning = True`, and marks `jobs.status = 'COMPLETED'`.
