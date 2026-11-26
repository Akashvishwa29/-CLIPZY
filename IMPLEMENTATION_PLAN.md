# IMPLEMENTATION_PLAN.md — Clipzy AI Comparison Engine Architecture

## Reusable Modules Already Audited (Phase 0)
- `clipper/config.py`, `clipper/env_probe.py`: Apple Silicon M2 probes (`h264_videotoolbox`, `mlx-whisper`, `faster-whisper`), FFmpeg capabilities (no `libass`/`drawtext` -> use Pillow RGBA PNG + FFmpeg `overlay`), secure env reading.
- `clipper/ingest.py`: YouTube replay validation & `yt-dlp` section fetching, local FFprobe metadata probing, cancellation support.
- `clipper/transcribe.py`: Chunked 16 kHz speech transcription (`mlx-whisper` + `faster-whisper`) + Devanagari-to-Roman Hinglish transliteration.
- `clipper/analyze.py`: Chunked audio energy/delta/hype, FFmpeg grayscale motion/dark/scene-cut analysis, speech excitement scoring.
- `clipper/captions.py`: Multi-style RGBA PNG caption tracks (`gaming`, `bold`, `karaoke`, `minimal`) via `ffconcat` overlay.
- `clipper/effects.py`, `clipper/assets_gen.py`, `clipper/render.py`: Zoom curves, screen shake, audio `alimiter` + `loudnorm`, meme/SFX rendering.
- `clipper/meme_providers.py`, `clipper/meme_history.py`, `clipper/meme_ranker.py`: Multi-source meme engine + deduplication history.
- `clipper/gemini_assist.py`: Runtime-verified `google-genai` client with quota cooldown & local fallback.
- `clipper/web.py`, `static/`: FastAPI backend bound to `127.0.0.1:8765`, ephemeral session downloads, dark/purple design tokens (`#090B12`, `#10131E`, `#161A28`, `#8B5CF6`, `#6366F1`).

## New Comparison Modules to Build Sequentially
1. **Phase 1 — `clipper/compare_render.py`:**
   - Dedicated FFmpeg comparison composer starting with `top_bottom` (and prepared for Phase 5 `before_after`, `side_by_side`, `smart_auto`).
   - Preserves exact aspect ratios without stretching (aspect-fit / clean crop+pad inside stacked 9:16 panels), renders permanent top/bottom game label banners (`GTA V` / `GTA VI` / custom editable names) + readable captions via Pillow RGBA overlays, muxes selectable audio (`auto`, `video_a`, `video_b`, `switch`, `muted`), enforces exact duration, H.264/AAC, 30 FPS, `1080x1920` default and `720x1280` low-resource mode.
2. **Phase 2 — `clipper/compare_analyze.py` & `clipper/compare_match.py`:**
   - Dual chunked source analyzer building timestamped cached event indices (keyframes, HSV/edge/structural visual descriptors, spatial/color/motion patterns, audio impact features, camera cues, transcript snippets, gameplay event category tags).
   - Multi-factor semantic matcher (category agreement + motion/audio profile similarity + visual descriptor similarity + transcript overlap + camera/environment cues) rejecting same-timestamp bias, overlaps, and low-confidence matches.
   - Event-anchor synchronization (`anchor_a`, `anchor_b`, offset calculation) targeting `<= 0.5s` alignment error on abrupt events and action-boundary matching on gradual motion events.
   - Strict calibration vs held-out evaluation harness in tests (`>= 80%` precision/recall targets on labeled synthetic/authorized sets, honest disclosure of synthetic limitations).
   - Single-source-of-truth quantity (`1, 3, 5, 10, 15, auto <=10, custom 1-30`) & duration (`15, 30, 40, 50, 60, auto 30-50s, custom 15-90s`) selection with no filler.
3. **Phase 3 — Dedicated Compare UI & Backend APIs (`/compare`, `/api/compare/*`):**
   - Separate sidebar nav entry (**Compare**) + `/compare` SPA route support in `clipper/web.py` & `static/`.
   - Independent Video A & Video B cards (editable game name, YouTube URL + Paste/Clear, local upload/drag-drop/Finder pick, real probed title/duration/resolution/status), category selector (strictly engine-backed categories), layout selector, quantity/duration single-source-of-truth controls, live summary, real processing stages, cancel support, inline Compare gallery, and `Generated Clips` filter (`All Clips`, `Viral Clips`, `Comparison Clips`).
4. **Phase 4 — `clipper/compare_ai.py` (Evidence-Based Multimodal Differences & Hinglish Captions):**
   - Optional keyframe-pair + metadata analysis via runtime-verified Gemini (`gemini_assist`) constrained to observable evidence + timestamp checks, paired with deterministic neutral factual fallback captions (`default: hinglish`, supporting `en`, `hi`, `hinglish`, `auto`).
5. **Phase 5 — Extended Layouts, Effects, Meme Engine & Smart Audio Mixing:**
   - Validate `before_after`, `side_by_side`, and `smart_auto` individually with real FFprobe + frame tests before exposing them.
   - Smart zooms, targeted highlight circles/arrows on verified visual anchors, freeze frames, contextual transitions, `Low`-default dynamic memes, audio ducking & smart audio switching, and full Compare Advanced Settings.
6. **Phase 6 & Phase 7 — M2 Optimization, Recovery & Complete Validation Matrix:**
   - Per-clip checkpoints & analysis caching, bounded retries, low-resource memory caps, and exhaustive Phase 7 validation suite + Create Clips regression verification.

## Optional Advanced AI Editing upgrade

1. Baseline existing Create Clips and Compare and archive the source.
2. Wire independent opt-in controls, validated job settings and local processing policy.
3. Add caption and audio rendering improvements to the existing renderers. Preserve gameplay aspect ratio and comparison timing.
4. Plan contextual effects within preset budgets and validate decisions before rendering.
5. Verify all four routes, inspect representative local outputs, document remaining quality limits and launch.

### Delivered scope and remaining validation

The existing UI routes and renderers carry the upgrade. Shared editing settings, effect ceilings, validation and diagnostics live in `clipper/advanced_editing.py` and `clipper/editing_job.py`. The Compare matcher stays independent. Effects requiring temporal reconstruction, including editorial pause removal, freeze frames and speed ramps, are outside the verified options. Final verification uses controlled local media, separate caption-vs-transcription measurements, and actual visual-onset checks for simultaneous Compare layouts. Real gameplay, YouTube and production provider coverage remain dependent on authorized inputs and credentials.
