# Clipzy AI V2 roadmap

This roadmap records the supplied V2 implementation brief and its Phase 0 inventory. The brief references a separate master specification that was unavailable in this session. Reconcile that specification here before treating the inventory as exhaustive. The existing Compare roadmap remains in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

## Phase 0 architecture and audit scope

| Area | Existing implementation |
| --- | --- |
| Frontend | Vanilla HTML, CSS, and JavaScript in `static/`. The existing SPA serves Overview, Create Clips, Compare, Generated Clips, YouTube Studio, and Settings. |
| Backend | FastAPI in `clipper/web.py`, with a separate Studio router and CLI. Local Create Clips and Compare have independent job state, status, cancellation, and MP4 endpoints. The Vercel container adds streamed progress and optional Blob copies. |
| Persistence | Generated web media and analysis are session-local. Studio retains MP4s with draft/context/digest records in SQLite, with upload tracking in the same local library. OAuth and resumable upload URLs use macOS Keychain. Meme reuse history uses local JSON. |
| Processing | FFmpeg/FFprobe and OpenCV handle ingest, proxies, detection, rendering, and validation. MLX Whisper and faster-whisper support local transcription. Pillow renders captions. Compare has its own matcher, layouts, and synchronization. Gemini, meme providers, and Blob are optional integrations. |

## Feature inventory and gates

Here, **WORKING** means implemented with existing evidence. See [TEST_REPORT.md](TEST_REPORT.md) for test provenance, current execution, and external limits. **PARTIALLY IMPLEMENTED** means a reusable path exists but leaves part of the requested capability open.

### Phase 0 — Audit and recovery

Audit the current application, classify every supplied feature, run the baseline suite, generate and inspect playable MP4s, and preserve a recoverable Git revision. Prioritize the gaps below without rebuilding existing functionality.

### Phase 1 — Intelligent clipping

| Feature | Status | Existing behavior or gap |
| --- | --- | --- |
| Smart Auto | WORKING | The named default in Create Clips preserves the original ranked highlight, quantity, and duration behavior. |
| Viral Moments | WORKING | The opt-in mode prioritizes strong measured audio, speech, visual, or replay cues. Spectral flatness alone cannot qualify a silent moment. Audience performance is unverified. |
| Theme-Based Clipping | WORKING | Groups distinct speech excerpts around shared transcript terms and stitches them in source order. Controlled labels verify selection. Recognition quality depends on the local transcript. |
| Story Mode | WORKING | Selects nearby chronological speech beats with a measured highlight in a middle beat. Clips with insufficient setup, payoff, or evidence are skipped. |
| Audio and visual highlight detection | WORKING | Full local analysis combines audio changes, local speech cues, visual motion, cuts, and dark-frame penalties. Replay analysis has a separate audio/heatmap-first path. |
| Silent visual highlight ranking | WORKING | A controlled silent source with motion from 24–30 s produced an anchor at 28 s and an export containing the complete event. Accuracy on real silent gameplay remains unverified. |
| Duplicate moment prevention | PARTIALLY IMPLEMENTED | Original modes keep source-time overlap protection. Theme-Based and Story Mode reject exact and near-duplicate transcript excerpts. Viral Moments rejects matching moving proxy sequences where full visual analysis is available. Visually altered repeats, long audio-only YouTube analysis, and real-footage accuracy remain unverified. |

Retain the Phase 0 silent-event and standard-workflow evidence as regression baselines. Reuse the selector, transcript timestamps, and renderer for targeted improvements. The Phase 1 implementation gate uses original local synthetic fixtures, as authorized by the user. Cover English, Hindi, and Hinglish speech, related topics separated in time, speech pauses and audio excitement, gameplay-like motion and scene changes, silent visual events, simulated facecam, and duplicate and unrelated moments. Exercise all four modes through the normal generation path and measure selected segments, duration, and MP4 decode. Real-world quality validation remains pending suitable recordings and rights confirmation.

### Phase 2 — Advanced editing

| Feature | Status | Existing behavior or gap |
| --- | --- | --- |
| Independent advanced editing and disabled-effect controls | WORKING | Create and Compare already have default-off controls and local-only operation. Retest both states as editing paths change. |
| Word-level cutting and smart hooks | PARTIALLY IMPLEMENTED | Opt-in Create Clips controls refine source boundaries and start on evidenced spoken hooks without changing the clip duration or moving a protected highlight out of view. General internal word removal remains outside this implementation. |
| Hindi and Roman Hinglish | WORKING | Local transcription and transliteration exist. Verify Hindi audio, Roman output, and gaming-term preservation with approved samples. |
| Dynamic facecam | PARTIALLY IMPLEMENTED | Advanced Smart Reframing can follow one confident switch between two distinct corner positions. Continuous corner movement and ambiguous layouts still use existing framing behavior. |
| Contextual memes, smart zoom, and audio processing | WORKING | Shared local effects, optional provider ranking, duration-scaled budgets, zooms, and audio processing exist. Disabled effects must skip execution. Live licensed provider behavior is **UNVERIFIED**. |

