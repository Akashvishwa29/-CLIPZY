"""Audio extraction and Whisper transcription (MLX Whisper primary, faster-whisper fallback)."""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import unicodedata
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .config import ANALYSIS_CHUNK_SEC, RenderProfile
from .editing_job import record_job
from .env_probe import probe_environment

logger = logging.getLogger("clipper.transcribe")

CACHE_VERSION = 2

# Dictionary + phonetic fallback for converting Devanagari Hindi into casual Roman Hinglish.
_HINGLISH_COMMON: Dict[str, str] = {
    "मैं": "main", "मै": "main", "मुझे": "mujhe", "मेरा": "mera", "मेरी": "meri", "मेरे": "mere",
    "तू": "tu", "तुम": "tum", "तुम्हें": "tumhe", "तुम्हारा": "tumhara", "आप": "aap", "आपको": "aapko",
    "यह": "yeh", "ये": "ye", "इस": "is", "इसका": "iska", "वह": "woh", "वो": "wo", "उस": "us",
    "हम": "hum", "हमें": "hume", "हमारा": "hamara", "अपना": "apna", "अपने": "apne", "अपनी": "apni",
    "है": "hai", "हैं": "hain", "हूँ": "hoon", "हूं": "hoon", "हो": "ho", "था": "tha", "थी": "thi", "थे": "the",
    "रहा": "raha", "रहे": "rahe", "रही": "rahi", "कर": "kar", "करो": "karo", "किया": "kiya", "की": "ki",
    "गया": "gaya", "गई": "gayi", "गए": "gaye", "आया": "aaya", "देख": "dekh", "देखो": "dekho",
    "बोल": "bol", "बोलो": "bolo", "रुक": "ruk", "रुको": "ruko", "मार": "maar", "मारो": "maaro",
    "चल": "chal", "चलो": "chalo", "क्या": "kya", "क्यों": "kyun", "कैसे": "kaise", "कब": "kab",
    "कहाँ": "kahan", "कौन": "kaun", "में": "mein", "पे": "pe", "पर": "par", "से": "se", "को": "ko",
    "का": "ka", "के": "ke", "और": "aur", "या": "ya", "लेकिन": "lekin", "तो": "toh", "भी": "bhi", "ही": "hi",
    "हाँ": "haan", "हां": "haan", "नहीं": "nahi", "नही": "nahi", "मत": "mat", "बहुत": "bahut",
    "अच्छा": "accha", "सही": "sahi", "गलत": "galat", "जल्दी": "jaldi", "अभी": "abhi", "आज": "aaj",
    "यहाँ": "yahan", "वहाँ": "wahan", "सब": "sab", "कुछ": "kuch", "बस": "bas", "भाई": "bhai",
    "यार": "yaar", "अरे": "arey", "अबे": "abe", "ओए": "oye", "पता": "pata", "बंदा": "banda",
    "बंदे": "bande", "जीटीए": "GTA", "एफपीएस": "FPS", "गेम": "game", "किल": "kill", "पुलिस": "police", "गाड़ी": "gaadi",
}

_DEV_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
}
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "अं": "an", "अः": "ah",
}
_DEV_MATRAS = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n", "ः": "h",
}

_HINGLISH_PROMPT = (
    "Bhai yeh dekho kya scene hai! Arey ruk jao, police aa rahi hai, gaadi tez chalao. "
    "Main abhi game khel raha hoon, mast clip banega."
)


def has_devanagari(text: str) -> bool:
    return any(0x0900 <= ord(c) <= 0x097F for c in text)


def _transliterate_devanagari_word(word: str) -> str:
    if word in _HINGLISH_COMMON:
        return _HINGLISH_COMMON[word]
    chars = re.findall(r".़?", unicodedata.normalize("NFD", word))
    out: List[str] = []
    n = len(chars)
    for i, c in enumerate(chars):
        if c in _DEV_VOWELS:
            out.append(_DEV_VOWELS[c])
        elif c in _DEV_MATRAS:
            out.append(_DEV_MATRAS[c])
        elif c in _DEV_CONS:
            base = _DEV_CONS[c]
            nxt = chars[i + 1] if i + 1 < n else None
            if nxt == "्" or nxt in _DEV_MATRAS or nxt is None:
                out.append(base)
            else:
                out.append(base + "a")
        elif c == "्":
            continue
        elif c in ("।", "॥"):
            out.append(".")
        elif c in ("़", "\u200c", "\u200d"):
            continue
        elif c.isdecimal():
            out.append(str(unicodedata.decimal(c)))
        else:
            out.append(c)
    return "".join(out)


