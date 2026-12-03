# AI Viral Clipper — Build Progress & Session Recovery

## Current Status
- **Current Phase:** ALL COMPARE PHASES COMPLETE (Phases 0–7 Implemented & Verified)
- **Workspace:** `/Users/av/Codes/Cliper`
- **Virtual Environment:** `/Users/av/Codes/Cliper/.venv` (Python 3.11.18, ARM64)
- **Web Interface:** `http://127.0.0.1:8765`
- **Tracking Docs:** [AGENTS.md](file:///Users/av/Codes/Cliper/AGENTS.md), [IMPLEMENTATION_PLAN.md](file:///Users/av/Codes/Cliper/IMPLEMENTATION_PLAN.md), [TEST_REPORT.md](file:///Users/av/Codes/Cliper/TEST_REPORT.md)

## Compare Engine Rollout Progress
- [x] **Phase 0 — Read-Only Project Audit:** Hardware (`Apple Silicon arm64`, 16 GB RAM, FFmpeg 9.0.2 `h264_videotoolbox`, `mlx-whisper`), codebase reusability audit, Create Clips baseline (`3 passed in 4.49s`), created `AGENTS.md`, `IMPLEMENTATION_PLAN.md`, `TEST_REPORT.md`.
- [x] **Phase 1 — Basic Comparison Renderer (`Top and Bottom`):** Built [clipper/compare_render.py](file:///Users/av/Codes/Cliper/clipper/compare_render.py), verified `1080x1920` and `720x1280` H.264/AAC 30fps MP4s, mixed resolutions/FPS, missing-audio auto-selection, permanent game labels, captions, and frame layout via `ffprobe` + OpenCV (`3 passed in 14.01s`).
- [x] **Phase 2 — Dual Video Analysis, Semantic Matching & Event Sync:** Built [clipper/compare_analyze.py](file:///Users/av/Codes/Cliper/clipper/compare_analyze.py), [clipper/compare_match.py](file:///Users/av/Codes/Cliper/clipper/compare_match.py), and [clipper/compare_pipeline.py](file:///Users/av/Codes/Cliper/clipper/compare_pipeline.py). Held-out synthetic evaluation achieved 100% comparable accept (5/5), 100% unrelated reject (4/4), precision=1.00, recall=1.00, max abrupt anchor sync error `0.008s` (`<= 0.5s` target), and rendered 2 synchronized MP4s (`3 passed in 40.19s`).
- [x] **Phase 3 — Dedicated Compare Dashboard (`/compare`):** Built dedicated `/compare` SPA route, independent `/api/compare/*` endpoints, side-by-side Video A & Video B cards with real metadata probing & local preview, single-source-of-truth quantity/duration + summary, and `All Clips` / `Viral Clips` / `Comparison Clips` gallery filters.
- [x] **Phase 4 — Evidence-Based Gemini Integration & Hinglish/Local Captions:** Built [clipper/compare_ai.py](file:///Users/av/Codes/Cliper/clipper/compare_ai.py) with runtime model verification, structured observable-difference schema, quota/keyless neutral factual fallback, and Hinglish/Hindi/English captions (`7 passed in 17.22s`).
- [x] **Phase 5 — Additional Layouts, Memes, Smart Zooms/Effects & Audio Management:** Validated `before_after`, `side_by_side`, `smart_auto`, `top_bottom`, smooth zooms, anchor callout pill, `low`-default deduplicated memes, SFX + `alimiter` mixing, and `switch` audio mode (`4 passed in 29.07s`).
- [x] **Phase 6 — M2 Memory Optimization & Error Recovery:** Added free-disk guard (`>= 0.5 GB`), deterministic job caching, per-clip checkpoint recovery (`_is_valid_compare_mp4`), bounded 2-attempt CPU fallback retry, caption PNG cleanup, and FFprobe `"Validating output"` stage (`clipper/compare_pipeline.py`).
- [x] **Phase 7 — Complete End-to-End Validation & Final Launch:** Validated full matrix (`1x40s`, `3x30s`, `2x48s`, `Auto x Auto`, insufficient footage, missing audio, checkpoint recovery, Create Clips regression, and live `/compare` dashboard on `http://127.0.0.1:8765/compare`).

## Completed Phases & Verified Features
- **Phase 0 — Audit and Setup**
  - Audited MacBook Air M2 (macOS 27.2.1, arm64, 16 GB RAM, Homebrew Python 3.11.18, FFmpeg 9.0.2).
  - Verified `h264_videotoolbox` hardware encoding (with `libx264` CPU fallback) and detected missing `libass`/`drawtext` in Homebrew FFmpeg 9.0.2, selecting Pillow RGBA PNG + FFmpeg `overlay` for captions.
  - Audited `references/liveclip` (MIT License) and `references/viral-clipper-by-mrbitblox` (no license file; used strictly as architectural reference, zero code copied).
- **Phase 1 — Basic Working MP4 Generator**
  - Local ingestion (`clipper/ingest.py`), audio extraction & chunked transcription (`clipper/transcribe.py` using `mlx-whisper` primary + `faster-whisper` CPU INT8 fallback), multimodal highlight detection (`clipper/analyze.py`), 30–50s sentence-snapped clip selection (`clipper/clips.py`), and vertical MP4 export (`clipper/render.py`).
- **Phase 2 — Captions and Framing**
  - Word-highlighted & phrase-fallback RGBA caption overlays supporting English, Hindi Devanagari (`Kohinoor.ttc`), and Roman Hinglish (`clipper/captions.py`).
  - Stationary facecam detection (`split_cam`), `single_speaker` crop, and `blurred_fit` full-gameplay preservation (`clipper/framing.py`).
- **Phase 3 — Memes, Zooms, Sound Effects, and EDL**
  - Event-synchronized smooth zoom expressions (`scale=...:eval=frame,crop=...`), 5 original reaction meme PNGs (`assets/memes/`), 6 original synthesized SFX WAVs (`assets/sfx/`), speech-ducked audio mixing with `alimiter` & `loudnorm`, and validated internal `edl.json` (`clipper/edl.py`, `clipper/effects.py`, `clipper/assets_gen.py`).
- **Phase 4 — Lightweight Local Web Interface**
  - FastAPI backend bound strictly to `127.0.0.1` (`clipper/web.py`) + accessible vanilla HTML/CSS/JS UI (`static/index.html`) with YouTube URL input, local file browse/upload, real progress status, error alerts, and macOS Finder `Open Output Folder`.
- **Phase 5 — YouTube Replay & Optional Gemini**
  - Validated `yt-dlp` YouTube replay ingestion with live-stream guard and clear local-video fallback error messages (`clipper/ingest.py`).
  - Optional `google-genai` runtime model verification, response caching, and quota/keyless local fallback (`clipper/gemini_assist.py`).
- **Phase 6 — Optimization, Recovery, Launchers**
  - Interrupted-job recovery (skips valid already-rendered MP4+EDL clips), intermediate PNG cleanup, `--low-resource` 720x1280 mode, `install_mac.sh`, `run_mac.sh`, `Start AI Viral Clipper.command`, and `README.md`.
- **Phase 7 — Ephemeral Browser Downloads, Full-Width Dashboard & Custom Controls**
  - Ephemeral session storage (`_SESSION_ROOT`) serving generated MP4s directly over `http://127.0.0.1:8765/api/clips/...` and auto-cleaning on exit/clear.
  - Full-width collapsible sidebar dashboard (`Overview`, `Create Clips`, `Generated Clips`, `Settings`), YouTube URL & drag/drop Upload tabs, backend-enforced clip quantity (1/3/5/10/15/Auto/Custom 1–30) and duration (15s/30s/40s/50s/60s/Auto/Custom 15–90s) controls, 4 caption styles (`gaming`, `bold`, `karaoke`, `minimal`), and 5 editing styles (`auto`, `funny`, `gaming`, `cinematic`, `clean`).
- **Phase 8 — Multi-Source Context-Aware Meme Engine**
  - Independent providers (`VlipsyProvider`, `GiphyProvider`, `KapwingReferenceProvider` original local templates, `LocalMemeProvider`) with strict license checks, API key masking, and offline fallback (`clipper/meme_providers.py`, `clipper/assets_gen.py`).
  - Context analyzer generating English/Hinglish queries from transcripts, gameplay cues, optional OpenCV facecam expression detection, and optional Gemini multimodal expansion (`clipper/meme_context.py`).
  - Usage history deduplication (`.work/meme_history.json`) and multi-factor ranking (`clipper/meme_history.py`, `clipper/meme_ranker.py`).
  - Multi-format MP4 rendering (`overlay` PNG, animated `gif`, `pip` video, `cutaway` full-screen splice with `apply_cutaway_timeline_shifts`, and subtle camera `ShakeEvent`) wired cleanly into `clipper/pipeline.py`, `clipper/render.py`, `clipper/web.py` (`/api/memes/status`, `meme_*` controls), and the web UI.
- **Phase 9 — Clip Quantity & Duration Single-Source-of-Truth Fix + Generation Summary**
  - Fixed CSS `[hidden] { display: none !important; }` cascade bug where `.custom-inline { display: flex }` kept custom inputs visible simultaneously with presets.
  - Hid and disabled inactive custom count (`1–30`) and duration (`15–90s`) inputs whenever a preset or `Auto` is selected; wired single-source-of-truth `resolveGenerationSettings()` + live `#generation-summary-text` indicator and backend `effective_settings` validation + wide `window_pad` for 60–90s YouTube clips.

## Actual Test Results (`pytest tests/ -v`)
- **21 passed in 219.98s** (JS check `node --check static/app.js` + all unit, render, FFprobe, and Web API tests passing):
  - `tests/test_phase0_env.py::test_environment_probe` PASSED
  - `tests/test_phase1_basic.py::test_phase1_basic_mp4_generation` PASSED
  - `tests/test_phase2_captions_framing.py::test_hinglish_and_multilingual_caption_pngs` PASSED
  - `tests/test_phase2_captions_framing.py::test_split_cam_and_blurred_fit_rendering` PASSED
  - `tests/test_phase2_captions_framing.py::test_phase2_burned_in_captions_end_to_end` PASSED
  - `tests/test_phase3_effects_edl.py::test_assets_and_edl_validation` PASSED
  - `tests/test_phase3_effects_edl.py::test_independent_zoom_meme_and_sfx` PASSED
  - `tests/test_phase3_effects_edl.py::test_phase3_complete_edited_mp4_end_to_end` PASSED
  - `tests/test_phase4_web.py::test_phase4_web_ui_and_local_workflow` PASSED
  - `tests/test_phase5_youtube_gemini.py::test_youtube_url_validation_and_live_guard` PASSED
  - `tests/test_phase5_youtube_gemini.py::test_youtube_retrieval_failure_reports_actual_error` PASSED
  - `tests/test_phase5_youtube_gemini.py::test_gemini_unconfigured_and_quota_fallback` PASSED
  - `tests/test_phase5_youtube_gemini.py::test_invalid_input_and_cpu_encoder_fallback` PASSED
  - `tests/test_phase6_recovery_1080p.py::test_phase6_1080p_and_interrupted_recovery` PASSED
  - `tests/test_phase7_ui_and_controls.py::test_tests_1_to_4_quantity_and_duration_controls` PASSED
  - `tests/test_phase8_meme_engine.py::test_context_understanding_and_hinglish_queries` PASSED
  - `tests/test_phase8_meme_engine.py::test_meme_diversity_and_history_deduplication` PASSED
  - `tests/test_phase8_meme_engine.py::test_provider_status_masking_and_fallback` PASSED
  - `tests/test_phase8_meme_engine.py::test_render_cutaway_gif_pip_and_caption_shift` PASSED
  - `tests/test_phase8_meme_engine.py::test_web_meme_endpoints_and_generation` PASSED
  - `tests/test_phase9_quantity_duration_fix.py::test_mandatory_quantity_and_duration_combinations` PASSED

## Generated Test Video Paths (Synthetic Technical Tests)
- Source synthetic video: `/Users/av/Codes/Cliper/tests/output/synthetic_gameplay.mp4`
- Phase 1 (720x1280): `/Users/av/Codes/Cliper/tests/output/phase1_clips/clip_01.mp4`, `clip_02.mp4`
- Phase 2 (captions): `/Users/av/Codes/Cliper/tests/output/phase2_clips/clip_01.mp4`, `clip_02.mp4`
- Phase 3 (full effects): `/Users/av/Codes/Cliper/tests/output/phase3_clips/clip_01.mp4`, `clip_02.mp4`
- Phase 4 (web UI): `/Users/av/Codes/Cliper/tests/output/phase4_clips/clip_01.mp4`, `clip_02.mp4`
- Phase 6 (1080x1920): `/Users/av/Codes/Cliper/tests/output/phase6_1080p_clips/clip_01.mp4`, `clip_02.mp4`
- User-generated clips destination: `~/Movies/AI_Viral_Clips/Project_NNN/` (kept completely clean of test outputs)

## Launch Commands
```bash
cd /Users/av/Codes/Cliper
./run_mac.sh
# or double-click: "Start AI Viral Clipper.command"
```

## Optional Advanced AI Editing upgrade

- Phase 0 complete. Existing entry points, renderers, frontend controls, local providers and test fixtures were audited. The source checkpoint is `.work/recovery/advanced-pre-upgrade.tar.gz`. Create Clips baseline passed (2 tests), and the Compare renderer, matching, and web workflows passed in the ongoing full baseline suite.
- Phase 1 starts from the verified standard workflows.
- Phase 1 complete. Both existing forms send an independent, default-off backend flag. Job-scoped Local Only blocks Gemini and external meme credentials. Internal job records remain in the active session work directory.
- Phase 2 complete. Advanced renders now support timed caption animation, wrapped multilingual captions, more conservative reframing, and optional audio cleanup. Recovered baseline stability by reading RAM through sysconf, using an installed CPU Whisper model when the preferred model is unavailable, and staging uploads outside directories reset at job start.
- Phase 3 complete. Seven backend presets now limit contextual effects. Advanced Create uses existing motion, audio, speech and facecam evidence. Compare uses stricter caps, conservative defaults and the same semantic matcher.
- Phase 4 dashboard integration is complete. Both pages reuse their existing settings with independent gray Off and purple On buttons. Browser checks verified the buttons, preset isolation and side-by-side sidebar logo/toggle spacing. The upgraded instance was launched at `http://127.0.0.1:8766` while the earlier 8765 instance was retained. The latest focused render and route tests passed. See TEST_REPORT.md for the evidence and outstanding limits.
- Follow-up UI placement verified live on Compare. The effective settings summary is the final settings row, below the Advanced AI Editing panel and directly before Generate, with the editor in either state.
- Final verification passed. The full regression run passed 37 tests, the final silent-source smoke test passed separately, and the live browser confirmed the final Compare layout. The recovery snapshot and verification samples are under `.work/`.

## YouTube Studio

- Phase 1 implemented desktop OAuth with PKCE, browser-bound state, channel identification, Keychain storage, refresh and revocation. The pre-change and phase checkpoints are in `.work/recovery/`.
- Phase 2 wired retained MP4 drafts, local English/Hindi/Roman Hinglish templates, editing and regeneration into the shared Create Clips, Compare and Generated Clips gallery cards.
- Phase 3 implemented a server-bound upload confirmation, Google resumable transfer, acknowledged-byte progress, pause/resume, quota and visibility handling, and file/channel duplicate protection.
- Phase 4 completed Studio queue/history, the manual download and metadata-copy fallback, local copy removal, account controls, and setup documentation. The local dashboard was launched and checked with a controlled Create Clips MP4.

## Clipzy AI V2

- V2 Phase 0 audit and recovery checkpoint prepared. GitHub publication runs through the full regression gate. See [ROADMAP.md](ROADMAP.md) for architecture, feature status, gaps, and gates. Earlier Compare, Advanced Editing, and Studio progress remains applicable.
- Recovery point before V2 documentation: Git commit `a0e08268eae2f47d4036cf1b893182d39203001d` and the verified-readable tracked-source archive `.work/recovery/clipzy-v2-phase-0-baseline.tar.gz`.
- Baseline evidence includes decoded Create Clips and Compare exports with Advanced Editing on and off and a known silent visual event selected by the existing Create Clips pipeline.
- Next V2 step: use existing selection, transcript, and render paths to support the four Phase 1 modes, with original synthetic fixtures covering the user-specified languages, topics, gameplay cues, and duplicates. Reconcile the separate master specification when available. Real-world validation remains pending authorized recordings and does not gate synthetic development.

### V2 Phase 1 checkpoint — initial clipping modes

- Phase 0 passed all 50 full-suite tests and Gitleaks on retry, and GitHub verified checkpoint `e232640b3d97216433ef25c55719dd4d48ab1111`.
- Smart Auto preserves the original Create Clips selection behavior. Viral Moments adds an opt-in local evidence ranking while using the existing boundaries, overlap prevention, and renderer. Both modes are wired through the existing UI, API, and CLI.
- Phase 1 remains in progress. Theme-Based needs selection of related speech separated in source time and rendered with remapped timestamps. Story Mode needs evidence-backed chronological beats and duration constraints. Content-level duplicate prevention across disjoint ranges is pending. Keep current source-time overlap prevention.
- Retain silent-motion and multilingual fixtures as gates. For multi-segment work, inspect `SelectedClip`, both Create Clips pipeline paths, and `_render_single_clip`. Verify the segment list, captions, duration, audio, and render recovery against the actual output. Reconcile with the separately referenced master specification when available. Keep real-footage validation pending.

### V2 Phase 1 follow-up — excerpt selection and rendering

- Added Theme-Based and Story Mode to the existing Create Clips form, API, and CLI. Theme-Based uses local shared transcript terms. Story Mode uses chronological speech around a measured middle highlight. Both reject duplicate excerpts and limit the sequence to eight ranges. Sparse evidence produces a selection note or a clear failure.
- The existing renderer receives a bounded joined source and remapped word timings. The original ranges and event provenance remain in the internal EDL. Recovery checks all ranges and the selected anchor. Video memes use picture-in-picture on stitched clips to preserve the excerpts.
- Viral Moments reuses its grayscale analysis proxies to skip matching moving sequences at disjoint source times. Smart Auto keeps its existing selection policy.
- Phase 1 controlled feature coverage includes all four modes. Local English speech recognition was accurate on the test phrase. Hindi and Hinglish produced timestamped words with recognition errors on the installed tiny model, so transcript accuracy remains partially verified. Live YouTube and authorized real-world quality remain unverified. The separately referenced master specification remains unavailable.

### V2 Phase 2 — speech boundaries and facecam switching

- Phase 1 was synced at `ebf8691ab66f66837aab9280f73b71ba1465f376` with all 58 tests passing. All four clipping modes also generated decodable MP4s through the local HTTP app on port 8767 using the original 49 s fixture.
- Create Clips Advanced AI Editing now exposes independent, default-off Word-boundary cuts and Spoken hooks. They use local word timestamps, preserve clip length and anchor context, and skip unsupported changes. The Compare form remains unchanged.
- Advanced Smart Reframing follows a reliable, single detected corner-facecam switch. This uses the existing renderer and remains opt-in through the advanced master switch. Existing audio cleanup, captions, contextual memes, zooms, and preset limits retain their original controls.
- Controlled Phase 2 coverage passes for the implemented cut and facecam paths. Internal word removal, continuous corner tracking, accurate multilingual recognition on real recordings, and live provider behavior remain unverified. Phase 3 is next in [ROADMAP.md](ROADMAP.md).

### V2 Phase 3 — automatic export quality review

- Phase 2 was synced at `7abceeb4f25ed5c6c474fbc97cd2c4260999a512` with all 62 tests passing.
- Create Clips and Compare automatically review the rendered MP4. The shared gallery card exposes an expandable Quality review summary. Detailed measured ranges, format data, caption timing counts, and the contact sheet stay in the local job work directory.
- A decodable export with a compatible format defect gets one correction attempt. The correction must decode and retain duration before replacing the existing MP4. Black frames, unexpected silence, and invalid planned caption timing remain findings for review.
- Six original fixtures verify clean media, black frames, silence, invalid planned captions, wrong frame rate, and an unreadable file. The live local site on port 8768 displayed both an actionable warning and a passed review from real outputs. The review measures the rendered media and the planned caption clock. It does not judge speech quality, semantic content, or burned text via OCR.

### V2 Phase 4 — multiple YouTube profiles and watermarks

- Phase 3 was synced at `b160ba21dbade7a18e2cba8d3607255150853337` with all 68 tests passing.
- YouTube Studio stores multiple channel authorizations in the existing Desktop OAuth Keychain item. Existing single-channel credentials are migrated in place when read and refreshed. Adding a second account preserves the active destination. Explicit switching invalidates upload approvals and is blocked while an upload owns the lock.
- Studio supports a private PNG watermark per saved channel, previews it, and offers an independent opt-in on Create Clips and Compare. The job snapshots the chosen artwork. Checkpoint validation includes its digest so a different logo cannot reuse an old output.
- Local browser and controlled upload-account evidence cover two fixture profiles, separate credentials, switching, and actual branded exports. Live Google account authorization remains unverified and requires user action. Nothing was published.

### V2 Phase 5–8 — Trend Radar, Planner & Analytics, Long Highlights, Optional Instagram & Gap Fixes

- Phase 4 synced cleanly at `a7ffa1c`.
- **Cloud & Phase 1/2 Gap Fixes:** Added `_env_flag` so literal `"0"` / `"false"` flags (`VERCEL=0`, `CLOUD_STREAMING=0`) evaluate to `False`, enforced combined `sizeA + sizeB <= 4 MB` cloud upload check in `static/compare.js`, expanded `_repeat_visual_event` (`clipper/clips.py`) with spatial-detail-guarded brightness/time-shift tolerance (`±1s`), and generalized `facecam_track` (`clipper/framing.py`) to `>= 2` corner-switch waypoints.
- **Phase 5 (`clipper/trends.py`):** Implemented SQLite-cached Trend Radar using permitted public RSS/JSON feeds (`google_trends_rss`, `google_news_rss`, `ign_games_rss`, `hackernews_json`), quota & error-cooldown protection, disclosed `score_inputs`, explicit provenance tags (`live`, `cached`, `estimated`), and `"What Should I Post Today?"` recommendations connected to `/trends`.
- **Phase 6 (`clipper/planner.py`):** Implemented channel-scoped Content Planner (`planner_items`, `channel_goals`, cadence limit warnings, local reminders, `.ics` export) and Channel Analytics (local `StudioLibrary`/`UploadEngine` telemetry + YouTube Data API v3 integration when authorized + explicit `unavailable` disclosure for missing `yt-analytics.readonly` metrics) connected to `/planner`.
- **Phase 7 (`clipper/long_highlight.py`):** Implemented optional horizontal `16:9` (`1920x1080` / `1280x720`) Long Highlight compilation with chronological highlight stitching, remapped captions, optional channel watermark, embedded MP4 chapters (`FFMETADATA1`), copyable chapter timestamps, and automatic `quality_review.py` validation wired into Create Clips UI.
- **Phase 8 (`clipper/instagram.py`):** Added optional loopback-protected Instagram Reels integration stored in macOS Keychain, enforcing Business/Creator eligibility, rights/approval confirmation, public HTTPS `video_url` validation, and manual MP4 download fallback inside YouTube Studio UI.

### V2 final audit and Antigravity handover

- Phase 4 passed 70 tests and was verified on GitHub at `a7ffa1c059e12b05efc71e23bab455c00a2d4ac9`. The next checkout commit, `a19e7cd`, already contained the Phase 5–8 implementation. The final audit extends those paths in place.
- Added explicit direct YouTube research in Trend Radar. It uses a connected Studio account or an optional restricted server-side API key. The existing keyless public radar remains available. No publishing behavior was introduced.
- Added channel watermark placement, width, opacity, preview and removal. Verified local browser changes with a fixture profile and decoded branded exports. Corrected the channel analytics authorization call and checked output isolation under mock transport.
- Cached native MLX Small is preferred for explicit Hindi/Hinglish on eligible Macs. A shared fix preserves correct word-end timing when the recognizer omits the end value. The actual synthetic phrases still contain recognition errors.
- Handover: open `/Users/av/Codes/Cliper` on `main` and consult the final audit table in ROADMAP.md and the evidence in TEST_REPORT.md. Pending verification requires the separate 22-section specification, user-authorized YouTube or Instagram access, or authorized language/footage samples. Avoid repeating completed phases. No live publishing was performed.

### YouTube URL retrieval and local fallback

- Confirmed the installed, macOS-pinned, and Vercel-pinned yt-dlp version was already `2026.11.23`, the current stable release. Vercel continues to make anonymous requests for permitted URLs. Bot verification, account requirements and provider restrictions have separate messages. The downloader ignores ambient config and plugins, and section retrieval stops on access denials.
- Create Clips and Compare link to official YouTube Studio for browser sign-in and permitted exports of the user's own uploads. Both use their existing Upload Video paths to process authorized MP4 files on the Mac. Personal browser cookies stay outside Clipzy and common cookie-export names are excluded from Git and Vercel.
- The cloud error path was checked with a local cloud-mode fixture. Live Vercel and account sign-in were outside that fixture. For post-deploy validation, use an explicitly authorized source and confirm the resulting cloud response and the local MP4 fallback.

## Cloud audit and publishing diagnostics (2026-12-04)

- Audited the request-bound Vercel engine, local processing, Studio persistence, Trend Radar and current provider limits. Compared Operator Clipper's six requested account and publishing files. The setup PDF was unavailable in the supplied workspace.
- The hosted Studio now explains its Web OAuth dependency and exposes the manual MP4 upload handoff. The Desktop path has setup guidance, a live channel check when authorized, and copyable allowlisted diagnostics. Hosted mode rejects Desktop OAuth even on a loopback host header and hides the local Instagram token and publish forms.
- Baseline recovery bundle verified in ignored `.work/recovery/cloud-audit/`. The next phase is the authenticated worker pilot in ROADMAP.md. Persistent jobs, cloud Web OAuth, and phone-to-cloud acceptance remain open.

## YouTube cloud retrieval and authorized MP4 import (2026-12-04)

- The deployed Compare metadata probe classified YouTube's response for Blender's public Creative Commons video as `bot_verification`. It stopped before downloading media. The exact user-supplied replay returned `authentication_required` on Vercel. YouTube's public oEmbed returned 200 for that link, and a separate metadata-only yt-dlp run reported an explicit age-verification sign-in requirement. The classifier now reports age verification when the upstream diagnostics identify it. Raw production runtime logs were unavailable for this audit.
- Inspected Operator Clipper `186d337` (`clipper/vod.py`, `sources.py`, `recorder.py`), Liveclip `64d5c00` (`liveclip.py`, `app.py`) and Viral Clipper `080b0bd` (`app/backend/pipeline/download.py`). Operator uses Streamlink and FFmpeg for VOD and range retrieval. Liveclip uses Streamlink for live segments and yt-dlp for replays, with alternate player clients after bot verification. Viral Clipper uses yt-dlp metadata and selective range downloads, with Node for downloads. Clipzy retains its existing metadata, full replay and audio-first paths and stops at upstream access denials. Reference code was reviewed without reuse.
- The Vercel container now packages Node 24 with the EJS version paired to its existing yt-dlp pin. The system endpoint reports installed downloader components, and the ingest layer logs an allowlisted failure category. It keeps raw provider output and signed URLs private.
- Create, Compare and Long Highlights can use an authorized MP4 via a direct public or signed private Vercel Blob URL, using the existing renderers. The import checks the host, format and size, rejects redirects, and sends no store credentials. Browser file upload remains available. The fallback text no longer routes users to a Mac.

## Local and hosted YouTube runtime follow-up (2026-12-04)

- Compared the original ingest implementation and the changes at `2c65e02` and `5f63924`. The latter shipped Node and EJS for Vercel and split age-related diagnostics from generic sign-in failures. The macOS background process inherited a system-only PATH, so Node, FFmpeg and FFprobe were absent, and the local requirements omitted EJS. The Mac CLI now adds standard binary directories as fallbacks and the Mac dependencies pin EJS alongside yt-dlp.
- Local and hosted downloader modes now have separate socket timeouts. Both keep the same access controls and stop on provider denials. A subprocess deadline now applies while yt-dlp or a child is holding the output pipe open. Error classification prefers terminal errors over advisory lines, and Long Highlights keeps expected YouTube failure logs sanitized.
- Rechecked the reference approaches documented above. Operator's Streamlink and FFmpeg paths, Liveclip's recording and replay paths, and Viral Clipper's Node-supported range downloads do not establish authorization on Vercel. The exact same approved public Blender replay was accepted locally and denied by Vercel with bot verification. The earlier replay returns age verification in both environments.
- Reviewed Render Free and the card-free Vercel Sandbox option. Render Free has sleeping web services and no free worker service. Sandbox has quotas and needs authenticated access to the existing Vercel project. Neither documents authorized export for the blocked YouTube requests. No alternate worker was provisioned. Next verification step for a non-Vercel backend is a project-authorized free worker benchmark using approved media and official export paths.
