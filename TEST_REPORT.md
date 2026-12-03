# TEST_REPORT.md — Verification & Regression Ledger

Status definitions:
- **VERIFIED:** Passed automated tests and objective output inspection (`ffprobe`, frames, HTTP responses) after latest edits.
- **PARTIALLY VERIFIED:** Technically verified on synthetic test data or local fallback; external API or real two-game footage remains unconfigured/untested.
- **UNVERIFIED:** Not yet implemented or tested.
- **BLOCKED:** Cannot run due to missing credentials, permissions, or unavailable resources.

## Phase 0 Baseline Audit (Create Clips + System)
- **System Environment (`python -m clipper.cli --probe`):** `VERIFIED`
  - macOS 27.2.1 (`arm64`), 16.0 GB RAM, 42.91 GB free disk, Python 3.11.18 (`.venv`), Node `v24.14.1`, FFmpeg `9.0.2` (`h264_videotoolbox` + `libx264`, no `libass`/`drawtext`), `mlx-whisper 0.4.3`, `faster-whisper 1.2.1`, `opencv-python-headless 4.14.0.94`, `torch 2.15.0`, `yt-dlp 2026.11.23`, `google-genai 3.6.1`.
- **Optional External API Keys:** `BLOCKED / NOT CONFIGURED` (Non-fatal — local fallbacks active)
  - `GEMINI_API_KEY`: unset, `VLIPSY_API_KEY`: unset, `GIPHY_API_KEY`: unset, `.env`: absent.
- **Existing Create Clips Baseline (`pytest tests/test_phase0_env.py tests/test_phase1_basic.py tests/test_phase4_web.py -v`):** `VERIFIED`
  - `3 passed in 4.49s` (plus live server running at `http://127.0.0.1:8765`, prior full Create Clips suite `21 passed in 219.98s`).
- **Authorized Real GTA V & GTA VI Gameplay Footage:** `UNAVAILABLE LOCALLY`
  - No local GTA V or GTA VI MP4 files exist in workspace yet; Phase 1–2 technical development will generate original controlled synthetic gameplay test fixtures while clearly marking real two-game matching accuracy as `PARTIALLY VERIFIED` until tested on real gameplay videos.

## Compare Feature Matrix
- Compare Renderer (`top_bottom`, 1080p/720p, mixed sources, missing audio, labels/captions): `VERIFIED` (`tests/test_compare_phase1_render.py`, `ffprobe` + decode + OpenCV frame checks, `3 passed in 14.01s` incl. Create Clips `test_phase1_basic.py` & `test_phase4_web.py`)
- Dual Video Analysis & Semantic Matching: `PARTIALLY VERIFIED`
  - **Technical & Controlled Evaluation (`tests/test_compare_phase2_matching.py`):** `VERIFIED` — `3 passed in 40.19s` (with `test_phase1_basic.py` & `test_phase4_web.py`). Held-out synthetic evaluation set (`5` non-identical-timestamp comparable pairs + `4` unrelated pairs, labeled by AI agent on controlled synthetic videos): `accept=100.00% (5/5)`, `reject=100.00% (4/4)`, `precision=1.00`, `recall=1.00`, `max_abrupt_sync_err=0.008s` (`<= 0.50s`), `sync_delta_sec <= 0.05`, zero-match rejection verified, end-to-end 2-clip 25s comparison MP4 export verified via `ffprobe`.
  - **Real Two-Game Gameplay Footage Matching:** `UNVERIFIED` — real GTA V / GTA VI video files were not locally provided; real-world visual/object diversity remains to be validated when user tests real links/uploads.
- Dedicated Compare Dashboard (`/compare` & `/api/compare/*`): `VERIFIED` (`tests/test_compare_phase3_web.py`, JS syntax checks, `/compare` SPA route, real metadata `/api/compare/probe`, invalid layout rejection, isolated `/api/compare/generate` MP4 export + download, Create Clips isolation verified)
- Multimodal Gemini Differences & Local Caption Fallback: `PARTIALLY VERIFIED`
  - **Neutral Fallback, Multilingual Captions (Hinglish/Hindi/English) & Mocked Gemini Quota Guard (`tests/test_compare_phase4_ai.py`):** `VERIFIED`
  - **Live Gemini Multimodal Execution:** `BLOCKED / NOT CONFIGURED` (`GEMINI_API_KEY` not set; safe keyless fallback active).