def to_hinglish(text: str) -> str:
    """Convert Devanagari tokens in `text` into Roman Hinglish while keeping English untouched."""
    if not text or not has_devanagari(text):
        return text
    tokens = re.findall(r"[\w\u0900-\u097F]+|[^\w\s]|\s+", text, re.UNICODE)
    out = []
    for tok in tokens:
        if has_devanagari(tok):
            out.append(_transliterate_devanagari_word(tok))
        else:
            out.append(tok)
    return "".join(out)


@dataclass
class WordTimestamp:
    word: str
    start: float
    end: float
    confidence: float = 1.0


@dataclass
class TranscriptSegment:
    text: str
    start: float
    end: float
    words: List[WordTimestamp]


@dataclass
class TranscriptionResult:
    segments: List[TranscriptSegment]
    language: str
    full_text: str
    backend: str
    model_name: str
    has_word_timestamps: bool


def extract_audio_wav(video_path: Path, wav_path: Path) -> Path:
    """Extract 16 kHz mono PCM16 WAV from `video_path`."""
    if wav_path.exists() and wav_path.stat().st_size > 44:
        return wav_path
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found in PATH")
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(wav_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if res.returncode != 0:
        raise RuntimeError(f"Audio extraction failed: {res.stderr.strip()}")
    return wav_path


def load_wav_float32(wav_path: Path) -> np.ndarray:
    with wave.open(str(wav_path), "rb") as w:
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def _collapse_hallucination_loops(words: List[WordTimestamp], max_run: int = 3) -> List[WordTimestamp]:
    out: List[WordTimestamp] = []
    run = 0
    for w in words:
        k = w.word.strip(".,!?।").lower()
        if out and k and k == out[-1].word.strip(".,!?।").lower():
            run += 1
            if run >= max_run:
                out[-1].end = max(out[-1].end, w.end)
                continue
        else:
            run = 0
        out.append(w)
    return out


_FASTER_MODEL_CACHE: Dict[str, Any] = {}


def _preferred_mlx_model(profile: RenderProfile, language_mode: str, ram_gb: float) -> tuple[str, str]:
    """Use the stronger multilingual model only when its files are already local."""
    repo = "mlx-community/whisper-small-mlx"
    if language_mode in ("hi", "hinglish") and ram_gb >= 12:
        from huggingface_hub import try_to_load_from_cache

        config = try_to_load_from_cache(repo, "config.json")
        weights = try_to_load_from_cache(repo, "weights.npz")
        if isinstance(config, str) and isinstance(weights, str) and Path(config).parent == Path(weights).parent:
            return repo, str(Path(config).parent)
    return profile.mlx_model_repo, profile.mlx_model_repo


def _cached_cpu_model(preferred: str) -> str:
    from faster_whisper.utils import download_model
    from huggingface_hub.errors import LocalEntryNotFoundError

    for name in dict.fromkeys((preferred, "tiny")):
        try:
            download_model(name, local_files_only=True)
        except LocalEntryNotFoundError:
            continue
        if name != preferred:
            record_job("warnings", f"Using cached {name} Whisper model because {preferred} is unavailable.", unique=True)
        return name
    return preferred


def _get_faster_whisper(model_name: str):
    if model_name not in _FASTER_MODEL_CACHE:
        from faster_whisper import WhisperModel

        record_job("models_loaded", f"faster-whisper:{model_name}", unique=True)
        logger.info("Loading faster-whisper '%s' (cpu, int8)", model_name)
        _FASTER_MODEL_CACHE[model_name] = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=2, num_workers=1)
    return _FASTER_MODEL_CACHE[model_name]


