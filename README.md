# AI Viral Clipper (Apple Silicon M2 Edition)

Local, privacy-first pipeline that turns long gameplay recordings and authorized YouTube replay videos into ready-to-publish **30–50s 9:16 vertical MP4 clips** with synchronized AI captions (English, Hindi Devanagari, and Hinglish), event-based zooms, original reaction meme overlays, and speech-ducked sound effects.

## Features
- **Apple Silicon Native (ARM64)**: Uses `mlx-whisper` (Apple Metal GPU) and `h264_videotoolbox` hardware encoding when available, with automatic fallback to `faster-whisper` (CPU INT8) and `libx264`.
- **Full-Video Chunked Analysis**: Scans the entire recording in 5-minute chunks combining audio energy, silence-to-action surges, spectral vocal hype, visual motion, scene cuts, and speech signals.
- **Vertical Layout & Burned-In Captions**: Automatically places detected streamer facecams above gameplay (`split_cam`), crops single speakers, or preserves full gameplay over a blurred background (`blurred_fit`). Renders crisp word-highlighted RGBA caption overlays cleanly even when FFmpeg lacks `libass`.
- **Event-Based Effects & Internal EDL**: Synchronizes punch-in/impact zooms, original local meme graphics (`assets/memes/`), and synthesized SFX (`assets/sfx/`) with speech ducking and anti-clipping loudness normalization. Saves reproducible `edl.json` inside `.work/` (never cluttering your final MP4 folder).
- **Optional Gemini Assist**: If `GEMINI_API_KEY` is set in `.env` or environment variables, verifies supported Gemini models at runtime to refine clip scoring; works 100% locally without any API key.
- **Web App Ephemeral Download Mode**: When using `http://127.0.0.1:8765`, generated clips stay in temporary session storage so you can preview and download only what you want in your browser; closing the app automatically deletes all temporary clips and downloaded source caches so your Mac storage stays free.
- **CLI Output**: Running `python -m clipper.cli ...` saves `.mp4` files inside `~/Movies/AI_Viral_Clips/Project_NNN/` (unless `--output-dir` is given).

## Quick Start (macOS)
1. Double-click **`Start AI Viral Clipper.command`** (or run `./run_mac.sh` in Terminal).
2. Your browser opens **`http://127.0.0.1:8765`**.
3. Paste an authorized YouTube replay URL **or** select/browse a local video (`.mp4`, `.mov`, `.mkv`, `.webm`), then click **Generate Clips**.
4. Download the finished MP4s right from the browser. When you close the app (`Ctrl+C` / quit), all temporary clips and source caches are removed automatically.

## CLI Usage
```bash
source .venv/bin/activate

# Inspect detected hardware, FFmpeg filters/encoders, and Whisper backend
python -m clipper.cli --probe

# Standard 1080x1920 vertical MP4 generation
python -m clipper.cli /path/to/gameplay.mp4

# Low-resource mode (720x1280 MP4, whisper-tiny, lower memory/CPU usage)
python -m clipper.cli /path/to/gameplay.mp4 --low-resource

# Explicit caption language mode: auto | en | hi | hinglish
python -m clipper.cli /path/to/gameplay.mp4 --language hinglish
```

## Optional Gemini Configuration
Create `.env` in the project root (never committed or logged):
```env
GEMINI_API_KEY=your_key_here
```

## Troubleshooting
- **First run model download**: Whisper weights (`whisper-small-mlx` ~480 MB, `whisper-tiny-mlx` ~75 MB) are cached under `~/.cache/huggingface/`.
- **YouTube download errors**: Only public/authorized replay URLs are supported (no DRM bypass or live recording). If a URL fails, use a local video file.