### Phase 3 — Automatic quality review

| Feature | Status | Existing behavior or gap |
| --- | --- | --- |
| FFmpeg/FFprobe validation and audio checks | WORKING | Create Clips and Compare measure delivered streams, full decode, low-audio intervals, and digital sample peak. |
| Black frames, caption timing, and contact sheets | WORKING | Reports include detected black intervals and ordering, overlap, and bounds of planned caption cues. A private contact sheet samples six frames. Burned caption placement and text recognition remain manual checks. |
| Bounded repair and quality reports | WORKING | Compatible delivery-format defects get one local corrective encode. A verified candidate replaces the original atomically. Content defects are reported for review. |

Validate at least five fixtures spanning valid and intentional defects, and record measured results for every fixture.

### Phase 4 — Channel management

| Feature | Status | Existing behavior or gap |
| --- | --- | --- |
| Secure OAuth and channel selection | WORKING | Existing Desktop OAuth and macOS Keychain support multiple channel authorizations. Explicit switching invalidates old upload approvals. Live Google consent remains unverified. |
| Multiple accounts and independent channel profiles | WORKING | Saved credentials and watermarks are channel-specific. Existing upload sessions and history stay bound to their reviewed destination. Two-account isolation was verified with test transport. |
| Channel-specific watermark and branding preview | WORKING | Preview saved static PNGs in the active profile and opt in to compositing on either export flow. Actual decoded fixture exports and browser preview were checked. |

Pass account isolation tests and watermark render checks. Live authorization is **BLOCKED** without account participation. Actual uploads always require explicit review and approval. Verify official YouTube quota costs and restrictions before changes, protect upload capacity, and preserve the Studio manual fallback.

### Phase 5 — Trend Radar

**WORKING** (`clipper/trends.py`, `clipper/v2_web.py`, `/trends` view) — retrieves permitted public RSS/JSON feeds (Google Trends Daily RSS, Google News Topic RSS, IGN Games RSS, Hacker News official Firebase API) across gaming, GTA, movies, news, memes, and custom queries. Persists historical snapshots and source health in SQLite (`.work/v2_studio.db`), enforces 15-minute caching + error cooldowns + daily request quotas, discloses `live` / `cached` / `estimated` provenance and explicit `score_inputs`, and generates `"What Should I Post Today?"` recommendations tailored to the active channel.

### Phase 6 — Planner and analytics

**WORKING** (`clipper/planner.py`, `clipper/v2_web.py`, `/planner` view) — provides channel-scoped content scheduling (`idea`, `planned`, `ready`, `uploaded`), daily/weekly posting limit warnings, due local reminders, `.ics` calendar export, and channel-scoped Analytics combining local Studio telemetry (`retained_drafts_count`, `channel_uploads_completed`) with official YouTube Data API v3 stats when authorized. Explicitly marks `watch_time_hours`, `ctr_and_impressions`, and `audience_retention_curve` as unavailable unless `yt-analytics.readonly` scope is granted. Live YouTube API stats require user OAuth authorization.

### Phase 7 — Long highlight videos

**WORKING** (`clipper/long_highlight.py`, `clipper/v2_web.py`, Create Clips UI card) — optional horizontal `16:9` (`1920x1080` / `1280x720`) compilation ordering top highlights chronologically with remapped captions, optional channel watermark, embedded `FFMETADATA1` MP4 chapters, copyable YouTube chapter timestamps, and automatic `quality_review.py` verification.

### Phase 8 — Optional Instagram

**PARTIALLY IMPLEMENTED** (`clipper/instagram.py`, `clipper/v2_web.py`, Studio card) — optional loopback-protected Meta Graph API integration storing credentials in macOS Keychain, enforcing Business/Creator account eligibility, rights/eligibility approval gates, and public HTTPS `video_url` requirements while keeping manual MP4 download and Reels caption copy always available. Live Meta publish remains **BLOCKED / UNVERIFIED** without a user Meta Business/Creator token and public `video_url`.

## Existing issues and priorities

1. **FIXED for literal false values in cloud detection** — `_env_flag` in `clipper/config.py` and `clipper/cloud_blob.py` now parses `"0"`, `"false"`, `"no"`, `"off"`, and `""` as `False`.
2. **FIXED for cloud Compare upload limit** — `static/compare.js` checks combined `sizeA + sizeB > 4 * 1024 * 1024` matching the UI error message.
3. **REMAINING real-footage limits** — Real GTA V/GTA VI recordings, live YouTube OAuth consent, YouTube Analytics API (`yt-analytics.readonly`), and live Meta Business API publish remain outside offline test automation until user accounts/footage are supplied.

## Final acceptance

Preserve working Create Clips, Compare, and Studio. Deliver playable MP4s, intelligent clipping, optional advanced editing, measured technical review, evidence-based trends, secure channel isolation, optional branding, and manual review before publishing. Keep local files usable without premium subscriptions and avoid required paid services.

