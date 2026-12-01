"""Vertical 9:16 framing: facecam detection, split-cam layout, smart crop, and blurred fallback."""
from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger("clipper.framing")


@dataclass
class LayoutInfo:
    layout: str  # "split_cam" | "single_speaker" | "blurred_fit"
    src_width: int
    src_height: int
    face_box: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h) in source pixels
    speaker_x: float = 0.5
    confidence: float = 0.0
    speaker_track: Tuple[Tuple[float, float], ...] = ()
    facecam_track: Tuple[Tuple[float, int, int], ...] = ()

    def to_dict(self) -> Dict:
        output = asdict(self)
        if not self.facecam_track:
            output.pop("facecam_track")
        return output


def _sample_frames(
    video_path: Path,
    start: float,
    end: float,
    count: int = 8,
    det_width: int = 960,
) -> Tuple[List[np.ndarray], int, int]:
    """Decode `count` evenly spaced BGR frames for facecam/layout inspection."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return [], 1920, 1080
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1920
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1080
    cap.release()

    if count == 0:
        return [], src_w, src_h

    scale = min(1.0, det_width / max(1, src_w))
    out_w = max(2, int(src_w * scale) // 2 * 2)
    out_h = max(2, int(src_h * scale) // 2 * 2)
    dur = max(0.5, end - start)

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{start:.2f}",
        "-t",
        f"{dur:.2f}",
        "-i",
        str(video_path),
        "-an",
        "-sn",
        "-vf",
        f"fps={count / dur:.4f},scale={out_w}:{out_h}",
        "-frames:v",
        str(count),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=60)
    if res.returncode != 0 or not res.stdout:
        return [], src_w, src_h

    frame_bytes = out_w * out_h * 3
    frames = []
    for i in range(len(res.stdout) // frame_bytes):
        arr = np.frombuffer(res.stdout[i * frame_bytes : (i + 1) * frame_bytes], dtype=np.uint8).reshape(out_h, out_w, 3)
        frames.append(arr)
    return frames, src_w, src_h


def _detect_faces_in_frame(gray: np.ndarray) -> List[Tuple[int, int, int, int]]:
    cascade_cls = getattr(cv2, "CascadeClassifier", None)
    hc_dir = getattr(getattr(cv2, "data", None), "haarcascades", "")
    if cascade_cls is None or not hc_dir:
        return []
    frontal_xml = os.path.join(hc_dir, "haarcascade_frontalface_alt2.xml")
    profile_xml = os.path.join(hc_dir, "haarcascade_profileface.xml")
    if not os.path.exists(frontal_xml):
        return []
    frontal = cascade_cls(frontal_xml)
    profile = cascade_cls(profile_xml) if os.path.exists(profile_xml) else None
    ih, iw = gray.shape
    min_sz = (max(28, ih // 24), max(28, ih // 24))
    eq = cv2.equalizeHist(gray)

    boxes: List[Tuple[int, int, int, int]] = []
    for (x, y, w, h) in frontal.detectMultiScale(eq, scaleFactor=1.12, minNeighbors=5, minSize=min_sz):
        boxes.append((int(x), int(y), int(w), int(h)))
    if not boxes and profile is not None:
        for (x, y, w, h) in profile.detectMultiScale(eq, scaleFactor=1.12, minNeighbors=5, minSize=min_sz):
            boxes.append((int(x), int(y), int(w), int(h)))
        flipped = cv2.flip(eq, 1)
        for (x, y, w, h) in profile.detectMultiScale(flipped, scaleFactor=1.12, minNeighbors=5, minSize=min_sz):
            boxes.append((int(iw - x - w), int(y), int(w), int(h)))
    return boxes


def detect_layout(
    video_path: Path,
    start: float,
    end: float,
    out_width: int = 1080,
    out_height: int = 1920,
    split_cam_fraction: float = 0.38,
    analysis_enabled: bool = True,
    track_subject: bool = False,
) -> LayoutInfo:
    """
    Detect whether the clip contains a stationary streamer facecam (split_cam),
    a full-frame single speaker (single_speaker), or pure gameplay (blurred_fit).
    """
    count = 8 if analysis_enabled else 0
    frames, src_w, src_h = _sample_frames(video_path, start, end, count=count)
    if not frames:
        return LayoutInfo(layout="blurred_fit", src_width=src_w, src_height=src_h)

    det_h, det_w = frames[0].shape[:2]
    detections: List[Dict[str, float]] = []
    valid = 0

    for f_idx, frame in enumerate(frames):
        if float(frame.mean()) < 12.0:
            continue
        valid += 1
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        for (x, y, w, h) in _detect_faces_in_frame(gray):
            cx = (x + w / 2.0) / det_w
            cy = (y + h / 2.0) / det_h
            rel_area = (w * h) / float(det_w * det_h)
            detections.append({"frame": f_idx, "cx": cx, "cy": cy, "fw": w / det_w, "fh": h / det_h, "area": rel_area})

    if not detections or valid == 0:
        return LayoutInfo(layout="blurred_fit", src_width=src_w, src_height=src_h)

    # Group spatially stationary face detections (facecams stay in one region)
    clusters: List[List[Dict[str, float]]] = []
    for d in detections:
        for c in clusters:
            if abs(c[0]["cx"] - d["cx"]) < 0.08 and abs(c[0]["cy"] - d["cy"]) < 0.10:
                c.append(d)
                break
        else:
            clusters.append([d])

    best = max(clusters, key=lambda c: len({x["frame"] for x in c}))
    switch_waypoints = None
    if track_subject:
        corner_runs = []
        for cluster in clusters:
            indices = sorted({int(item["frame"]) for item in cluster})
            if (len(indices) >= 2 and indices == list(range(indices[0], indices[-1] + 1))
                    and all(item["area"] < 0.035 and (item["cx"] < 0.30 or item["cx"] > 0.70)
                            for item in cluster)):
                corner_runs.append((indices[0], indices[-1], cluster))
        corner_runs.sort(key=lambda run: run[0])
        if len(corner_runs) >= 2:
            contiguous = all(corner_runs[k][1] + 1 == corner_runs[k + 1][0] for k in range(len(corner_runs) - 1))
            span = corner_runs[-1][1] - corner_runs[0][0] + 1
            widths = [float(np.median([item["fw"] for item in run[2]])) for run in corner_runs]
            consistent = widths[0] > 0 and all(0.7 <= w / widths[0] <= 1.4 for w in widths[1:])
            if contiguous and span >= 0.75 * valid and consistent:
                best = [item for run in corner_runs for item in run[2]]
                switch_waypoints = [
                    (
                        0.0 if idx == 0 else round(run[0] * (end - start) / count, 3),
                        float(np.median([item["cx"] for item in run[2]])),
                        float(np.median([item["cy"] for item in run[2]])),
                    )
                    for idx, run in enumerate(corner_runs)
                ]
    frame_hits = len({x["frame"] for x in best})
    conf = round(frame_hits / max(1, valid), 2)
    if frame_hits < max(3, int(0.35 * valid)):
        return LayoutInfo(layout="blurred_fit", src_width=src_w, src_height=src_h, confidence=conf)

    cx = float(np.median([x["cx"] for x in best]))
    cy = float(np.median([x["cy"] for x in best]))
    fw = float(np.median([x["fw"] for x in best]))
    area = float(np.median([x["area"] for x in best]))

    # Large central subject -> single_speaker portrait crop
    if area >= 0.045 and 0.25 < cx < 0.75:
        track = ()
        if track_subject and conf >= 0.6:
            track = tuple(
                (round((index + 0.5) * (end - start) / count, 3), round(
                    float(np.median([d["cx"] for d in best if abs(d["frame"] - index) <= 1])), 3
                ))
                for index in sorted({item["frame"] for item in best})
            )
        return LayoutInfo(
            layout="single_speaker",
            src_width=src_w,
            src_height=src_h,
            speaker_x=round(cx, 3),
            confidence=conf,
            speaker_track=track,
        )

    # Stationary small webcam inset -> compute padded crop matching top band aspect ratio
    cam_h_out = (int(out_height * split_cam_fraction) // 2) * 2
    target_cam_aspect = out_width / float(cam_h_out)
    box_w = min(src_w, max(240, int(fw * src_w * 2.6)))
    box_w = (box_w // 2) * 2
    box_h = min(src_h, max(160, int(box_w / target_cam_aspect)))
    box_h = (box_h // 2) * 2
    # Re-clamp box_w if box_h hit src_h
    box_w = min(src_w, (int(box_h * target_cam_aspect) // 2) * 2)

    def crop_origin(center_x: float, center_y: float) -> tuple[int, int]:
        px_cx = int(center_x * src_w)
        px_cy = int(center_y * src_h)
        return (
            (max(0, min(src_w - box_w, px_cx - box_w // 2)) // 2) * 2,
            (max(0, min(src_h - box_h, px_cy - int(box_h * 0.42))) // 2) * 2,
        )

    facecam_track = ()
    if switch_waypoints:
        facecam_track = tuple((t_pt, *crop_origin(wx, wy)) for t_pt, wx, wy in switch_waypoints)
        crop_x, crop_y = facecam_track[0][1], facecam_track[0][2]
    else:
        crop_x, crop_y = crop_origin(cx, cy)

    return LayoutInfo(
        layout="split_cam",
        src_width=src_w,
        src_height=src_h,
        face_box=(crop_x, crop_y, box_w, box_h),
        facecam_track=facecam_track,
        speaker_x=round(cx, 3),
        confidence=conf,
    )


def build_base_vertical_graph(
    layout_info: LayoutInfo,
    out_width: int,
    out_height: int,
    fps: int,
    split_cam_fraction: float = 0.38,
    zoom_expr: Optional[str] = None,
    preserve_gameplay: bool = False,
) -> Tuple[str, int]:
    """
    Build the FFmpeg filtergraph producing `[vbase]` at `out_width x out_height`.
    Returns `(filter_graph, safe_caption_center_y)`.
    """
    if layout_info.layout == "split_cam" and layout_info.face_box:
        cx, cy, cw, ch = layout_info.face_box
        cam_x, cam_y = str(cx), str(cy)
        if layout_info.facecam_track:
            track = layout_info.facecam_track
            expr_x = str(track[-1][1])
            expr_y = str(track[-1][2])
            for idx in range(len(track) - 2, -1, -1):
                _, px, py = track[idx]
                next_t = track[idx + 1][0]
                expr_x = f"if(lt(t,{next_t:.3f}),{px},{expr_x})"
                expr_y = f"if(lt(t,{next_t:.3f}),{py},{expr_y})"
            cam_x = f"'{expr_x}'"
            cam_y = f"'{expr_y}'"
        cam_h = (int(out_height * split_cam_fraction) // 2) * 2
        game_h = out_height - cam_h
        game_chain = f"scale={out_width}:{game_h}:force_original_aspect_ratio=increase,crop={out_width}:{game_h},setsar=1"
        if preserve_gameplay:
            game_chain = (
                f"scale={out_width}:{game_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={out_width}:{game_h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            )
        if zoom_expr and not preserve_gameplay:
            game_chain += (
                f",scale=w='trunc(iw*({zoom_expr})/2)*2':h='trunc(ih*({zoom_expr})/2)*2':eval=frame,"
                f"crop={out_width}:{game_h}:(iw-{out_width})/2:(ih-{game_h})/2"
            )
        graph = (
            f"[0:v]setpts=PTS-STARTPTS,split=2[v_cam][v_game];"
            f"[v_cam]crop={cw}:{ch}:{cam_x}:{cam_y},scale={out_width}:{cam_h},setsar=1[top_cam];"
            f"[v_game]{game_chain}[bot_game];"
            f"[top_cam][bot_game]vstack=inputs=2[v_stack];"
            f"[v_stack]drawbox=x=0:y={cam_h - 2}:w={out_width}:h=4:color=black@0.95:t=fill,fps={fps}[vbase]"
        )
        # Place captions just below the cam/gameplay seam so neither face nor HUD is covered
        return graph, cam_h + int(out_height * 0.06)

    if layout_info.layout == "single_speaker":
        track = layout_info.speaker_track
        sx = f"{track[-1][1]:.3f}" if track else f"{layout_info.speaker_x:.3f}"
        for (start, x0), (end, x1) in reversed(list(zip(track, track[1:]))):
            u = f"clip((t-{start:.3f})/{end - start:.3f},0,1)"
            sx = f"if(lt(t,{end:.3f}),{x0:.3f}+({x1-x0:.3f})*({u})^2*(3-2*({u})),{sx})"
        crop_chain = (
            f"[0:v]setpts=PTS-STARTPTS,"
            f"crop='min(iw,ih*9/16)':ih:'min(max(0,iw*({sx})-(ih*9/32)),iw-min(iw,ih*9/16))':0,"
            f"scale={out_width}:{out_height},setsar=1"
        )
        if zoom_expr:
            crop_chain += (
                f",scale=w='trunc(iw*({zoom_expr})/2)*2':h='trunc(ih*({zoom_expr})/2)*2':eval=frame,"
                f"crop={out_width}:{out_height}:(iw-{out_width})/2:(ih-{out_height})/2"
            )
        crop_chain += f",fps={fps}[vbase]"
        return crop_chain, int(out_height * 0.72)

    # Default: blurred background preserving full 16:9 gameplay frame
    bg_w = max(180, (out_width // 4) // 2 * 2)
    bg_h = max(320, (out_height // 4) // 2 * 2)
    fg_h = max(2, int(out_width * layout_info.src_height / max(1, layout_info.src_width)) // 2 * 2)
    fg_h = min(out_height, fg_h)
    fg_chain = f"scale={out_width}:{fg_h},setsar=1"
    if preserve_gameplay:
        margin = 0.83 if zoom_expr else 1.0
        fit_w = round(out_width * margin / 2) * 2
        fit_h = round(out_height * margin / 2) * 2
        fg_chain = f"scale={fit_w}:{fit_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
        if zoom_expr:
            fg_chain += f",scale=w='trunc(iw*({zoom_expr})/2)*2':h='trunc(ih*({zoom_expr})/2)*2':eval=frame"
    if zoom_expr and not preserve_gameplay:
        fg_chain += (
            f",scale=w='trunc(iw*({zoom_expr})/2)*2':h='trunc(ih*({zoom_expr})/2)*2':eval=frame,"
            f"crop={out_width}:{fg_h}:(iw-{out_width})/2:(ih-{fg_h})/2"
        )
    graph = (
        f"[0:v]setpts=PTS-STARTPTS,split=2[bg][fg];"
        f"[bg]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,crop={bg_w}:{bg_h},"
        f"boxblur=10:2,scale={out_width}:{out_height},eq=brightness=-0.06,setsar=1[bg_out];"
        f"[fg]{fg_chain}[fg_out];"
        f"[bg_out][fg_out]overlay=(W-w)/2:(H-h)/2,fps={fps}[vbase]"
    )
    return graph, int(out_height * 0.72)


def suggest_exposure_gamma(video_path: Path, start: float, end: float) -> Optional[float]:
    frames, _, _ = _sample_frames(video_path, start, end, count=4, det_width=240)
    if not frames:
        return None
    medians = [float(np.median(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))) for frame in frames]
    if max(medians) - min(medians) > 38:
        return None
    luminance = float(np.median(medians))
    if 25 < luminance < 65:
        return 1.06
    if 185 < luminance < 233:
        return 0.95
    return None