def _transcribe_chunk_mlx(
    chunk_audio: np.ndarray,
    model_repo: str,
    language: Optional[str],
    initial_prompt: Optional[str],
) -> Dict[str, Any]:
    import mlx_whisper

    kwargs: Dict[str, Any] = {
        "path_or_hf_repo": model_repo,
        "word_timestamps": True,
        "condition_on_previous_text": False,
        "task": "transcribe",
    }
    if language:
        kwargs["language"] = language
    if initial_prompt:
        kwargs["initial_prompt"] = initial_prompt
    record_job("models_loaded", f"mlx-whisper:{model_repo}", unique=True)
    return mlx_whisper.transcribe(chunk_audio, **kwargs)


def _transcribe_chunk_faster(
    chunk_audio: np.ndarray,
    model_name: str,
    language: Optional[str],
    initial_prompt: Optional[str],
) -> Dict[str, Any]:
    model = _get_faster_whisper(model_name)
    kwargs: Dict[str, Any] = {
        "beam_size": 1,
        "word_timestamps": True,
        "task": "transcribe",
        "vad_filter": True,
        "condition_on_previous_text": False,
    }
    if language:
        kwargs["language"] = language
    if initial_prompt:
        kwargs["initial_prompt"] = initial_prompt
    segs_iter, info = model.transcribe(chunk_audio, **kwargs)
    segs_out = []
    for s in segs_iter:
        segs_out.append({
            "text": s.text,
            "start": float(s.start),
            "end": float(s.end),
            "words": [
                {
                    "word": w.word,
                    "start": float(w.start),
                    "end": float(w.end),
                    "probability": float(getattr(w, "probability", 1.0)),
                }
                for w in (s.words or [])
            ],
        })
    return {"language": getattr(info, "language", language or "en"), "segments": segs_out}


def _load_cached_transcript(cache_path: Path, language_mode: str, model_key: str) -> Optional[TranscriptionResult]:
    if not cache_path.exists():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if data.get("cache_version") != CACHE_VERSION + (language_mode == "hinglish"):
            return None
        if data.get("language_mode") != language_mode or data.get("model_key") != model_key:
            return None
        segments = [
            TranscriptSegment(
                text=s["text"],
                start=s["start"],
                end=s["end"],
                words=[WordTimestamp(**w) for w in s.get("words", [])],
            )
            for s in data.get("segments", [])
        ]
        return TranscriptionResult(
            segments=segments,
            language=data.get("language", "en"),
            full_text=data.get("full_text", ""),
            backend=data.get("backend", "cached"),
            model_name=data.get("model_name", ""),
            has_word_timestamps=bool(data.get("has_word_timestamps", False)),
        )
    except Exception:
        return None


