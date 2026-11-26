# Clipzy AI

Clipzy AI, also called AI Viral Clipper, is a local macOS app for turning long gameplay recordings into vertical shorts. It runs in your browser on Apple Silicon and exports MP4 files ready to preview and download.

## What it does

| Workflow | Features |
| --- | --- |
| **Create Clips** | Find highlights in a local recording or an authorized YouTube replay. Choose the clip count and duration, then apply automatic vertical framing, captions, and optional zooms, memes, and sound effects. |
| **Compare** | Match and synchronize moments from two sources. Choose Top and Bottom, Before and After, Side by Side, or Smart Auto. Control the clip count, duration, captions, and which source audio is used. |
| **Generated Clips** | Preview and download clips from the current session. Filter the gallery to All Clips, Viral Clips, or Comparison Clips. |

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

1. **Create Clips.** Open Create Clips and select a local video or paste an authorized YouTube replay URL. Set the quantity and duration, then select **Generate Clips**.
2. **Compare.** Open Compare and provide Video A and Video B. Each source can be a local video or an authorized YouTube replay URL. Choose the layout, quantity, and duration, then select **Generate Comparison Clips**.
3. **Preview and download.** Review the results in Generated Clips and download the MP4s you want before ending the session. Browser previews use temporary session storage.

YouTube retrieval requires internet access. If a replay is inaccessible, use a local copy you are authorized to process.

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
