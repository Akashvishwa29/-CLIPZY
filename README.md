# Clipzy AI

Clipzy AI, also called AI Viral Clipper, is a local macOS app for turning long gameplay recordings into vertical shorts. It runs in your browser on Apple Silicon and exports MP4 files ready to preview and download.

## What it does

| Workflow | Features |
| --- | --- |
| **Create Clips** | Find highlights in a local recording or an authorized YouTube replay. Choose the clip count and duration, then apply automatic vertical framing, captions, and optional zooms, memes, and sound effects. |
| **Compare** | Match and synchronize moments from two sources. Choose Top and Bottom, Before and After, Side by Side, or Smart Auto. Control the clip count, duration, captions, and which source audio is used. |
| **Generated Clips** | Preview and download clips from the current session. Filter the gallery to All Clips, Viral Clips, or Comparison Clips. |
| **YouTube Studio** | Retain generated MP4s for review, draft metadata locally, and optionally upload to an authorized YouTube channel. |

Both workflows support English, Hindi, and Hinglish captions. Compare defaults to Hinglish. MP4 exports use H.264/AAC at 30 fps, with 1080 × 1920 as the default and a 720 × 1280 low-resource option. Advanced AI Editing is independently opt-in for each workflow, with presets and Local Only processing by default.

## Install on macOS