def transcribe_audio(
    wav_path: Path,
    cache_path: Path,
    profile: RenderProfile,
    language_mode: str = "auto",
    chunk_sec: float = ANALYSIS_CHUNK_SEC,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> TranscriptionResult:
    """
    Transcribe WAV audio in chunks with MLX Whisper (preferred on M2) or faster-whisper CPU INT8 fallback.
    language_mode: 'auto' | 'en' | 'hi' (Devanagari) | 'hinglish' (Roman script)
    """
    env = probe_environment()
    use_mlx = env.mlx_whisper_available
    backend = "mlx_whisper" if use_mlx else "faster_whisper"
    if use_mlx:
        model_name, mlx_source = _preferred_mlx_model(profile, language_mode, env.ram_gb)
    else:
        model_name = _cached_cpu_model(profile.faster_whisper_model)

    cached = _load_cached_transcript(cache_path, language_mode, f"{backend}:{model_name}")
    if cached is not None:
        logger.info("Loaded cached transcript from %s", cache_path)
        return cached

    samples = load_wav_float32(wav_path)
    sr = 16000
    total_sec = len(samples) / sr
    if total_sec < 0.2:
        return TranscriptionResult([], "en", "", backend, model_name, False)

    whisper_lang: Optional[str]
    prompt: Optional[str] = None
    romanize_hinglish = False
    if language_mode == "en":
        whisper_lang = "en"
    elif language_mode == "hi":
        whisper_lang = "hi"
    elif language_mode == "hinglish":
        whisper_lang = None  # allow auto-detect of Hindi/English mix, then transliterate any Devanagari
        prompt = _HINGLISH_PROMPT
        romanize_hinglish = True
    else:
        whisper_lang = None

    chunk_samples = int(chunk_sec * sr)
    num_chunks = max(1, int(np.ceil(len(samples) / chunk_samples)))
    all_segments: List[TranscriptSegment] = []
    detected_langs: List[str] = []

    for idx in range(num_chunks):
        s_idx = idx * chunk_samples
        e_idx = min(len(samples), (idx + 1) * chunk_samples)
        offset_sec = s_idx / sr
        chunk = samples[s_idx:e_idx]
        if float(np.mean(chunk ** 2)) < 1e-8:
            continue

        if on_progress:
            on_progress(idx / num_chunks, f"Transcribing chunk {idx + 1}/{num_chunks} ({backend})")

        raw: Dict[str, Any]
        if use_mlx:
            try:
                raw = _transcribe_chunk_mlx(chunk, mlx_source, whisper_lang, prompt)
            except Exception as exc:
                logger.warning("mlx_whisper failed (%s); falling back to faster-whisper", exc)
                use_mlx = False
                backend = "faster_whisper"
                model_name = _cached_cpu_model(profile.faster_whisper_model)
                raw = _transcribe_chunk_faster(chunk, model_name, whisper_lang, prompt)
        else:
            raw = _transcribe_chunk_faster(chunk, model_name, whisper_lang, prompt)

        chunk_lang = str(raw.get("language") or "en")
        detected_langs.append(chunk_lang)

        for seg in raw.get("segments", []):
            seg_start = round(offset_sec + float(seg.get("start", 0.0)), 2)
            seg_end = round(offset_sec + float(seg.get("end", 0.0)), 2)
            seg_text = str(seg.get("text") or "").strip()
            raw_words = seg.get("words") or []
            words: List[WordTimestamp] = []
            for w in raw_words:
                w_txt = str(w.get("word") or "").replace("\ufffd", "").strip()
                if not w_txt:
                    continue
                if romanize_hinglish or (language_mode == "auto" and has_devanagari(w_txt) and chunk_lang == "en"):
                    w_txt = to_hinglish(w_txt)
                local_start = float(w.get("start", seg.get("start", 0.0)))
                ws = round(offset_sec + local_start, 2)
                we = round(offset_sec + float(w.get("end", local_start + 0.1)), 2)
                if we < ws:
                    we = ws
                words.append(
                    WordTimestamp(
                        word=w_txt,
                        start=ws,
                        end=we,
                        confidence=round(float(w.get("probability", 1.0)), 2),
                    )
                )
            words = _collapse_hallucination_loops(words)
            if romanize_hinglish:
                seg_text = to_hinglish(seg_text)
            if words:
                seg_text = " ".join(w.word for w in words)
            if seg_text:
                all_segments.append(TranscriptSegment(text=seg_text, start=seg_start, end=seg_end, words=words))

    word_count = sum(len(s.words) for s in all_segments)
    has_words = word_count > 0
    primary_lang = detected_langs[0] if detected_langs else (whisper_lang or "en")
    full_text = " ".join(s.text for s in all_segments)

    result = TranscriptionResult(
        segments=all_segments,
        language=primary_lang,
        full_text=full_text,
        backend=backend,
        model_name=model_name,
        has_word_timestamps=has_words,
    )

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "cache_version": CACHE_VERSION + (language_mode == "hinglish"),
                "language_mode": language_mode,
                "model_key": f"{backend}:{model_name}",
                "language": result.language,
                "backend": result.backend,
                "model_name": result.model_name,
                "has_word_timestamps": result.has_word_timestamps,
                "full_text": result.full_text,
                "segments": [
                    {
                        "text": s.text,
                        "start": s.start,
                        "end": s.end,
                        "words": [asdict(w) for w in s.words],
                    }
                    for s in result.segments
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return result


def transcribe_audio_windows(
    wav_path: Path,
    windows: List[tuple[float, float]],
    cache_path: Path,
    profile: RenderProfile,
    language_mode: str = "auto",
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> TranscriptionResult:
    """
    Transcribe only selected candidate `(start, end)` time windows on very long streams,
    preserving exact global stream timestamps and caching the combined result.
    """
    env = probe_environment()
    use_mlx = env.mlx_whisper_available
    backend = "mlx_whisper" if use_mlx else "faster_whisper"
    if use_mlx:
        model_name, mlx_source = _preferred_mlx_model(profile, language_mode, env.ram_gb)
    else:
        model_name = _cached_cpu_model(profile.faster_whisper_model)

    cached = _load_cached_transcript(cache_path, language_mode, f"{backend}:{model_name}:win")
    if cached is not None:
        return cached

    samples = load_wav_float32(wav_path)
    sr = 16000
    whisper_lang = "en" if language_mode == "en" else ("hi" if language_mode == "hi" else None)
    prompt = _HINGLISH_PROMPT if language_mode == "hinglish" else None
    romanize = language_mode == "hinglish"

    all_segments: List[TranscriptSegment] = []
    detected_langs: List[str] = []

    for idx, (w_start, w_end) in enumerate(windows):
        s_idx = max(0, int(w_start * sr))
        e_idx = min(len(samples), int(w_end * sr))
        if e_idx - s_idx < sr:
            continue
        if on_progress:
            on_progress(idx / max(1, len(windows)), f"Transcribing highlight window {idx + 1}/{len(windows)}")
        chunk = samples[s_idx:e_idx]
        if use_mlx:
            try:
                raw = _transcribe_chunk_mlx(chunk, mlx_source, whisper_lang, prompt)
            except Exception as exc:
                logger.warning("mlx_whisper failed (%s); falling back to faster-whisper", exc)
                use_mlx = False
                backend = "faster_whisper"
                model_name = _cached_cpu_model(profile.faster_whisper_model)
                raw = _transcribe_chunk_faster(chunk, model_name, whisper_lang, prompt)
        else:
            raw = _transcribe_chunk_faster(chunk, model_name, whisper_lang, prompt)

        chunk_lang = str(raw.get("language") or "en")
        detected_langs.append(chunk_lang)
        offset_sec = s_idx / sr
        for seg in raw.get("segments", []):
            seg_start = round(offset_sec + float(seg.get("start", 0.0)), 2)
            seg_end = round(offset_sec + float(seg.get("end", 0.0)), 2)
            seg_text = str(seg.get("text") or "").strip()
            words: List[WordTimestamp] = []
            for w in seg.get("words") or []:
                w_txt = str(w.get("word") or "").replace("\ufffd", "").strip()
                if not w_txt:
                    continue
                if romanize or (language_mode == "auto" and has_devanagari(w_txt) and chunk_lang == "en"):
                    w_txt = to_hinglish(w_txt)
                local_start = float(w.get("start", seg.get("start", 0.0)))
                ws = round(offset_sec + local_start, 2)
                we = round(offset_sec + float(w.get("end", local_start + 0.1)), 2)
                words.append(WordTimestamp(word=w_txt, start=ws, end=max(ws, we), confidence=round(float(w.get("probability", 1.0)), 2)))
            words = _collapse_hallucination_loops(words)
            if romanize:
                seg_text = to_hinglish(seg_text)
            if words:
                seg_text = " ".join(w.word for w in words)
            if seg_text:
                all_segments.append(TranscriptSegment(text=seg_text, start=seg_start, end=seg_end, words=words))

    all_segments.sort(key=lambda s: s.start)
    result = TranscriptionResult(
        segments=all_segments,
        language=detected_langs[0] if detected_langs else (whisper_lang or "en"),
        full_text=" ".join(s.text for s in all_segments),
        backend=backend,
        model_name=model_name,
        has_word_timestamps=sum(len(s.words) for s in all_segments) > 0,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "cache_version": CACHE_VERSION + (language_mode == "hinglish"),
                "language_mode": language_mode,
                "model_key": f"{backend}:{model_name}:win",
                "language": result.language,
                "backend": result.backend,
                "model_name": result.model_name,
                "has_word_timestamps": result.has_word_timestamps,
                "full_text": result.full_text,
                "segments": [
                    {"text": s.text, "start": s.start, "end": s.end, "words": [asdict(w) for w in s.words]}
                    for s in result.segments
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return result