## Final audit against available requirements

The original 22-section master specification was unavailable. This audit used the saved phased brief and the explicitly requested gaps. It does not establish section-by-section compliance with the separate master.

| Area | Current evidence and remaining verification |
| --- | --- |
| Phase 1 clipping | All four modes are connected to live local generation and playable MP4s. Duplicate checks cover transcript excerpts and repeated motion proxies. Real gameplay, altered re-uploads and long audio-only YouTube cases remain unverified. |
| Phase 2 editing | Speech-boundary and hook controls, switching facecam framing and local captions have controlled render evidence. Hindi/Hinglish now prefer the installed MLX Small model when eligible and correct missing word-end offsets in both paths. Real recognition quality and continuous tracking remain unverified. |
| Phase 3 quality | Local Create and Compare cards report measured checks, with private contact sheets and one bounded format repair. Planned cue timing is checked. OCR and cloud performance remain unverified. |
| Phase 4 profiles and branding | Channel-isolated PNG placement, width, opacity, preview and removal are wired through the existing export paths. Real account selection and revocation require user authorization. |
| Phase 5 trends and recommendations | Existing public feeds and independent scores remain. The direct YouTube research panel uses the regional popularity chart or recent topic search through YouTube Data API v3. It keeps raw results separate from Clipzy scores, with local request caps and cache labels. A restricted server-side key or connected account is needed for live YouTube results. |
| Phase 6 planner and analytics | The existing local planner remains. Authorized Data API totals and recent-video values are displayed as returned, scoped to the selected verified channel. Missing values remain unavailable. Recommendations use local planning and independently scored feeds. Watch-time and retention reports still require a separate authorized Analytics API implementation. |
| Phase 7 long highlights | The existing horizontal MP4 and chapter workflow remains. The common watermark renderer also applies saved placement preferences to long highlights. |
| Phase 8 Instagram | The existing provider contract remains covered by mocks. Account eligibility and provider-side publishing remain unverified and require authorization and explicit user initiation. |

Official references for the direct integration: [YouTube search](https://developers.google.com/youtube/data/reference/rest/v3/search/list) · [YouTube charts](https://developers.google.com/youtube/data/reference/rest/v3/videos/list) · [Quota calculator](https://developers.google.com/youtube/data/determine_quota_cost) · [YouTube Developer Policies](https://developers.google.com/youtube/terms/developer-policies).

## Cloud migration audit (2026-12-04)

The existing Vercel container serves the dashboard and executes FFmpeg and Faster Whisper during the request. Create and Compare keep process-global job state, with session-local media and optional Blob copies. The dashboard currently has no cloud application login or job ownership boundary. Studio persists draft and upload history locally and authorizes providers with loopback-only routes and Keychain. Trend Radar already reports source links and provenance, and its YouTube Data API panel has a credential gate. The existing authorized upload and provider-denial messages remain available.

| Candidate | Documented limits and decision |
| --- | --- |
| Vercel | Retain the dashboard. Function request and execution ceilings make this a poor path for long input uploads and detached renders. [Function limits](https://vercel.com/docs/functions/limitations) |
| Render and Koyeb | Free instances cover web services with sleep or scale-to-zero. Dedicated workers require a different plan. Validate browser-closed execution before considering either for processing. [Render Free](https://render.com/docs/free) · [Koyeb instances](https://www.koyeb.com/docs/reference/instances) |
| Hugging Face Spaces | CPU Basic usage has no hourly fee, while new Docker and Gradio compute Spaces require a subscription under the current documented terms. [Spaces documentation](https://huggingface.co/docs/hub/en/spaces-overview) |
| Google Cloud | Free Tier requires a Cloud Billing account. Excluded under the current billing constraint. [Google Cloud Free Program](https://docs.cloud.google.com/free/docs/free-cloud-features) |
| Supabase | Free Postgres and private storage are suitable for a small pilot within 500 MB database, 1 GB storage and 50 MB per file. Projects can pause after a week of inactivity. Long inputs need another storage path. [Pricing](https://supabase.com/pricing) · [File limits](https://supabase.com/docs/guides/storage/uploads/file-limits) |
| OCI Always Free | The leading worker pilot candidate has an ARM allocation of 2 OCPUs and 12 GB and 200 GB combined boot/block storage. Most signups need a credit card, capacity depends on the home region and idle instances can be reclaimed. No tenancy, runtime benchmark or sustained zero-cost availability was verified. [Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) · [Signup requirements](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm) |

Next milestone is an authenticated, isolated worker pilot on verified free compute. Use private direct MP4 ingestion and output, persist job ownership and state, claim jobs atomically, limit CPU concurrency, recover expired leases, and expire inputs and outputs. Run both existing pipelines through that path before switching dashboard traffic. Add cloud Web OAuth only after application identity, encrypted credential storage and an exact HTTPS callback are in place. Keep private YouTube visibility and manual publishing approval. [Google Web OAuth](https://developers.google.com/identity/protocols/oauth2/web-server)
