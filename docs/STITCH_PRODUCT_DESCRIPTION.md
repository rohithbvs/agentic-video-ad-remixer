# Product description for Stitch — Remixer Studio

Use this brief in Stitch to generate UI for the product.

---

## Product name
**Remixer Studio**

## One-liner
An agentic creative studio that turns a product brief and clip library into a vertical video ad — planned by AI, rendered with FFmpeg, and refined through visual critique and human feedback.

## What it is
Remixer Studio is a web app for performance marketers and creative strategists. Users submit a brand brief and optional winning-ad benchmarks, choose or upload vertical video/image assets, and get back a stitched 9:16 MP4 with hook → body → CTA structure. Behind the scenes an event-driven pipeline (planner LLM → renderer → multimodal critic) iterates until quality passes or the user steps in with feedback.

## Who it’s for
- Performance marketing teams
- Creative strategists / growth marketers
- Agencies producing short-form ads for TikTok, Reels, Shorts

## Core user jobs
1. Submit a remix job from a product brief
2. Browse and manage a shared asset catalog (seed clips + uploads)
3. Optionally limit a job to selected assets, or upload new clips with metadata
4. Track live job status through planning, rendering, and critique
5. Preview the winning cut, audit trail, scores, and edit decision list (EDL)
6. (Planned) Give text feedback and retry with add/replace assets

## Key screens / surfaces to design

### 1. Home / Studio dashboard
- Strong product brand: “Remixer Studio”
- System health chip (API status + LLM provider)
- Two-column primary workspace: **New job** | **Job tracker**
- Full-width **Shared asset catalog** below

### 2. New remix job form
Fields:
- Idempotency key
- Brand, product, target audience, value prop, CTA
- Winning ad benchmarks (structured list or JSON for power users)
- Optional asset picker (multi-select from catalog)
- Optional file upload with metadata: tone (bright/dark), tags, description
- Actions: Submit job, Load sample brief, Clear asset selection

Empty-state hint: if no assets are selected, the job uses the full shared catalog.

### 3. Job tracker
- Job ID lookup + recent jobs list
- Live status pill: PENDING → PLANNING → RENDERING → CRITIQUING → COMPLETED / FAILED / CRITIQUE_RETRY
- Meta: attempts, quality warning, error message
- Assets used chips (full catalog vs selected subset)
- Vertical video preview (9:16)
- Selected EDL JSON / strategy rationale
- Audit trail cards per version: score, pass/fail, feedback, link to MP4

### 4. Shared asset catalog
- Grid of vertical thumbnails / hover-play clips
- Per asset: id, duration, tone, tags, description
- Upload panel: optional asset id, tone, tags, description, file picker
- Images are converted to short vertical MP4s; videos normalized to 1080×1920

### 5. Feedback & retry (planned)
When a job is COMPLETED or FAILED:
- Text feedback box
- Optional new asset uploads
- Per file: Add as new **or** Replace an existing job asset
- Submit retry → same job continues with a new version

## Visual / UX direction for Stitch
- Dark studio aesthetic (deep charcoal greens), not purple SaaS gradients
- Display font for brand/headings; clean sans for forms
- Accent: sharp lime/chartreuse on dark
- Vertical video is a first-class visual element (phone-frame / 9:16 previews)
- Dense but calm operator UI — one composition for the first screen: brand + health + job form + tracker peek
- Avoid generic dashboard chrome, floating badge clutter, and multi-stat hero strips

## Sample content (for mockups)
**Brand:** HydraGlow  
**Product:** Electrolyte Hydration Stick  
**CTA:** Get 20% Off Starter Pack →  
**Assets examples:** clip_tired_desk, clip_pour_water, clip_product_pack, clip_skin_closeup, clip_serum_dropper  
**Statuses to show:** COMPLETED with quality warning; audit v1 score 0.40 → v2 score 0.67  

## Technical context (do not over-emphasize in UI chrome)
- FastAPI gateway + Kafka workers + Postgres + local media
- Planner uses Gemini with asset metadata + JPEG previews
- Critic scores rendered keyframes; pass threshold 0.75
- Output: vertical 1080×1920 MP4

## Success criteria for the UI
A user can go from blank brief → submit → watch status → play the ad → understand which clips and scores produced it, without leaving the page or opening Swagger.