- Layouts, Memes, Zooms, Transitions, Smart Audio: `VERIFIED` (`tests/test_compare_phase5_layouts_effects.py` — `before_after`, `side_by_side`, `smart_auto`, `top_bottom`, callout pill, zoom, low-intensity memes, SFX, `switch` audio mode, OpenCV pane color checks & FFprobe validation)
- Apple Silicon M2 Optimization & Recovery (`tests/test_compare_phase6_7_e2e.py`): `VERIFIED` (chunked proxy analysis, `<3s` checkpoint recovery, missing audio fallback, PNG cleanup, bounded retry)
- End-to-End Matrix (1x40s, 3x30s, 2x48s, Auto x Auto, Insufficient Footage, Missing Audio) & Create Clips Regressions (`tests/test_compare_phase6_7_e2e.py`, `tests/test_phase0..9`): `VERIFIED` (synthetic controlled sources + FFprobe duration/codec validation)
- Real Two-Game Gameplay / Live YouTube End-to-End Comparison: `PARTIALLY VERIFIED` (`UNAVAILABLE LOCALLY` — offline/live YouTube compare downloads & real GTA V vs GTA VI footage accuracy remain to be tested when user supplies two live links or local recordings; synthetic mixed-input + pipeline verification passed)
- Live Browser DOM Automation (Chrome DevTools): `BLOCKED / NOT CONFIGURED` (`DevToolsActivePort` not active in Chrome; live server `/`, `/compare`, `/api/compare/status`, `/api/status` verified via HTTP 200 checks + JS syntax checks)

## Advanced AI Editing upgrade — Phase 0

- VERIFIED — Create Clips local pipeline and web workflow with Gemini and OpenAI keys empty and Hugging Face offline (2 passed in 19.40s). FFprobe confirmed 720×1280 H.264/AAC at 30 FPS and 40.000 seconds for the representative Create Clips export.
- PARTIALLY VERIFIED — Compare local renderer, synthetic matching and local web generation passed before source changes. Current full-suite result is recorded separately when available.
- BLOCKED — No authorized real gameplay fixtures were found. Existing gameplay files are controlled synthetic fixtures.

## Advanced AI Editing upgrade — Phase 1

- VERIFIED — Create Clips pipeline, Create Clips web workflow and Compare web workflow pass after routing changes (3 passed in 16.54s). Regression tests exercised actual FFmpeg export and playback endpoints.
- VERIFIED — All three frontend scripts passed Node syntax checks. The two toggles are independently keyed to their forms.

## Advanced AI Editing upgrade — Phase 2

- Baseline full-suite diagnostic before source changes yielded 26 passed and four failures. The restricted sysctl returned 8 GB fallback despite 16 GB physical memory. One long-job timeout cascaded into two HTTP 409 failures. Rerunning the timed-out workflow plus its two dependents passed all three. After the RAM and cached CPU model fixes, the 1080p recovery and both web regressions passed (3 tests in 40.93s).
- PARTIALLY VERIFIED — All four local editing workflows and supplied-time caption rendering passed with controlled footage (6 tests in 35.94s). Caption tests detect rendered frames for pop, bounce, fade and unanimated English/Hindi within 150 ms. Mixed Hindi/English transliteration examples passed independently of rendering. Full Hindi/Hinglish speech accuracy and real facecam tracking are unverified.
- PARTIALLY VERIFIED — Advanced sample exports are in `.work/advanced-verification/phase-2/` (720×1280 H.264 AAC, 30 FPS, 20.000 s, full decode passed). Create audio measured -13.68 LUFS and -1.34 dBTP. Compare audio measured -15.49 LUFS and -1.48 dBTP on an unusually dynamic controlled sample. Frames were inspected for gameplay preservation and comparison caption placement.

## Advanced AI Editing upgrade — Phase 3

- PARTIALLY VERIFIED — Advanced workflow and standard renderer regressions passed (11 tests in 61.49s). A separate all-preset run passed (7 actual 32s decoded MP4s in 36.74s). Smart Auto selected a zoom and SFX for a controlled impact. Minimal Editing applied zero budgeted effects. Advanced Compare keeps default zoom off and caps optional zooms at 1.05×.

## Advanced AI Editing upgrade — Phase 4