The project targets Apple Silicon Macs and was developed on an M2. Install [Homebrew](https://brew.sh/) and run the following in Terminal. If you already have the project folder, run `./install_mac.sh` and `./run_mac.sh` from that folder after installing the prerequisites.

```bash
brew install python@3.11 ffmpeg
git clone https://github.com/Akashvishwa29/-CLIPZY.git clipzy-ai
cd clipzy-ai
./install_mac.sh
./run_mac.sh
```

The installer creates a `.venv` and installs the Python dependencies. The launcher opens [http://127.0.0.1:8765](http://127.0.0.1:8765). You can also double-click `Start AI Viral Clipper.command`. The first transcription run may need internet access to download Whisper weights. The app can process local files offline once the required models are cached.

## Use the browser app

1. **Create Clips.** Open Create Clips and select a local video or paste an authorized YouTube replay URL. Set the quantity and duration, then select **Generate Clips**. In **Advanced Settings**, use **Clipping mode** to prioritize Viral Moments, group related speech with Theme-Based, or assemble a Story Mode sequence around a detected highlight. Smart Auto is the default. The speech-based modes may return fewer clips when there are too few distinct excerpts.
2. **Compare.** Open Compare and provide Video A and Video B. Each source can be a local video or an authorized YouTube replay URL. Choose the layout, quantity, and duration, then select **Generate Comparison Clips**.
3. **Preview and download.** Review the results in Generated Clips and download the MP4s you want before ending the session. Browser previews use temporary session storage.

YouTube URL retrieval requires internet access and provider permission. Clipzy stops on a bot challenge, account requirement, or provider restriction. The macOS and Vercel environments both pin yt-dlp `2026.11.23`. [Stable release](https://github.com/yt-dlp/yt-dlp/releases/tag/2026.11.23)

If a URL is blocked, use your original MP4 or an authorized copy from the rights holder. For a video you uploaded, sign in directly in YouTube Studio, choose **Content**, open the video’s menu, and choose **Download** when available. Clipzy never reads or imports browser cookies. [YouTube Studio download instructions](https://support.google.com/youtube/answer/56100)

For local processing, run `./run_mac.sh` from the Clipzy folder on your Mac. Open **Upload Video** in Create Clips or on either Compare source card and select the MP4. Vercel browser uploads are limited to 4 MB total per request in Clipzy. The local app handles larger inputs.

## YouTube Studio publishing

Save a static PNG under **Channel watermark PNG** for the active channel. The preview shows the saved logo. In Create Clips or Compare, select **Apply [channel] watermark** to burn that logo into the MP4. The default is the upper-right corner. You can change its corner, width and opacity with the placement preview or remove it from the active profile. The checkbox starts off for each channel. Rendering the logo is a local operation.

Clipzy prepares a local title, description, hashtags, search tags, and category when a Create Clips or Compare render completes. Select **Review & Upload** from a generated clip, or find it in [YouTube Studio](http://127.0.0.1:8765/youtube). Edit or regenerate the draft in English, Hindi, or Roman Hinglish. Studio keeps its copy under the ignored `.work/youtube-studio/` directory, including after you clear a generation session or restart the app. **Remove Studio copy** frees local space and retains completed upload receipts.

### One-time Google setup

1. Open a Google Cloud project you control and enable **YouTube Data API v3**. [API Library](https://console.cloud.google.com/apis/library/youtube.googleapis.com)
2. Configure Google Auth Platform branding, audience, and data access. If the project is in Testing, add the Google account you plan to use as a test user. Clipzy requests `youtube.upload` for uploads and `youtube.readonly` to identify the channel and verify uploaded videos. [Google Auth Platform](https://console.cloud.google.com/auth/overview)
3. Create an OAuth client of type **Desktop app**. Save the downloaded JSON as `.work/youtube-credentials.json` in the Clipzy repository. To keep the file elsewhere, set `CLIPZY_YOUTUBE_CREDENTIALS` to its absolute path before launching. Keep the file private, for example with `chmod 600 .work/youtube-credentials.json`. [Google Desktop OAuth guide](https://developers.google.com/identity/protocols/oauth2/native-app)
4. Open Clipzy using its `http://127.0.0.1` URL. In **YouTube Studio**, review the privacy terms, click **Connect YouTube Account**, and grant the requested permissions through Google. Pick the intended channel during Google sign-in if offered. Use **Connect another channel** to save a second authorization, then pick the **Active channel**. Changing channels clears any outstanding upload review confirmation. Clipzy uses a PKCE loopback callback and the macOS login Keychain. Google may require renewed consent when a Testing grant expires.

### Review and upload

- Review the preview and destination. Choose audience and applicable altered-content disclosure and set visibility. Private is the default. Confirm your review and press **Upload to YouTube**. Editing the review resets approval.
- The queue processes explicitly approved uploads one at a time and shows the bytes acknowledged by YouTube. Pause an upload, then reopen its saved review to resume. If the final response is lost, Clipzy checks the existing session. If the session can no longer establish what happened, check for the original video in YouTube Studio. Clipzy blocks a replacement for the same MP4 and channel in that case.
- **Upload history** displays the verified video link, requested and actual visibility, and the available YouTube processing status. Select **Check YouTube status** for updated data. Clipzy clears cached YouTube account and video data on disconnect or when it ages out without refresh, while keeping a local duplicate-prevention record. Disconnecting revokes the app authorization. Remove Google permissions independently in your [Google Account](https://security.google.com/settings/security/permissions).
- When API upload is unavailable, use **Download MP4**, copy the editable metadata, and open the official YouTube Studio from the manual upload section.

Metadata and publishing use no AI service. Uploading uses Google OAuth and YouTube Data API v3 within the project's current allocation. A quota error pauses pending transfers. Clipzy does not enable billing or request quota increases. Google documents a dedicated upload bucket, so consult your project quota page for current limits. Google's November 2026 update removed the blanket private-only rule for unverified projects. Clipzy reports restrictions the API returns. If you know a project must use private visibility, add `"clipzy_private_only": true` at the top level of its local OAuth JSON. [Quota calculator](https://developers.google.com/youtube/data/determine_quota_cost), [YouTube API revision history](https://developers.google.com/youtube/data/revision_history)

YouTube describes square or vertical videos up to three minutes as eligible for Shorts under its current rules. YouTube determines classification, processing and playback availability. Review your rights to the footage and included audio and effects before uploading. [YouTube Shorts eligibility](https://support.google.com/youtube/answer/15424877)

## Direct YouTube research

In Trend Radar, select a region and click **Research on YouTube**. Use a topic to see recent search results ordered by views. Leave the topic empty to see YouTube's regional popularity chart. Results are raw YouTube observations and appear separately from Clipzy's independently scored public feeds.

Use a connected YouTube Studio channel or set `CLIPZY_YOUTUBE_RESEARCH_API_KEY` to a restricted YouTube Data API v3 key in the local server environment. Keep the key out of Git. The application caps research requests locally and caches recent observations. This uses read-only API operations. The public RSS radar and local clipping workflows also work without a YouTube credential. [Search documentation](https://developers.google.com/youtube/data/reference/rest/v3/search/list) · [Chart documentation](https://developers.google.com/youtube/data/reference/rest/v3/videos/list) · [Quota calculator](https://developers.google.com/youtube/data/determine_quota_cost)

## Use the command line

```bash
source .venv/bin/activate
python -m clipper.cli --probe
python -m clipper.cli "/path/to/gameplay.mp4" --language hinglish --low-resource
```

The CLI saves MP4s under `~/Movies/AI_Viral_Clips/Project_NNN/` by default. Use `--output-dir` to choose a different folder.

## Optional providers

Local processing works without API keys. For optional Hybrid AI requests, configure `GEMINI_API_KEY`, `VLIPSY_API_KEY`, or `GIPHY_API_KEY` in your shell environment or a private `.env` in the project folder. When provider access is unavailable, the app can use local matching, factual comparison captions, and local reaction assets.

## Technology stack

| Layer | Tools |
| --- | --- |
| Local web app | Python 3.11, FastAPI, Uvicorn, vanilla HTML/CSS/JavaScript |
| Media analysis and export | FFmpeg, FFprobe, OpenCV, NumPy, Pillow, VideoToolbox with `libx264` fallback |
| Transcription and ingest | MLX Whisper with a faster-whisper CPU fallback, yt-dlp for supported replays |
| Optional services | Google Gemini, Vlipsy, and GIPHY |

## Tests

Run `python -m pytest tests` from the activated virtual environment. The [test report](TEST_REPORT.md) records controlled render and matching results and identifies the real-footage and live-provider scenarios still awaiting validation.

## Sync changes to GitHub

Codex and Antigravity follow the shared workflow in [AGENTS.md](AGENTS.md) after completed updates. For manual changes, review `git status` and the diff, including any new files. Install the project dependencies and Gitleaks (`brew install gitleaks`), and authenticate Git with write access to this repository. Then run:

```bash
./scripts/sync-github.py -m "Describe your completed update"
```

The script stages the reviewed update, scans for secrets, runs the full test suite, and verifies that GitHub `main` matches the pushed commit. A clean checkout that is only behind is fast-forwarded. Divergence or a mix of staged and unstaged changes stops the workflow for review. If tests or a scan fail, review `git status`; the staged update is kept for repair. When a local commit is already ready to retry, run `./scripts/sync-github.py`.
