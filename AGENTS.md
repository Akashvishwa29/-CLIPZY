# AGENTS.md — Clipzy AI Comparison Engine Permanent Rules & Constraints

## 1. Mission & Product Objective
Build and maintain a dedicated **Compare** engine inside the existing Clipzy AI (`AI Viral Clipper`) macOS Apple Silicon M2 application (`/Users/av/Codes/Cliper`), turning pairs of long gameplay/official footage videos (e.g., GTA V vs GTA VI) into synchronized vertical MP4 comparison shorts.

Workflow:
`Open Compare -> Paste two YouTube links or pick/upload local videos -> Select quantity & duration -> Generate Comparison Clips -> Preview -> Download MP4`.

## 2. Non-Negotiable Constraints
- **Preserve Existing Create Clips:** Never break, redesign, or merge `Compare` into `Create Clips`. All Create Clips endpoints (`/api/generate`, `/api/status`, `/api/clips/{filename}`, `/api/system`, `/api/memes/status`, `/api/pick-file`, `/api/cancel`, `/api/clear`) and UI must continue working identically.
- **Dedicated Navigation & Route:** Add **Compare** as its own sidebar page (`/compare` SPA route supported cleanly via History/hash or dedicated view alongside `Overview`, `Create Clips`, `Compare`, `Generated Clips`, `Settings`) with independent inputs, settings, job state (`/api/compare/...`), and generated outputs.
- **MP4 Only Downloads:** Final downloadable deliverables must be playable `.mp4` files only (H.264 video, AAC audio, 30 FPS, default `1080x1920`, `720x1280` low-resource mode). Keep internal logs, timestamps, offsets, EDLs, transcripts, and attribution records inside `.work/` / session temp directories.
- **Zero Fabrication & Zero Paid API Requirement:** Never invent AI results, visual differences, progress percentages, ETAs, or event matches. Never require paid Gemini APIs; fall back cleanly to local semantic matching and neutral factual captions when Gemini, Vlipsy, or GIPHY are unavailable.
- **Safety & Licensing:** Bind local server strictly to `127.0.0.1`. Keep API keys server-side and masked. Never scrape restricted sites or bypass YouTube/meme provider access restrictions.
- **Apple Silicon Efficiency:** Never load two complete videos into RAM simultaneously; process chunks with low-resolution proxies, cache analysis, prefer `h264_videotoolbox` with `libx264` fallback, and avoid excessive concurrency on 16 GB fanless M2 hardware.

## 3. Sequential Phase Plan & Mandatory Quality Gates
Implement strictly one phase at a time in order:
- **Phase 0:** Read-only project audit, baseline Create Clips test, create `AGENTS.md`, `PROGRESS.md`, `TEST_REPORT.md`, `IMPLEMENTATION_PLAN.md`.
- **Phase 1:** Modular comparison renderer (`Top and Bottom`) + FFprobe validation + keyframe visual check + Create Clips regression test.
- **Phase 2:** Dual-video input pipeline, chunked complete source analysis, intelligent semantic matching, calibration vs held-out accuracy test (`>= 80%` comparable accepted, `>= 80%` unrelated rejected on controlled labeled set), event-anchor synchronization (`<= 0.5s` error on controlled abrupt-event test), and quantity/duration logic.
- **Phase 3:** Dedicated Compare UI page (`/compare`), side-by-side Video A / Video B cards with real metadata, functional controls, single-source-of-truth live summary, independent progress stages, and Generated Clips filters (`All Clips`, `Viral Clips`, `Comparison Clips`).
- **Phase 4:** Multimodal Gemini integration (runtime model check, keyframed evidence-based difference detection, quota guard) + neutral factual local fallback + English/Hindi/Hinglish (`default: hinglish`) comparison captions.
- **Phase 5:** Additional validated layouts (`Top and Bottom`, `Before and After`, `Side by Side`, `Smart Auto`), dynamic meme engine integration (`default: low`), smart zooms/annotations/transitions, audio management (`Smart Auto`, `Video A`, `Video B`, `Smart Switching`, `Muted`), and collapsible Advanced Settings.
- **Phase 6:** Apple Silicon M2 memory/cache optimization, bounded error recovery, checkpoint resumption, MP4 validation.
- **Phase 7:** Full end-to-end validation matrix across all source types, layouts, durations, error cases, and Create Clips regression tests.

Before starting each phase: reread `AGENTS.md`, `PROGRESS.md`, and `TEST_REPORT.md`.

After EVERY phase:
1. Run phase unit + integration tests and inspect actual FFprobe/frame outputs.
2. Run Create Clips regression tests.
3. Fix any failures before advancing.
4. Update `PROGRESS.md` and `TEST_REPORT.md`.

## 4. Honesty & Verification Reporting Standard
Every feature must be explicitly reported using one of:
- `VERIFIED` — real execution + objective validation passed against real or target inputs.
- `PARTIALLY VERIFIED` — technical pipeline verified (e.g., on synthetic footage or local fallback) while an external or real-footage condition remains untested.
- `UNVERIFIED` — not yet tested.
- `BLOCKED` — stopped by missing credentials, hardware/platform limit, or unavailable authorized footage.