| Status | Feature | Evidence |
|---|---|---|
| VERIFIED | Independent editing switches and preset state | Live browser verified both forms initialize Off, controls expand in On mode, and editing states and preset choices stay independent. The right-aligned state button was checked in gray Off and purple On. |
| VERIFIED | Collapsed sidebar toggle | Live browser at the reported desktop viewport measured a 7 px gap between the logo and toggle. The logo was also clear in expanded mode. |
| VERIFIED | Local Only and standard routing | Four real local technical renders. Diagnostics record zero cloud AI calls in Local Only and zero advanced stages in both standard jobs. A dummy Gemini key was present in the workflow tests to exercise the job gate. |
| PARTIALLY VERIFIED | Codec, duration, caption timing and sync | Four 20.000 s outputs at 720×1280 with H.264, AAC and 30 FPS. Each decoded successfully. English/Hindi supplied-caption onsets passed within 150 ms. The controlled selected destruction event appeared in both rendered panes at 9.000 s, with 0.000 s measured delta. The general Auto ranking can select a different match. Before and After presents evidence sequentially. |
| PARTIALLY VERIFIED | Audio | Advanced Create measured -13.66 LUFS and -1.72 dBTP. The concentrated impact Compare fixture measured -16.12 LUFS and -1.69 dBTP. Another controlled Compare fixture measured -14.30 LUFS and -1.62 dBTP. The impact fixture missed the loudness band while passing peak safety. Silent AAC and the optional cleanup and exposure filters passed direct FFmpeg generation and decode. |
| PARTIALLY VERIFIED | Framing, automatic pacing, contextual effects and presets | Seven synthetic 32 s MP4s fully decoded. Representative opening, caption and impact frames were inspected across presets. Controlled impact triggered contextual zoom/SFX; memes appeared only in compatible presets. Real behavior on varying facecams, HUDs and gameplay pacing remains unverified. |
| UNVERIFIED | Real Hindi/Hinglish transcription, real-world transliteration, Hybrid provider quality | Script conversion passed independent supplied-text tests. No production provider request was made. YouTube input retains its existing internet dependency. |
| UNVERIFIED | External assets and time-remapping effects | No external asset fetching or live YouTube download was exercised. Pause removal, freeze frames, speed ramps and scene-aware slow motion are not implemented or exposed. |
| BLOCKED | Real GTA V/GTA VI gameplay validation | No authorized real gameplay clips were available. The technical fixtures are synthetic and do not establish professional quality or real-game matching accuracy. |

Latest targeted runs: 10 tests passed in 83.45s for the advanced workflows, all seven preset exports, caption timing, and existing Create/Compare regressions. The silent source and optional cleanup test passed in 2.43s. All JavaScript entry points passed syntax checks. Intermediate full run had 35 passes and two failed pixel-sync assertions that measured an unselected event. The test now selects the expected event through the public comparison category setting; both corrected cases passed independently and within the latest focused run.

- Four workflow samples: `.work/advanced-verification/workflows/`
- Seven preset samples and visual contact sheet: `.work/advanced-verification/presets/`
- Recovery snapshots: `.work/recovery/advanced-pre-upgrade.tar.gz` and `.work/recovery/advanced-phase-1.tar.gz` through `.work/recovery/advanced-phase-4.tar.gz`
- Main changes: `clipper/advanced_editing.py`, `clipper/editing_job.py`, `clipper/pipeline.py`, `clipper/compare_pipeline.py`, `clipper/render.py`, `clipper/compare_render.py`, `clipper/captions.py`, `clipper/framing.py`, `clipper/transcribe.py`, `clipper/effects.py`, `clipper/meme_context.py`, `clipper/meme_ranker.py`, `clipper/web.py`, `static/editing.js`, `static/index.html`, and `static/styles.css`.

