"""Chunked dual-source gameplay event indexer for Compare (low-RAM proxy, cached)."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

from .analyze import _compute_audio_signals
from .config import ANALYSIS_CHUNK_SEC, DEFAULT_WORK_ROOT, RenderProfile
from .transcribe import TranscriptionResult, extract_audio_wav, load_wav_float32, transcribe_audio

logger = logging.getLogger("clipper.compare_analyze")

# Supported Compare categories directly backed by our multimodal analysis engine
SUPPORTED_COMPARE_CATEGORIES: List[Dict[str, str]] = [
    {"id": "auto", "label": "Auto (Best Matches)"},
    {"id": "vehicle_physics", "label": "Vehicle Physics"},
    {"id": "vehicle_damage", "label": "Vehicle Damage & Crashes"},
    {"id": "police_behaviour", "label": "Police Behaviour"},
    {"id": "npc_behaviour", "label": "NPC Behaviour"},
    {"id": "water_physics", "label": "Water Physics"},
    {"id": "character_animations", "label": "Character Animations"},
    {"id": "weather_and_lighting", "label": "Weather & Lighting"},
    {"id": "combat", "label": "Combat & Action"},
    {"id": "destruction", "label": "Destruction & Explosions"},
    {"id": "environment", "label": "Environment & Map Detail"},
    {"id": "graphics_and_realism", "label": "Graphics & Realism"},
    {"id": "small_gameplay_details", "label": "Small Gameplay Details"},
]
VALID_COMPARE_CATEGORY_IDS = {c["id"] for c in SUPPORTED_COMPARE_CATEGORIES}

_CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "vehicle_damage": ["crash", "wreck", "smash", "dent", "collide", "impact", "bumper", "damage", "flip"],
    "destruction": ["explosion", "explode", "boom", "blast", "fire", "blow", "helicopter", "destroy", "fireball"],
    "police_behaviour": ["police", "cops", "siren", "chase", "wanted", "arrest", "busted", "pursuit"],
    "water_physics": ["swim", "swimming", "water", "ocean", "beach", "wave", "splash", "river", "boat", "dive"],
    "weather_and_lighting": ["rain", "storm", "lightning", "sunset", "night", "neon", "lighting", "puddle", "reflection"],
    "vehicle_physics": ["car", "drive", "driving", "drift", "stunt", "ramp", "jump", "speed", "suspension", "bike"],
    "character_animations": ["walk", "walking", "run", "running", "sprint", "climb", "ragdoll", "fall", "animation"],
    "npc_behaviour": ["npc", "pedestrian", "crowd", "talk", "greeting", "traffic", "ai", "reaction"],
    "combat": ["shoot", "gun", "combat", "fight", "punch", "headshot", "reload", "battle", "weapon"],
    "environment": ["city", "street", "alley", "beach", "mountain", "building", "world", "traffic", "map"],
    "graphics_and_realism": ["graphics", "realism", "shadow", "reflection", "texture", "detail", "draw"],
    "small_gameplay_details": ["detail", "mirror", "seatbelt", "footprint", "shell", "glass", "realism"],
}


@dataclass
class CompareEvent:
    event_id: str
    source_tag: str  # "A" | "B"
    start: float
    end: float
    anchor_time: float
    anchor_kind: str  # "abrupt" | "gradual"
    category: str
    tags: List[str] = field(default_factory=list)
    visible_objects: List[str] = field(default_factory=list)
    character_action: str = ""
    motion_mean: float = 0.0
    motion_peak: float = 0.0
    motion_burst_ratio: float = 1.0
    audio_peak: float = 0.0
    audio_jump: float = 0.0
    visual_signature: List[float] = field(default_factory=list)  # compact normalized descriptor
    edge_density: float = 0.0
    brightness: float = 0.0
    water_share: float = 0.0
    fire_share: float = 0.0
    perspective: str = "gameplay_wide"
    transcript: str = ""
    keyframes: List[str] = field(default_factory=list)
    evidence: str = ""
    confidence: float = 0.6

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _refine_abrupt_anchor(
    video_path: Path,
    wav_path: Optional[Path],
    approx_t: float,
    video_duration: float,
) -> float:
    """
    Pinpoint abrupt impact/explosion onset within ~0.1s using 20fps frame diffs + 40ms audio RMS.
    """
    win_s = max(0.0, approx_t - 1.5)
    win_e = min(video_duration, approx_t + 1.5)
    dur = win_e - win_s
    if dur < 0.4:
        return round(approx_t, 3)

    best_v_t: Optional[float] = None
    best_v_score = 0.0

    # Sample at 20 FPS over the tiny 3s window (super fast & low RAM)
    w, h = 160, 90
    fps = 20.0
    cmd = [
        "ffmpeg", "-v", "error", "-ss", f"{win_s:.3f}", "-t", f"{dur:.3f}",
        "-i", str(video_path), "-an", "-sn",
        "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=30)
    if res.returncode == 0 and res.stdout:
        fb = w * h
        nf = len(res.stdout) // fb
        diffs: List[float] = []
        prev: Optional[np.ndarray] = None
        for idx in range(nf):
            fr = np.frombuffer(res.stdout[idx * fb : (idx + 1) * fb], dtype=np.uint8).astype(np.int16)
            if prev is not None:
                diffs.append(float(np.mean(np.abs(fr - prev))))
            else:
                diffs.append(0.0)
            prev = fr
        if diffs:
            arr = np.array(diffs, dtype=np.float32)
            # Detect onset jump: first frame exceeding 55% of max spike above local median
            med = float(np.median(arr))
            mx = float(np.max(arr))
            if mx > med + 4.0:
                thresh = med + 0.55 * (mx - med)
                above = np.where(arr >= thresh)[0]
                if len(above) > 0:
                    peak_idx = int(above[0])
                    best_v_t = win_s + peak_idx / fps
                    best_v_score = mx - med

    best_a_t: Optional[float] = None
    if wav_path and wav_path.exists():
        samples = load_wav_float32(wav_path)
        sr = 16000
        step = int(0.04 * sr)  # 40ms hops
        s_i = max(0, int(win_s * sr))
        e_i = min(len(samples), int(win_e * sr))
        seg = samples[s_i:e_i]
        n_hops = len(seg) // step
        if n_hops >= 4:
            rms = np.sqrt(np.mean(seg[: n_hops * step].reshape(n_hops, step) ** 2, axis=1) + 1e-12)
            a_med = float(np.median(rms))
            a_mx = float(np.max(rms))
            if a_mx > a_med * 1.6 and a_mx > 0.03:
                thresh = a_med + 0.55 * (a_mx - a_med)
                hits = np.where(rms >= thresh)[0]
                if len(hits) > 0:
                    best_a_t = win_s + int(hits[0]) * 0.04

    if best_v_t is not None and best_a_t is not None and abs(best_v_t - best_a_t) <= 0.6:
        # Combine visual impact & audio transient onset cleanly
        return round(0.6 * best_v_t + 0.4 * best_a_t, 3)
    if best_v_t is not None and best_v_score > 6.0:
        return round(best_v_t, 3)
    if best_a_t is not None:
        return round(best_a_t, 3)
    return round(approx_t, 3)


def _extract_visual_features_for_window(
    video_path: Path,
    timestamps: List[float],
    kf_dir: Path,
    prefix: str,
) -> Dict[str, Any]:
    """Decode keyframe BGR snapshots around an event to extract color/edge/environment cues."""
    hists: List[np.ndarray] = []
    edge_vals: List[float] = []
    bright_vals: List[float] = []
    water_vals: List[float] = []
    fire_vals: List[float] = []
    saved_paths: List[str] = []

    kf_dir.mkdir(parents=True, exist_ok=True)
    for idx, ts in enumerate(timestamps):
        cmd = [
            "ffmpeg", "-v", "error", "-ss", f"{max(0.0, ts):.2f}", "-i", str(video_path),
            "-frames:v", "1", "-vf", "scale=320:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-",
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=15)
        if res.returncode != 0 or not res.stdout:
            continue
        arr = np.frombuffer(res.stdout, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None:
            continue

        kf_path = kf_dir / f"{prefix}_kf{idx}.jpg"
        cv2.imwrite(str(kf_path), bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        saved_paths.append(str(kf_path))

        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [12, 4], [0, 180, 0, 256]).flatten()
        hist = hist / max(1e-6, float(np.sum(hist)))
        hists.append(hist)

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 80, 180)
        edge_vals.append(float(np.mean(edges > 0)))
        bright_vals.append(float(np.mean(gray)) / 255.0)

        h_ch, s_ch, v_ch = cv2.split(hsv)
        blue_water = float(np.mean((h_ch >= 85) & (h_ch <= 130) & (s_ch >= 45) & (v_ch >= 40)))
        fire_orange = float(np.mean(((h_ch <= 24) | (h_ch >= 165)) & (s_ch >= 110) & (v_ch >= 140)))
        water_vals.append(blue_water)
        fire_vals.append(fire_orange)

    mean_hist = np.mean(hists, axis=0) if hists else np.zeros(48, dtype=np.float32)
    return {
        "visual_signature": [round(float(x), 4) for x in mean_hist.tolist()],
        "edge_density": round(float(np.mean(edge_vals)) if edge_vals else 0.0, 4),
        "brightness": round(float(np.mean(bright_vals)) if bright_vals else 0.5, 4),
        "water_share": round(float(np.mean(water_vals)) if water_vals else 0.0, 4),
        "fire_share": round(float(np.mean(fire_vals)) if fire_vals else 0.0, 4),
        "keyframes": saved_paths,
    }


def _classify_compare_event(
    transcript_text: str,
    motion_mean: float,
    motion_peak: float,
    motion_burst_ratio: float,
    audio_peak: float,
    audio_jump: float,
    vis: Dict[str, Any],
) -> Tuple[str, str, List[str], List[str], str, float]:
    """Infer gameplay category, anchor kind ('abrupt'|'gradual'), tags, objects, action, confidence."""
    txt_l = transcript_text.lower()
    tokens = set(re.findall(r"[a-z0-9']+", txt_l))

    scores: Dict[str, float] = {k: 0.0 for k in _CATEGORY_KEYWORDS}
    matched_tags: List[str] = []
    for cat, kws in _CATEGORY_KEYWORDS.items():
        for kw in kws:
            if kw in tokens or kw in txt_l:
                scores[cat] += 1.0
                matched_tags.append(kw)

    fire_sh = vis["fire_share"]
    water_sh = vis["water_share"]
    edge_d = vis["edge_density"]
    bright = vis["brightness"]

    # Supporting physical / visual evidence weights
    if motion_burst_ratio >= 2.2 and audio_jump >= 0.45:
        scores["vehicle_damage"] += 1.2
        scores["destruction"] += 1.0 if fire_sh > 0.08 else 0.4
    if fire_sh > 0.08 and audio_jump >= 0.40:
        scores["destruction"] += 1.5
    if water_sh > 0.25 and motion_burst_ratio < 2.2:
        scores["water_physics"] += 1.5
    if bright < 0.30 or (bright > 0.45 and edge_d < 0.08):
        scores["weather_and_lighting"] += 0.6
    if motion_mean > 0.28 and motion_burst_ratio < 2.0:
        scores["character_animations"] += 0.6
        scores["vehicle_physics"] += 0.5
    if edge_d > 0.14 and motion_mean > 0.15:
        scores["environment"] += 0.5

    best_cat = max(scores.items(), key=lambda kv: kv[1])
    category = best_cat[0] if best_cat[1] >= 0.5 else "graphics_and_realism"

    is_abrupt = (
        category in ("vehicle_damage", "destruction", "combat")
        or (motion_burst_ratio >= 2.15 and audio_jump >= 0.45)
    )
    anchor_kind = "abrupt" if is_abrupt else "gradual"

    objects: List[str] = []
    if water_sh > 0.20 or category == "water_physics":
        objects.append("water")
    if fire_sh > 0.06 or category == "destruction":
        objects.append("fire/explosion")
    if edge_d > 0.12 or category in ("vehicle_physics", "vehicle_damage", "police_behaviour"):
        objects.append("vehicles/street")
    if not objects:
        objects.append("gameplay_scene")

    action = (
        f"Sudden {category.replace('_', ' ')} spike"
        if anchor_kind == "abrupt"
        else f"Continuous {category.replace('_', ' ')} sequence"
    )
    conf = round(min(0.95, 0.45 + 0.12 * min(3.0, best_cat[1]) + 0.10 * (motion_peak + audio_peak) * 0.5), 2)
    return category, anchor_kind, sorted(set(matched_tags))[:8], objects, action, conf


def analyze_compare_source(
    video_path: Path,
    source_tag: str,
    duration: float,
    has_audio: bool,
    work_dir: Path,
    profile: RenderProfile,
    language_mode: str = "auto",
    enable_transcription: bool = True,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> Tuple[List[CompareEvent], TranscriptionResult]:
    """
    Analyze one source video sequentially in chunks using low-res proxies + audio analysis,
    caching the timestamped event index to disk so re-runs never duplicate work.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    stat = video_path.stat()
    sig = hashlib.sha1(f"{video_path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{profile.low_resource}".encode()).hexdigest()[:12]
    idx_cache = work_dir / f"events_{source_tag}_{sig}.json"

    wav_path: Optional[Path] = None
    if has_audio:
        wav_path = extract_audio_wav(video_path, work_dir / f"audio_{source_tag}_16k.wav")
        if enable_transcription:
            transcript = transcribe_audio(
                wav_path=wav_path,
                cache_path=work_dir / f"transcript_{source_tag}_{language_mode}.json",
                profile=profile,
                language_mode=language_mode,
                on_progress=(lambda p, m: on_progress(p * 0.35, m)) if on_progress else None,
            )
        else:
            transcript = TranscriptionResult([], "en", "", "skipped", "none", False)
    else:
        transcript = TranscriptionResult([], "en", "", "none", "none", False)

    if idx_cache.exists():
        try:
            raw_ev = json.loads(idx_cache.read_text(encoding="utf-8"))
            return [CompareEvent(**item) for item in raw_ev], transcript
        except Exception:
            pass

    energy, jump, _ = _compute_audio_signals(wav_path, duration)
    n_sec = max(1, int(math.ceil(duration)))
    motion = np.zeros(n_sec, dtype=np.float32)

    # Low-resolution chunked proxy scan (320x180 gray) for memory safety on 16GB M2
    w_p, h_p, fps_p = 320, 180, profile.analysis_fps
    fb = w_p * h_p
    num_chunks = max(1, int(math.ceil(duration / ANALYSIS_CHUNK_SEC)))
    for c_idx in range(num_chunks):
        t0 = c_idx * ANALYSIS_CHUNK_SEC
        t_dur = min(ANALYSIS_CHUNK_SEC, duration - t0)
        if t_dur <= 0.2:
            continue
        if on_progress:
            on_progress(0.35 + 0.35 * (c_idx / num_chunks), f"Analyzing Video {source_tag} chunk {c_idx + 1}/{num_chunks}")
        res = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-ss", f"{t0:.2f}", "-t", f"{t_dur:.2f}", "-i", str(video_path),
                "-an", "-sn", "-vf", f"fps={fps_p},scale={w_p}:{h_p}", "-f", "rawvideo", "-pix_fmt", "gray", "-",
            ],
            capture_output=True,
            timeout=180,
        )
        if res.returncode != 0 or not res.stdout:
            continue
        nf = len(res.stdout) // fb
        prev: Optional[np.ndarray] = None
        for f_i in range(nf):
            fr = np.frombuffer(res.stdout[f_i * fb : (f_i + 1) * fb], dtype=np.uint8)
            sec = min(n_sec - 1, int(t0 + f_i / fps_p))
            if prev is not None:
                diff = float(np.mean(np.abs(fr.astype(np.int16) - prev.astype(np.int16)))) / 255.0
                motion[sec] = max(motion[sec], diff)
            prev = fr

    if float(np.max(motion)) > 1e-6:
        motion_norm = (motion / float(np.max(motion))).astype(np.float32)
    else:
        motion_norm = motion

    # Discover candidate windows from both abrupt peaks AND steady sustained segments
    combined = 0.55 * motion_norm + 0.25 * energy + 0.20 * jump
    step_win = max(6, min(14, int(duration // 10))) if duration >= 36 else max(4, int(duration // 5))
    cand_centers: List[int] = []

    # 1) Add top local peaks
    for sec_i in np.argsort(combined)[::-1]:
        s = int(sec_i)
        if s < 2 or s > max(2, n_sec - 2):
            continue
        if all(abs(s - p) >= max(5, step_win // 2) for p in cand_centers):
            cand_centers.append(s)
        if len(cand_centers) >= 24:
            break

    # 2) Also sample uniform grid centers so gradual steady actions (swimming, walking, rain) aren't missed
    for grid_t in range(max(4, step_win // 2), max(5, n_sec - 3), step_win):
        if all(abs(grid_t - p) >= max(4, step_win // 2) for p in cand_centers):
            cand_centers.append(grid_t)
        if len(cand_centers) >= 32:
            break

    cand_centers.sort()
    events: List[CompareEvent] = []
    kf_dir = work_dir / f"keyframes_{source_tag}"

    for idx, sec_c in enumerate(cand_centers):
        if on_progress:
            on_progress(0.72 + 0.25 * (idx / max(1, len(cand_centers))), f"Indexing Video {source_tag} events ({idx + 1}/{len(cand_centers)})")
        w_s = max(0.0, float(sec_c) - 3.5)
        w_e = min(duration, float(sec_c) + 3.5)
        lo_i = max(0, int(w_s))
        hi_i = min(n_sec, int(math.ceil(w_e)))

        m_slice = motion_norm[lo_i:hi_i]
        m_mean = float(np.mean(m_slice)) if len(m_slice) else 0.0
        m_peak = float(np.max(m_slice)) if len(m_slice) else 0.0
        m_med = max(0.05, float(np.median(m_slice)) if len(m_slice) else 0.05)
        burst_ratio = m_peak / m_med

        a_pk = float(np.max(energy[lo_i:hi_i])) if hi_i > lo_i else 0.0
        a_jp = float(np.max(jump[lo_i:hi_i])) if hi_i > lo_i else 0.0

        seg_txt = " ".join(
            s.text for s in transcript.segments if s.end >= w_s - 2.0 and s.start <= w_e + 2.0
        ).strip()

        vis = _extract_visual_features_for_window(
            video_path,
            [max(0.0, sec_c - 1.2), float(sec_c), min(duration - 0.1, sec_c + 1.2)],
            kf_dir,
            prefix=f"{source_tag}_{idx:02d}",
        )

        cat, a_kind, tags, objs, action, conf = _classify_compare_event(
            seg_txt, m_mean, m_peak, burst_ratio, a_pk, a_jp, vis
        )

        # Refine anchor cleanly for abrupt impact events (<= 0.5s precision)
        if a_kind == "abrupt":
            # Bias search toward local motion+audio peak inside window
            if hi_i > lo_i:
                peak_local = int(np.argmax(0.6 * motion_norm[lo_i:hi_i] + 0.4 * jump[lo_i:hi_i]))
                approx_t = float(lo_i + peak_local)
            else:
                approx_t = float(sec_c)
            anchor_t = _refine_abrupt_anchor(video_path, wav_path, approx_t, duration)
        else:
            anchor_t = round(float(sec_c), 3)

        ev_str = (
            f"{cat} ({a_kind}): motion={m_mean:.2f}/{m_peak:.2f}, audio_jump={a_jp:.2f}, "
            f"water={vis['water_share']:.2f}, fire={vis['fire_share']:.2f}"
        )
        if tags:
            ev_str += f", speech={','.join(tags[:4])}"

        events.append(
            CompareEvent(
                event_id=f"{source_tag}_{idx + 1:02d}",
                source_tag=source_tag,
                start=round(w_s, 2),
                end=round(w_e, 2),
                anchor_time=anchor_t,
                anchor_kind=a_kind,
                category=cat,
                tags=tags,
                visible_objects=objs,
                character_action=action,
                motion_mean=round(m_mean, 4),
                motion_peak=round(m_peak, 4),
                motion_burst_ratio=round(burst_ratio, 3),
                audio_peak=round(a_pk, 4),
                audio_jump=round(a_jp, 4),
                visual_signature=vis["visual_signature"],
                edge_density=vis["edge_density"],
                brightness=vis["brightness"],
                water_share=vis["water_share"],
                fire_share=vis["fire_share"],
                perspective="gameplay_wide",
                transcript=seg_txt[:240],
                keyframes=vis["keyframes"],
                evidence=ev_str,
                confidence=conf,
            )
        )

    idx_cache.write_text(json.dumps([e.to_dict() for e in events], indent=2), encoding="utf-8")
    return events, transcript