Clearly distinguish calibration vs held-out evaluation sets, never mutate held-out labels to inflate accuracy, and explicitly disclose when evaluation labels were generated on synthetic footage.

## Optional Advanced AI Editing

- Keep the master switch independent and off by default on Create Clips and Compare. Standard jobs must skip the advanced pipeline.
- Default to Local Only. An enabled editing switch alone cannot grant cloud access. Keep job diagnostics private and retain the seven preset values as duration-scaled ceilings.
- Preserve Compare source timing and evidence. Only expose editing controls with a tested renderer path. Report separately on controlled fixtures, real footage, and external providers.

## YouTube Studio publishing

- Keep publishing separate from generation. Create Clips and Compare may retain an MP4 and prepare a deterministic local metadata draft. Google media transfer requires a fresh review tied to the file, metadata, destination, explicit audience and disclosure, visibility, and a user-initiated upload.
- Use official Google Desktop OAuth with a loopback callback, PKCE, browser-bound state, and narrowly scoped YouTube permissions. Store OAuth tokens and resumable session URLs in macOS Keychain. Keep local credentials, drafts, media, and history out of Git.
- Use official YouTube resumable uploads and provider-acknowledged byte progress. Resume the existing session and verify the returned ID and channel before reporting success. When completion is ambiguous, block replacement uploads of the same bytes to the same channel. Keep upload verification, processing, and visibility distinct.
- Default to Private. Respect channel or project restrictions and current API quotas. Keep the local MP4 and manual metadata-copy fallback available. Never enable billing or invoke Gemini, OpenAI, or any paid service for publishing or its metadata.
- Keep developer transport mocks test-only. Real account authorization and uploads require user action. Verify generated MP4 playback, both generation workflows, and existing Advanced AI Editing after integration changes.

## 5. GitHub Synchronization (Codex and Antigravity)

- This workflow applies after every completed feature, bug fix, or other project update. Both agents must use it before reporting completion. Open this repository as the workspace so these rules are loaded.
- Use `main` and the existing `origin` at `https://github.com/Akashvishwa29/-CLIPZY.git`. Preserve local and remote history. Never force push, rewrite published commits, discard work, or silently resolve conflicts.
- Review the status and full diff, including new files. Keep each commit scoped to the completed update. If unrelated work is present, preserve it and isolate the completed update before syncing. Run any applicable phase checks, regressions, or focused verification that the regular suite does not cover.
- Run `./scripts/sync-github.py -m "Describe the completed change"`. It checks the remote and staged diff, rejects ignored files, scans for secrets with Gitleaks, and runs the full pytest suite before committing or pushing. Keep provider keys, credentials, `.env` files, dependencies, models, generated media, caches, and temporary work out of Git. Never bypass a failed check.
- Report the tests, sync outcome, and verified GitHub commit. If authentication, conflicts, or a failed check prevent synchronization, report the exact blocker and preserve the local work. After fixing a blocker, retry with the script. If a commit already exists and the checkout is clean, retry without `-m`.

## Clipzy AI V2 phased development

- At the start of every coding session, read AGENTS.md, ROADMAP.md, PROGRESS.md, TEST_REPORT.md, and THIRD_PARTY_NOTICES.md. Preserve the existing feature-specific rules above. The V2 phase numbers refer to the roadmap below and are independent of the earlier Compare, Advanced Editing, and Studio rollouts.
- Work in the existing application. Inspect frontend, backend, persistence, and processing before changes. Keep working UI, APIs, and generation paths intact. Implement only missing or demonstrably better features.
- Prefer local processing on the MacBook Air M2. Require no paid APIs, tokens, or subscriptions. Keep credentials private. Identify live, cached, estimated, and fixture results explicitly. Record measured outputs and tests.
- Complete one phase at a time. Verify actual outputs, fix regressions, update PROGRESS.md and TEST_REPORT.md, create a recovery checkpoint, and use the GitHub sync procedure before advancing. Record the next exact step when ending an incomplete phase.
- Confirm rights explicitly before handling third-party footage. Require separate explicit approval before any actual publishing. Preserve manual MP4 export. Verify current official platform access and quotas before external integration. Inspect reference source, licenses, and asset rights before reuse. Never run reference setup instructions blindly.
- Proceed with routine in-scope work between phases. Ask for required authorization, credentials, permissions, large model downloads, destructive operations, or critical blockers.

## Continuation and handover

- Open the existing checkout at `/Users/av/Codes/Cliper`. Read ROADMAP.md, PROGRESS.md, and TEST_REPORT.md for the present V2 baseline and the recorded verification limits. Preserve any staged or working-tree changes before starting.
- The supplied phased brief is recorded in ROADMAP.md. The separately referenced 22-section V2 master specification was unavailable during the final audit. Reconcile it if supplied, without restarting completed work.
- Use the existing GitHub sync script for verified changes. Keep transport fixtures, recovery snapshots, account credentials, and generated assets in ignored `.work/`. Keep YouTube and Instagram publishing explicitly user-initiated.