Public capability references reviewed for captions, visual effects, audio controls and reaction formats. [Clideo](https://clideo.com/video-editor), [VEED](https://www.veed.io/tools/video-editor), [invideo](https://invideo.io/make/online-video-editor/), [Vlipsy](https://vlipsy.com/), [GIPHY](https://giphy.com/explore/meme-clips), [Kapwing](https://www.kapwing.com/templates/memes/video).

- VERIFIED — Live Compare browser check after the layout follow-up. The effective settings summary was the immediate sibling after Advanced AI Editing and the immediate sibling before Generate with Advanced Editing Off and On. The rendered vertical gap was 20 px in both states.
- VERIFIED — The final backend instance was reloaded on 127.0.0.1:8766 after checking for running jobs and undownloaded outputs. The Compare page served the final assets after reload.
- PARTIALLY VERIFIED — Advanced transition support is a conservative opening fade and motion graphics are a timed accent. Source-dialogue EQ, compression, gain ducking and fades are available. Dialogue isolation, directional arrows/circles and a separate Cloud AI mode remain unimplemented. The existing model-backed Hybrid path remains opt-in. Local video processing with cached models is offline-capable independently of YouTube retrieval, which requires internet access.

Final full regression suite passed (37 tests). The added silent-source and optional cleanup render smoke test passed separately after the full run began. Final browser checks covered the subsequent CSS and summary placement edits.

## YouTube Studio

- Phase 1 baseline: 3 Create Clips and Compare pipeline/web tests passed in 32.26s. Post-change: OAuth mock and both web regressions passed in 14.92s. A real macOS Keychain smoke test verified create, read, update and delete using a temporary dummy item.
- PARTIALLY VERIFIED — OAuth token exchange, selected channel, refresh, revoked authorization and disconnection passed with an in-process Google mock. Live Google authorization requires a user-configured Desktop OAuth client.
- Phase 2: 4 focused tests passed in 14.34s. Both genuine local render workflows produced retained, range-playable MP4s through the review routes. A retained Create MP4 stayed byte-identical after session clear. Draft tests verified edits, language regeneration and byte/character limits with external calls forbidden.
- Phase 3: 9 focused tests passed in 13.94s, including Create Clips and Compare render/web regressions. Google transport mocks exercised confirmation mismatch, explicit settings, acknowledged bytes, pause/resume across engine restart, lost final response, duplicate prevention, quota exhaustion and visibility restrictions. No mock called Google or sent media off device.
- Phase 4: 9 focused developer-mock and local-draft tests passed in 0.73s. Added serial queue behavior on quota exhaustion and history refresh covering separate requested visibility, actual visibility, processing status, and retained receipts after local copy removal.
- VERIFIED — Live localhost browser opened a 40.000 s Create Clips fixture. FFprobe confirmed H.264/AAC, 720×1280 and 30 FPS. The browser decoded the same dimensions and duration, regenerated Roman Hinglish, saved the draft, copied the description, showed the official manual-upload link, defaulted to Private, and kept API upload disabled without authorization.
- BLOCKED — Live OAuth consent and YouTube upload/processing require the user's Desktop OAuth client and Google approval. Tests used in-process Google protocol mocks. No real test video was uploaded. The mock video IDs and URLs represent test fixtures only.
- Phase 4 targeted regression run passed 18 tests in 82.49s across YouTube Studio, Create Clips, Compare, and Advanced AI Editing. Gitleaks found no leaks in the backend or frontend source scans. The GitHub sync workflow also scans the staged snapshot and runs the full suite.

## Clipzy AI V2 — Phase 0 audit

- VERIFIED — The recovery archive lists 101 tracked files from the clean pre-audit commit `a0e08268eae2f47d4036cf1b893182d39203001d`.
- PARTIALLY VERIFIED — Create Clips and Compare produced four controlled MP4s with Advanced Editing off and on. Independent FFprobe runs measured 720×1280 H.264 video at 30 FPS, AAC audio, and 20.000 s for all four. All decoded end-to-end with `ffmpeg -v error -xerror`. A frame sampled at 4 s showed the Create Clips inset framing and the Compare split layout with both labels. These generated fixtures do not measure real-footage quality.
- PARTIALLY VERIFIED — The local Create Clips pipeline processed a 44 s synthetic video with no audio stream and a seeded motion event from 24–30 s. It selected an event anchor at 28.00 s and exported source interval 19.75–34.75 s. FFprobe measured a 15.000 s, 720×1280 H.264/AAC MP4 at 30 FPS. Full decode passed. No production behavior changed to obtain this result.
- BLOCKED — Real spoken-content and gameplay playback/selection validation requires recordings with rights confirmed. No third-party footage was processed, no account authorization was attempted, and no videos were published.
- UNVERIFIED — Live Vercel, Blob, Google, and external meme providers. The Phase 0 run is a local regression baseline.
- VERIFIED — Local macOS speech synthesis generated FFprobe-readable, fully decodable English (2.520 s), Hindi (2.984 s), and Roman Hinglish (4.328 s) audio samples. System speech access required the host command outside the sandbox. This verifies fixture creation only. Multilingual recognition and clip selection remain Phase 1 tests.
- VERIFIED — `node --check` passed for the four existing JavaScript entry points.
- VERIFIED — Existing Create Clips and Compare render, web, and recovery checks passed in the baseline run. The full command `.venv/bin/python -m pytest tests` recorded 49 passed and 1 failed in 537.14 s. The existing quantity/duration matrix timed out waiting 180 s for its four-clip, 30 s Create Clips case. The retry uses the required GitHub sync gate with its full suite.
- VERIFIED — Audited the public Smartclip source and MIT notice at revision `ace07f602ded98c0444f9531025a77009aa24f83`, including source for scanning, rendering and quality review, and the two bundled font licenses. No Smartclip code, fonts, or assets were copied into Clipzy or executed.
- VERIFIED — After the baseline and first sync run both timed out in the same case (49 passed each), the isolated quantity/duration test passed all six scenarios in 104.63 s, including four 30 s MP4s. Both timeout results remain recorded. The cause of the full-suite-only stall is unconfirmed.
- VERIFIED — An original 64 s synthetic starter fixture combined the three local speech samples, repeated gameplay-like action, pauses, a silent motion event, scene changes, and a simulated facecam. Full FFmpeg decode passed. Four-mode selection remains Phase 1 work.

## Clipzy AI V2 — Phase 1 initial clipping modes

- VERIFIED — Phase 0 final retry under the GitHub sync gate passed **50 tests in 572.41 s**. Gitleaks found no leaks. The suite was run with an idle-sleep assertion. Changing the sleep assertion does not establish the cause of the two earlier timeouts.
- VERIFIED — `pytest tests/test_clipping_modes.py tests/test_phase4_web.py tests/test_compare_phase3_web.py` passed **6 tests in 18.35 s**. Coverage includes invalid mode rejection, rejection of silent spectral-flatness spikes, and end-to-end exports for both implemented clipping modes. `node --check static/app.js` passed.
- PARTIALLY VERIFIED — On the original silent motion fixture, both modes chose 19.75–34.75 s with a 28.00 s anchor, and the entire 24–30 s action was preserved. On the original 64 s synthetic multilingual fixture, both chose the 0–15 s interval (4.00 s anchor). FFprobe measured 15.000 s H.264/AAC, 720×1280 at 30 FPS, and FFmpeg decoded all four exports. The multilingual selection contains English narration. Hindi and Hinglish clip recognition and selection accuracy are still unverified. Visual inspection of the Viral Moments frame showed the synthetic facecam and burned captions.
- UNVERIFIED — Live YouTube and real-world selection quality for the new mode. Theme-Based, Story Mode, and content-level deduplication are pending.
- Full Phase 1 sync attempt recorded 51 passes, one existing web job timeout, and two subsequent HTTP 409 failures while that worker was still running. The failing test used the wall clock, and the host clock advanced substantially between checks. The local web polling tests now use monotonic deadlines with their existing timeout values. This test-only change leaves production logic untouched. Full-suite retry is required.
- The next full sync passed the web regressions and recorded 53 passes plus one existing Advanced Editing preset failure. The failed Funny Meme output had 957 frames over 32.000 s (FFprobe 957/32 FPS). Create Clips now explicitly requests the render profile's constant output rate. The subsequent focused run passed all **7 tests in 57.51 s** across presets, clipping modes and Create Clips/Compare web regressions. FFprobe measured 960 frames at 30 FPS for all seven 32 s preset exports.

## Clipzy AI V2 — Phase 1 excerpt modes and deduplication

- VERIFIED — The prior initial-modes checkpoint was pushed as `645843dac0be37ec77e2461ed5e1b3fff47ce891` with **54 tests passed** and Gitleaks clean.
- VERIFIED — The focused clipping modes, effects, Create Clips and Compare web, and recovery suite passed **13 tests in 36.36 s**. JavaScript syntax and CLI mode choices also passed.
- PARTIALLY VERIFIED — The local generation pipeline produced Theme-Based and Story Mode exports from original synthetic video/audio with labeled transcript and highlight inputs. Both selected 0–5, 7–12, and 14–19 s in chronological order, excluding unrelated and repeated excerpts. FFprobe measured 450 H.264 frames at 30 FPS, 720×1280, AAC audio and exactly 15.000 s. FFmpeg decoded both MP4s. OpenCV sampled the three different source cards in order, and an extracted frame showed the remapped middle caption. The test changed only the middle source range and verified that recovery rerendered it.
- PARTIALLY VERIFIED — Viral Moments skipped a matching moving sequence at a disjoint timestamp and retained a different event in an actual decoded proxy fixture. Smart Auto and Viral Moments both covered the known 24–30 s silent event in generated MP4s. The repeat test covers similar, time-aligned motion and does not establish performance on edited or time-shifted copies.
- PARTIALLY VERIFIED — Offline CPU Whisper tiny produced word timestamps for all three original synthetic speech samples. It matched the English phrase. Hindi produced a partly recognized Roman-script phrase, and Hinglish preserved part of the phrase and GTA but misrecognized other words. These are transcription-only checks. The stitched mode render tests use controlled labels. Recognition accuracy, live YouTube, and authorized real-world selection quality remain unverified.
- PARTIALLY VERIFIED — An additional 49 s original synthetic fixture used macOS speech synthesis and the actual offline Whisper transcript and highlight detector. The first Theme-Based attempt found too little matching speech because Whisper split related clauses. Theme-Based now coalesces adjacent unfinished lines before matching. The seven clipping-mode test cases passed in 13.66 s after this change. With a 21 s target, both modes exported 21.433 s, 643 decoded H.264 frames at 30 FPS, with AAC audio. Theme-Based selected 1.62–9.20, 19.19–26.05, and 35.98–42.96 s. Story Mode covered the same source ranges as six lines and anchored the middle beat at source time 23.00 s. The earlier full-suite run was stopped before commit to include the correction.
- PARTIALLY VERIFIED — Final focused clipping-mode run passed **8 tests in 15.24 s**. The added long-replay transport mock verified that Story Mode requests the three selected source sections and uses internal transcription even when burned captions are disabled. FFprobe and FFmpeg validated its real local MP4. No live YouTube request was made. This correction was included before the final full-suite run.

## Clipzy AI V2 — Phase 2 editing controls

- VERIFIED — The live local app on port 8767 served the four mode choices and showed Word-boundary cuts and Spoken hooks in the browser with Advanced AI Editing on. Local HTTP requests generated playable MP4s for Smart Auto (15.000 s), Viral Moments (15.000 s), Theme-Based (23.300 s), Story Mode (23.300 s), and Smart Auto with Advanced Editing on (15.000 s). FFprobe and full FFmpeg decode confirmed H.264/AAC at 30 FPS. The first Theme-Based request at 21 s returned insufficient distinct speech because the native MLX transcript produced longer excerpts. The 23 s request fit the observed excerpts.
- PARTIALLY VERIFIED — Controlled word timestamps exercised an accepted spoken hook, a rejected closing-word cut, and a word-boundary cut. The end-to-end controlled Create test checks that the hook changes the opening only when the master switch is enabled, preserves the selected 15 s duration and highlight, and fully decodes the MP4. The live sample's timestamps did not trigger a cut.
- PARTIALLY VERIFIED — A simulated facecam changed corners at 4 s. Controlled detection boxes yielded a switch at 4 s, and decoded output frames showed the inset in both halves. This exercises the crop and render path. Real moving-face and multi-camera detection quality remains unverified.
- PARTIALLY VERIFIED — Cached native MLX Whisper Small matched the English fixture and produced timestamps for Hindi and Roman Hinglish. On these short synthetic samples it dropped Hindi words and mistranscribed parts of the Hinglish phrase, while preserving GTA. No paid service or model download was used.
- VERIFIED — Focused Advanced Editing, clipping modes, Create Clips web, and Compare web regression tests passed **22 tests in 113.99 s**. JavaScript syntax and Git whitespace validation also passed.

## Clipzy AI V2 — Phase 3 quality review

- VERIFIED — Phase 2 full sync passed **62 tests in 613.59 s**, Gitleaks clean, GitHub verified at `7abceeb4f25ed5c6c474fbc97cd2c4260999a512`.
- VERIFIED — Six original technical fixtures passed. Clean: 2.000 s, H.264/AAC at 30 FPS, sample peak below −0.1 dBFS, decodable contact sheet generated. Black: measured nearly 2 s black. Silent: measured approximately 2 s low audio, warning suppressed when silence was intentional. Caption example: 1 invalid cue out of 2 planned cues. Format example: 24 FPS input corrected to 30 FPS once with 2.000 s retained. Damaged MP4: probe failed, bytes retained, and no contact sheet generated.
- VERIFIED — Live local Create Clips and Compare requests each produced a decoded 20 s MP4. The browser expanded Create's quality summary showing 0 s black, 13.02 s low audio, 0 invalid planned caption cues, and −1.2 dBFS peak. Compare showed Passed, with 0 s black, 0 s low audio, 0 invalid planned caption cues, and −1.8 dBFS peak in its status response. Both private contact sheets were generated, and the gallery continued to offer MP4 downloads.
- PARTIALLY VERIFIED — Checks cover decoded technical media and the planned cue clock. OCR, physical caption placement on every frame, real-world audio quality, and cloud runtime impact remain unverified.
- VERIFIED — The focused quality review, Create Clips and Compare web, Advanced Editing, and recovery suite passed **21 tests in 116.88 s**. The final quality-fixture run after tightening repair duration and unreadable-file handling passed **6 tests in 1.59 s**. JavaScript syntax validation passed.

## Clipzy AI V2 — Phase 4 channel management

- VERIFIED — Phase 3 full sync passed **68 tests in 684.54 s**, Gitleaks clean, GitHub verified at `b160ba21dbade7a18e2cba8d3607255150853337`.
- PARTIALLY VERIFIED — Mocked Desktop OAuth exercised browser-bound state, legacy credential migration, second account authorization, active channel selection, separate tokens, and revoking only the selected fixture authorization. Same-origin selection was enforced. The development transport never contacted Google.
- VERIFIED — PNG save and preview were channel-bound. A request targeting the other active profile was rejected. Decoded 720p Create Clips frames showed the first channel’s red watermark, and Compare frames showed the second channel’s green watermark at two timestamps. The local fixture browser selected Channel B, loaded that channel’s watermark preview, and showed its named opt-in on Create Clips.
- VERIFIED — The desktop OAuth flow and quota behavior were checked against current official sources. Google documents loopback with PKCE for desktop apps, and the quota calculator reports a separate uploads bucket. Existing upload review and privacy defaults remain in place. [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [YouTube quota calculator](https://developers.google.com/youtube/data/determine_quota_cost) · [YouTube developer policies](https://developers.google.com/youtube/terms/developer-policies)
- BLOCKED — Real Google consent, real-account revocation, and provider-side authorization testing require the user's account actions. No video was published. The normal application was launched locally at `http://127.0.0.1:8770`.
- VERIFIED — Focused branding, OAuth, upload state, review, and Create Clips/Compare web regressions passed **13 tests in 34.16 s**. JavaScript syntax and Git whitespace checks passed.

## Clipzy AI V2 — Phases 5–8 & Cloud/Editing Gap Fixes

- VERIFIED — Phase 4 full sync passed under `a7ffa1c`.
- VERIFIED — Gap-fix checks (`tests/test_cloud_vercel.py`, `tests/test_clipping_modes.py`, `node --check`): **12 passed in 51.86 s** verifying `VERCEL=0`/`CLOUD_STREAMING=false` literal false handling, brightness/time-shifted visual repeat detection, multi-corner (`>=3`) facecam filter expressions, and combined Compare cloud upload guard (`static/compare.js`).
- VERIFIED — Focused V2 Phases 5–8 suite (`tests/test_v2_phases5_8.py`) passed **5 passed in 33.25 s** plus `node --check` on all five frontend JS files (`app.js`, `compare.js`, `editing.js`, `youtube.js`, `v2.js`):
  - **Phase 5 Trend Radar (`VERIFIED` on live RSS feeds & controlled fixtures):** Live query to `TrendRadarStore.fetch_trends(category="gaming", region="US")` fetched 20 live items (`provenance: live`, `errors: []`) from `google_trends_rss`, `google_news_rss`, and `ign_games_rss`; offline tests verified caching (`cached`), cooldown fallback, `score_inputs`, history snapshots, and `"What Should I Post Today?"`.
  - **Phase 6 Planner & Analytics (`PARTIALLY VERIFIED`):** Verified SQLite channel isolation across `UC_A` vs `UC_B`, daily/weekly cadence warnings, `.ics` export, due reminders, local telemetry (`local`), mocked YouTube Data API v3 stats (`channels`/`playlistItems`/`videos`), and explicit `unavailable` disclosure for missing `yt-analytics.readonly` scope metrics. Live YouTube API stats remain `BLOCKED` without active user OAuth credentials.
  - **Phase 7 Long Highlight 16:9 (`VERIFIED` on controlled fixture):** Generated actual `1280x720` horizontal H.264/AAC MP4 with burned captions, saved PNG watermark, 2 embedded MP4 chapters (`ffprobe -show_chapters`), full `ffmpeg -v error -xerror` decode, and `quality_review` verification.
  - **Phase 8 Optional Instagram (`PARTIALLY VERIFIED`):** Verified official Graph API Business/Creator gating (`PERSONAL` rejected), rights & public HTTPS `video_url` gates, Keychain persistence mock, and 2-step `media` -> `status_code=FINISHED` -> `media_publish` transport flow. Live Meta Graph API publishing remains `BLOCKED` without a Meta Business/Creator token and public HTTPS `video_url`.

## V2 final gap audit

- VERIFIED — Phase 4 full sync passed **70 tests in 692.40 s**, Gitleaks clean, verified at `a7ffa1c059e12b05efc71e23bab455c00a2d4ac9`. The later baseline `a19e7cd` already included the Phase 5–8 code and prior focused results listed above.
- PARTIALLY VERIFIED — Direct YouTube research exercised API chart and recent topic search requests with mock transport, explicit caller action, same-origin protection, and local cache reuse. Live localhost displayed the credential-required message on the real app. A live YouTube Data API credential was unavailable. No live YouTube query or publish was sent by this panel.
- VERIFIED — The fixture browser saved bottom-left watermark placement at 20% width and 85% opacity and rendered those values in the preview. Decoded Create Clips and Compare fixtures verified channel-specific watermark pixels and bottom-left compositing. Removal and cross-channel rejection passed in the test API.
- PARTIALLY VERIFIED — The localhost Planner & Analytics page showed local telemetry and unavailable watch-time and retention metrics. Mock-authorized requests verified selected-channel token use, zero cross-channel upload attribution, missing values represented as unavailable, and refusal to expose private cached stats without active authorization. Live Google account analytics remains unverified.
- PARTIALLY VERIFIED — An actual offline Apple Silicon check used cached MLX Tiny for English and cached MLX Small for Hindi/Hinglish. The English reference phrase matched. The Hindi output used Devanagari but misrecognized words, and Hinglish retained GTA and “shortcut” with other recognition errors. Controlled tests verified no download requirement, gaming-term transliteration and exact missing-end fallback in both transcription paths. This is not a claim of across-the-board recognition accuracy.
- VERIFIED — Browser checks covered the new research and watermark controls and Planner navigation. Earlier live playback evidence and integration tests remain recorded above. The original 22-section document was unavailable. Live Google/Meta authorization, live publishing and real corpus accuracy are excluded from verified claims.

## YouTube URL retrieval and local fallback

- VERIFIED — The installed stable yt-dlp `2026.11.23` accepted the hardened command options and matched both dependency pins. Git excludes common cookie-export names. JavaScript syntax and Git whitespace checks passed.
- PARTIALLY VERIFIED — With mocked downloader diagnostics, the cloud Compare probe and Create Clips stream distinguished bot verification from account requirements, DRM and rate limiting. They displayed actionable local fallback with sanitized output. The section test verified one FFmpeg attempt and no fallback downloader after HTTP 403. The loopback cloud-mode browser fixture showed the warning on both Compare cards and in Create Clips, and confirmed the upload tab remained available. The fixture made no YouTube requests. Live deployed Vercel retrieval and official Studio sign-in/export remain unverified.
- VERIFIED — The focused suite passed **12 tests in 51.32 s**. Real local multipart MP4 input produced downloadable Create Clips and Compare exports from original synthetic fixtures. Compare's FFprobe duration matched its requested 20 s within 0.25 s.
- The first full pass caught a message regression for unavailable videos. Restored a dedicated, sanitized unavailable-video reason and made it terminal in Compare. The follow-up passed **10 focused tests in 12.34 s**. The sync script gates publication on the revised full-suite result.

## Cloud audit and publishing diagnostics (2026-12-04)

- VERIFIED on controlled fixtures — The baseline focused suite passed 21 tests, and the Compare workflow passed its separate route and rendering test. FFprobe and full FFmpeg decode verified a 40.0 s Create MP4 and a 20.0 s Compare MP4, both 720 × 1280, H.264/AAC, 30 FPS.
- VERIFIED on controlled fixtures — The new hosted-mode guard test passed. Hosted configuration rejected Desktop OAuth start and callback and local Instagram status even at a loopback host. Mock assertions confirmed OAuth never started or exchanged a code. Both edited JavaScript files passed syntax checks.
- UNVERIFIED — Live Vercel, physical mobile browsers, cloud account isolation, detached workers and browser-closed job completion. Live Google and Meta consent and publishing require user action. No actual publication or billing changes were made.

## YouTube cloud retrieval and authorized MP4 import (2026-12-04)

- VERIFIED — Before the fix, the deployed metadata-only request for [Blender's public Big Buck Bunny upload](https://www.youtube.com/watch?v=YE7VzlLtp-4) returned HTTP 400 and `bot_verification`. No third-party video bytes were downloaded or rendered. The Vercel system endpoint reported Linux x86_64, libx264, Faster Whisper CPU INT8, and an enabled Blob store. The exact user-supplied link returned HTTP 400 with `authentication_required` on Vercel. Its oEmbed response was HTTP 200. A separate metadata-only yt-dlp process reported age verification and sign-in without a bot-verification marker. Production runtime logs were unavailable, so the raw Vercel error text could not be inspected.
- VERIFIED — The live Vercel Create endpoint accepted a 705,502-byte original synthetic multipart MP4 and generated a downloadable Blob output. FFprobe measured 30.000 s, 720 × 1280, H.264 at 30 FPS, and AAC. A full FFmpeg decode passed. The updated Blob reader fetched that authorized public output without sending a store token.
- PARTIALLY VERIFIED — Controlled tests verify signed-query handling, redirect rejection, sanitized provider diagnostics and terminal access denials. A live signed private object and Vercel backend log access require project credentials. The installed local yt-dlp and both requirements files use `2026.11.23`. Its package metadata pins EJS `0.8.0`.

## Local and hosted YouTube runtime follow-up (2026-12-04)

- VERIFIED — The localhost background process initially reported Node, FFmpeg, FFprobe and EJS unavailable. After installing EJS, reloading the service with the CLI PATH fix and checking `/api/system`, it reported yt-dlp 2026.11.23, EJS 0.8.0, Node, FFmpeg and FFprobe available.
- VERIFIED — Localhost downloaded source media for the user-approved public Blender replay and handed it to the Create Clips pipeline. The same URL submitted to the deployed Create Clips route ended with bot verification and zero clips. The prior replay independently returned age verification in the two environments. A public YouTube metadata response by itself is not evidence of successful media retrieval.
- VERIFIED on controlled tests — The targeted downloader checks passed (8 tests). They cover separate socket settings, terminal error classification, and timeout while the subprocess is silent. Direct file uploads, authorized Blob links, local Studio and editing remain covered by the regression suite.
- BLOCKED — Live signed private storage verification and any alternate cloud worker require authorized project access. No billing was enabled and no video was published.
