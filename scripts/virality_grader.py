#!/usr/bin/env python3
"""Format-aware Virality & Quality Grader for gaming clips and longform YouTube videos.

Uses distinct 100-point rubrics (5 dimensions x 20 pts) for:
  - short    : 15-30s vertical gameplay clips (YouTube Shorts, TikTok, Instagram Reels)
  - longform : 16:9 YouTube videos (highlights, montages, guides, full VOD cutdowns)

All video metrics come directly from local ffmpeg-skill measurements
(probe.py, check.py --content, scenes.py --shots --audio-peaks, silence.py, look.py).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from clip_pipeline import (  # noqa: E402
    ROOT_DIR,
    load_config,
    probe_video,
    resolve_skill_scripts_dir,
    run_skill_json,
)


def infer_format_and_platform(
    probe: Dict[str, Any],
    fmt: Optional[str] = None,
    platform: Optional[str] = None,
) -> Tuple[str, str]:
    vinfo = probe.get("video") or {}
    w = int(vinfo.get("width") or 0)
    h = int(vinfo.get("height") or 0)
    dur = float(probe.get("duration") or 0.0)

    if fmt is None or fmt == "auto":
        if platform in ("shorts", "tiktok", "reels"):
            resolved_fmt = "short"
        elif platform == "youtube":
            resolved_fmt = "longform"
        elif h > w or dur <= 65.0:
            resolved_fmt = "short"
        else:
            resolved_fmt = "longform"
    else:
        resolved_fmt = fmt

    if platform is None or platform == "auto":
        resolved_platform = "shorts" if resolved_fmt == "short" else "youtube"
    else:
        resolved_platform = platform

    return resolved_fmt, resolved_platform


def _row_status(check_data: Dict[str, Any], name: str) -> Optional[str]:
    for row in check_data.get("rows", []) or []:
        if row.get("check") == name:
            return row.get("status")
    return None


def _row_value(check_data: Dict[str, Any], name: str) -> str:
    for row in check_data.get("rows", []) or []:
        if row.get("check") == name:
            return str(row.get("value") or "")
    return ""


def _motion_metrics(scenes_data: Dict[str, Any], duration: float) -> Dict[str, Any]:
    shots = scenes_data.get("shots", []) or []
    scenes = scenes_data.get("scenes", []) or []
    if shots:
        static_count = sum(1 for s in shots if s.get("motion") == "static" or s.get("label") == "static")
        avg_flow = statistics.fmean(float(s.get("flow_magnitude", 0.0) or 0.0) for s in shots)
        static_ratio = static_count / len(shots)
    else:
        avg_flow = 0.0
        static_ratio = 0.0

    peaks = scenes_data.get("audio_peaks_db", []) or []
    levels = [float(p["level"]) for p in peaks if "level" in p]
    times = [float(p["time"]) for p in peaks if "time" in p]
    if levels:
        med_db = statistics.median(levels)
        max_db = max(levels)
        dynamic_range = max_db - med_db
        early_peak = any(t <= min(4.0, duration * 0.25) for t, lvl in zip(times, levels) if lvl >= med_db)
        early_long_peak = any(t <= min(20.0, duration * 0.2) for t, lvl in zip(times, levels) if lvl >= med_db)
        late_payoff = any(
            0.35 * duration <= t <= 0.95 * duration
            for t, lvl in zip(times, levels)
            if lvl >= med_db + max(1.0, dynamic_range * 0.4)
        )
    else:
        med_db, max_db, dynamic_range = -60.0, -60.0, 0.0
        early_peak, early_long_peak, late_payoff = False, False, False

    return {
        "scene_count": len(scenes),
        "shot_count": len(shots),
        "static_ratio": round(static_ratio, 3),
        "avg_flow": round(avg_flow, 3),
        "median_db": round(med_db, 2),
        "max_db": round(max_db, 2),
        "dynamic_range_db": round(dynamic_range, 2),
        "early_short_peak": early_peak,
        "early_long_peak": early_long_peak,
        "late_payoff": late_payoff,
    }


def _silence_metrics(silence_data: Dict[str, Any], duration: float) -> Dict[str, Any]:
    silences = silence_data.get("silences", []) or []
    removed = float(silence_data.get("removed_seconds") or 0.0)
    opening_silence = 0.0
    trailing_silence = 0.0
    longest_silence = 0.0

    for s in silences:
        if isinstance(s, dict):
            st = float(s.get("start", 0.0))
            en = float(s.get("end", 0.0))
        elif isinstance(s, (list, tuple)) and len(s) >= 2:
            st, en = float(s[0]), float(s[1])
        else:
            continue
        seg = max(0.0, en - st)
        longest_silence = max(longest_silence, seg)
        if st <= 0.15:
            opening_silence = max(opening_silence, en)
        if duration > 0 and en >= duration - 0.25:
            trailing_silence = max(trailing_silence, seg)

    ratio = (removed / duration) if duration > 0 else 0.0
    return {
        "silence_count": len(silences),
        "silence_seconds": round(removed, 2),
        "silence_ratio": round(ratio, 3),
        "longest_silence_sec": round(longest_silence, 2),
        "opening_silence_sec": round(opening_silence, 2),
        "trailing_silence_sec": round(trailing_silence, 2),
    }


def _score_technical_common(
    probe: Dict[str, Any],
    check_data: Dict[str, Any],
    critiques: List[str],
    expect_aspect: str,
    min_fps: float,
    prefer_fps: Optional[float] = None,
) -> int:
    score = 0
    vinfo = probe.get("video") or {}
    w = int(vinfo.get("width") or 0)
    h = int(vinfo.get("height") or 0)
    fps = float(vinfo.get("fps") or 0.0)
    aspect = str(vinfo.get("display_aspect") or "")

    if expect_aspect == "9:16":
        if w >= 1080 and h >= 1920 and h > w:
            score += 5
        elif h > w:
            score += 3
            critiques.append(f"Vertical resolution {w}x{h} is below 1080x1920; export at 1080x1920.")
        else:
            critiques.append(f"Expected 9:16 vertical video, got {w}x{h} ({aspect}).")
    else:
        if w >= 1920 and h >= 1080 and w > h:
            score += 5
        elif w > h and h >= 720:
            score += 3
            critiques.append(f"Resolution {w}x{h} is below 1080p; upscale/export at 1920x1080.")
        else:
            critiques.append(f"Expected 16:9 horizontal video, got {w}x{h} ({aspect}).")

    if prefer_fps and fps >= prefer_fps - 0.5:
        score += 4
    elif fps >= min_fps - 0.5:
        score += 3 if prefer_fps else 4
        if prefer_fps and fps < prefer_fps - 0.5:
            critiques.append(f"FPS is {fps}; {int(prefer_fps)} fps is smoother for longform gaming.")
    else:
        critiques.append(f"Frame rate {fps} fps is below minimum {int(min_fps)} fps.")

    loud_status = _row_status(check_data, "loudness")
    tp_status = _row_status(check_data, "true_peak")
    if loud_status == "PASS" and tp_status in ("PASS", None):
        score += 5
    elif loud_status in ("PASS", "WARN"):
        score += 3
        critiques.append(f"Audio loudness/peak warning ({_row_value(check_data, 'loudness')}); normalize to -14 LUFS.")
    else:
        critiques.append(f"Loudness out of spec ({_row_value(check_data, 'loudness')}); run loudness.py --lufs -14.")

    defects = 0
    for key in ("black", "frozen", "silence", "dropouts"):
        st = _row_status(check_data, key)
        if st == "FAIL":
            defects += 2
            critiques.append(f"Content defect FAIL on '{key}' ({_row_value(check_data, key)}).")
        elif st == "WARN":
            defects += 1
            critiques.append(f"Content defect WARN on '{key}' ({_row_value(check_data, key)}).")
    score += max(0, 6 - defects * 2)
    return min(20, score)


def score_short(
    probe: Dict[str, Any],
    check_data: Dict[str, Any],
    motion: Dict[str, Any],
    silence: Dict[str, Any],
    ink: Dict[str, Any],
    project: Optional[Dict[str, Any]],
    has_sheet: bool,
) -> Dict[str, Any]:
    critiques: List[str] = []
    duration = float(probe.get("duration") or 0.0)

    # 1. Technical Integrity (0-20)
    tech = _score_technical_common(probe, check_data, critiques, expect_aspect="9:16", min_fps=30.0)

    # 2. Stop / First-3s Hook Power (0-20)
    hook = 0
    if silence["opening_silence_sec"] <= 0.35:
        hook += 6
    elif silence["opening_silence_sec"] <= 0.8:
        hook += 3
        critiques.append(f"Opening has {silence['opening_silence_sec']}s dead air; trim first 0.5s for instant hook.")
    else:
        critiques.append(f"Slow opening ({silence['opening_silence_sec']}s silence); cut straight into action.")

    if motion["early_short_peak"]:
        hook += 5
    else:
        critiques.append("No early audio/action peak in first 4s; start closer to the play.")

    first_frame_status = _row_status(check_data, "first_frame")
    if first_frame_status != "WARN" and ink.get("has_ink", True):
        hook += 4
    else:
        critiques.append("First frame looks flat/blank; shift clip start to an active visual frame.")

    has_hook_graphic = bool(project and any(g.get("template") in ("hook", "title") for g in project.get("graphics", [])))
    if has_hook_graphic:
        hook += 5
    else:
        hook += 2
        critiques.append("Add a 0-3s on-screen hook (--title) so muted scrollers immediately see the stake.")

    # 3. Retention & Pacing (0-20)
    pacing = 0
    if 15.0 <= duration <= 30.0:
        pacing += 7
    elif 12.0 <= duration <= 35.0:
        pacing += 4
        critiques.append(f"Duration {duration:.1f}s is slightly outside the 15-30s target window.")
    else:
        critiques.append(f"Duration {duration:.1f}s is off-target for 15-30s short-form clips.")

    if silence["silence_ratio"] <= 0.10 and silence["longest_silence_sec"] <= 1.2:
        pacing += 7
    elif silence["silence_ratio"] <= 0.22:
        pacing += 4
        critiques.append(f"Dead air is {silence['silence_ratio']*100:.0f}% (max gap {silence['longest_silence_sec']}s); tighten cuts.")
    else:
        critiques.append(f"Too much dead air ({silence['silence_ratio']*100:.0f}%); run silence.py or trim idle downtime.")

    if motion["avg_flow"] >= 0.8 or motion["static_ratio"] <= 0.45:
        pacing += 6
    else:
        pacing += 3
        critiques.append("Low visual motion / static frames detected; consider zooming or cutting idle frames.")

    # 4. Climax & Loop Curve (0-20)
    climax = 0
    if motion["dynamic_range_db"] >= 4.0:
        climax += 7
    elif motion["dynamic_range_db"] >= 1.5:
        climax += 4
    else:
        climax += 2
        critiques.append(f"Flat audio energy (range {motion['dynamic_range_db']} dB); pick a louder fight/reaction peak.")

    if motion["late_payoff"]:
        climax += 8
    else:
        climax += 3
        critiques.append("Payoff peak does not land in the 35%-95% window; shift window so climax builds near the end.")

    if silence["trailing_silence_sec"] <= 0.4:
        climax += 5
    else:
        pacing_msg = f"Trailing {silence['trailing_silence_sec']}s silence kills loop replay; trim the end tight."
        critiques.append(pacing_msg)
        climax += 2

    # 5. Packaging & Safe Zones (0-20)
    pkg = 0
    fit_mode = ((project or {}).get("frame") or {}).get("fit")
    if fit_mode in ("blur", "crop", "pad") or (probe.get("video") or {}).get("height", 0) > (probe.get("video") or {}).get("width", 0):
        pkg += 7
    has_captions = bool(project and project.get("captions"))
    if has_captions or has_hook_graphic:
        pkg += 7 if has_captions else 5
        if not has_captions:
            critiques.append("No burned-in captions (--cues/--srt); adding captions boosts muted retention & search.")
    else:
        pkg += 2
        critiques.append("No captions or hook overlay found; add --title and/or --cues for mute viewers.")

    if has_sheet and ink.get("ink_fraction", 1.0) >= 0.2:
        pkg += 6
    elif ink.get("ink_fraction", 1.0) >= 0.2:
        pkg += 4
        critiques.append("Run with --sheet to generate a safe-zone PNG and visually inspect UI clearance.")

    breakdown = {
        "technical_integrity": min(20, tech),
        "hook_power": min(20, hook),
        "retention_pacing": min(20, pacing),
        "climax_and_loop": min(20, climax),
        "packaging_and_safe_zones": min(20, pkg),
    }
    total = sum(breakdown.values())
    return {"total": total, "breakdown": breakdown, "critiques": critiques}


def score_longform(
    probe: Dict[str, Any],
    check_data: Dict[str, Any],
    motion: Dict[str, Any],
    silence: Dict[str, Any],
    ink: Dict[str, Any],
    project: Optional[Dict[str, Any]],
    has_sheet: bool,
) -> Dict[str, Any]:
    critiques: List[str] = []
    duration = float(probe.get("duration") or 0.0)

    # 1. YouTube Technical & Broadcast Integrity (0-20)
    tech = _score_technical_common(
        probe, check_data, critiques, expect_aspect="16:9", min_fps=30.0, prefer_fps=60.0
    )

    # 2. Opening Hook (First 15-30s) (0-20)
    hook = 0
    if silence["opening_silence_sec"] <= 0.8:
        hook += 6
    elif silence["opening_silence_sec"] <= 2.0:
        hook += 3
        critiques.append(f"Opening silence ({silence['opening_silence_sec']}s) risks early drop-off; start faster.")
    else:
        critiques.append(f"Long dead intro ({silence['opening_silence_sec']}s); trim opening downtime.")

    if motion["early_long_peak"]:
        hook += 6
    else:
        hook += 2
        critiques.append("No high-energy moment in opening 20%; consider a 10s cold-open tease of the best play.")

    if _row_status(check_data, "first_frame") != "WARN" and ink.get("has_ink", True):
        hook += 4
    else:
        critiques.append("First frame is flat/dark; start on an active frame.")

    has_title = bool(project and any(g.get("template") in ("title", "hook", "lower-third") for g in project.get("graphics", [])))
    if has_title:
        hook += 4
    else:
        hook += 2
        critiques.append("Add an opening title card (--title) or intro sting to frame the video's promise.")

    # 3. Pacing & Dead-Air Control (0-20)
    pacing = 0
    if duration >= 180.0:
        pacing += 5
    elif duration >= 60.0:
        pacing += 4
    else:
        pacing += 2
        critiques.append(f"Duration {duration:.1f}s is under 60s; YouTube longform typically aims for 3-20+ min.")

    if silence["silence_ratio"] <= 0.12 and silence["longest_silence_sec"] <= 2.5:
        pacing += 8
    elif silence["silence_ratio"] <= 0.25:
        pacing += 5
        critiques.append(
            f"Dead air is {silence['silence_ratio']*100:.0f}% (max pause {silence['longest_silence_sec']}s); "
            "pass --remove-silence to trim boring farming stretches."
        )
    else:
        critiques.append(
            f"Excessive silence ({silence['silence_ratio']*100:.0f}%); run --remove-silence or cutdown."
        )

    if motion["avg_flow"] >= 0.6 or motion["scene_count"] >= max(2, int(duration // 45)):
        pacing += 7
    else:
        pacing += 4
        critiques.append("Low visual pacing/scene shifts; add zoom/cuts or tighten slow segments.")

    # 4. Structure, Chapters & Audio Mix (0-20)
    struct = 0
    chapters = (project or {}).get("chapters") or (probe.get("chapters") or [])
    if chapters:
        struct += 7
    else:
        struct += 2
        critiques.append("No chapter markers; label --clip 'path@start-end|Chapter' for YouTube chapters.")

    has_transition = bool(project and project.get("transition")) or len((project or {}).get("clips", [])) <= 1
    if has_transition:
        struct += 5
    else:
        struct += 3
        critiques.append("Add smooth clip transitions (--transition fade) between segments.")

    audio_info = probe.get("audio") or {}
    has_music = bool(project and (project.get("audio") or {}).get("music"))
    if int(audio_info.get("channels") or 0) >= 2 and (has_music or motion["dynamic_range_db"] >= 2.0):
        struct += 8
    elif int(audio_info.get("channels") or 0) >= 2:
        struct += 6
        critiques.append("Consider adding subtle ducked background music (--music) under commentary/gameplay.")
    else:
        struct += 3
        critiques.append("Audio is mono or missing; export stereo 48 kHz AAC.")

    # 5. Packaging & Thumbnail Readiness (0-20)
    pkg = 0
    if ink.get("ink_fraction", 1.0) >= 0.35:
        pkg += 8
    else:
        pkg += 4
        critiques.append("Sampled frame has low visual density/contrast for thumbnail extraction.")

    if has_sheet:
        pkg += 7
    else:
        pkg += 4
        critiques.append("Generate a 4x3 thumbnail sheet (--sheet) to pick the highest-CTR frame.")

    if motion["dynamic_range_db"] >= 3.0:
        pkg += 5
    else:
        pkg += 3

    breakdown = {
        "youtube_technical": min(20, tech),
        "opening_hook": min(20, hook),
        "pacing_and_dead_air": min(20, pacing),
        "structure_and_audio_mix": min(20, struct),
        "packaging_and_thumbnails": min(20, pkg),
    }
    total = sum(breakdown.values())
    return {"total": total, "breakdown": breakdown, "critiques": critiques}


def grade_label(score: int) -> str:
    if score >= 90:
        return "EXTREMELY VIRAL / SHIP IT"
    if score >= 75:
        return "STRONG / READY TO POST"
    if score >= 60:
        return "GOOD BASE / POLISH RECOMMENDED"
    return "NEEDS RE-EDIT"


def grade_video(
    skill_scripts_dir: Path,
    video_path: Path,
    fmt: str = "auto",
    platform: str = "auto",
    project_path: Optional[Path] = None,
    sheet_path: Optional[Path] = None,
    save_report: bool = True,
) -> Dict[str, Any]:
    video_path = video_path.expanduser().resolve()
    if not video_path.is_file():
        raise FileNotFoundError(f"Video not found: {video_path}")

    probe = probe_video(skill_scripts_dir, video_path)
    duration = float(probe.get("duration") or 0.0)
    resolved_fmt, resolved_platform = infer_format_and_platform(probe, fmt=fmt, platform=platform)

    project_data: Optional[Dict[str, Any]] = None
    if project_path and project_path.is_file():
        project_data = json.loads(project_path.read_text(encoding="utf-8"))

    check_data = run_skill_json(
        skill_scripts_dir,
        "check.py",
        [str(video_path), "--platform", resolved_platform, "--content", "--json"],
        check=False,
    )
    scenes_data = run_skill_json(
        skill_scripts_dir,
        "scenes.py",
        [str(video_path), "--shots", "--audio-peaks", "--json"],
        check=False,
    )
    silence_data = run_skill_json(
        skill_scripts_dir,
        "silence.py",
        [str(video_path), "--dry-run", "--json"],
        check=False,
    )

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        probe_png = Path(tmp) / "first_frame.png"
        look_res = run_skill_json(
            skill_scripts_dir,
            "look.py",
            [str(video_path), "--at", str(min(0.5, max(0.0, duration * 0.1))), "--ink", "-o", str(probe_png), "--overwrite", "--json"],
            check=False,
        )
    ink_frames = (look_res.get("ink") or {}).get("frames") or []
    ink_info = ink_frames[0] if ink_frames else {"has_ink": True, "ink_fraction": 1.0}

    has_sheet = bool(sheet_path and sheet_path.exists())
    motion = _motion_metrics(scenes_data, duration)
    silence = _silence_metrics(silence_data, duration)

    if resolved_fmt == "short":
        scored = score_short(probe, check_data, motion, silence, ink_info, project_data, has_sheet)
    else:
        scored = score_longform(probe, check_data, motion, silence, ink_info, project_data, has_sheet)

    report = {
        "video": str(video_path),
        "format": resolved_fmt,
        "platform": resolved_platform,
        "duration_sec": round(duration, 2),
        "score": scored["total"],
        "verdict": grade_label(scored["total"]),
        "breakdown": scored["breakdown"],
        "critiques": scored["critiques"],
        "metrics": {
            "motion": motion,
            "silence": silence,
            "ink": ink_info,
            "check_failed": check_data.get("failed", 0),
            "check_warnings": check_data.get("warnings", 0),
        },
    }
    if save_report:
        out_json = video_path.with_suffix(".grade.json")
        out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["report_path"] = str(out_json)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Format-aware virality & quality grader for short-form clips and longform YouTube videos."
    )
    parser.add_argument("video", help="Path to rendered MP4/MOV video to grade")
    parser.add_argument("--format", choices=["auto", "short", "longform"], default="auto", help="Rubric format")
    parser.add_argument(
        "--platform",
        choices=["auto", "shorts", "tiktok", "reels", "youtube"],
        default="auto",
        help="Target platform spec",
    )
    parser.add_argument("--project", help="Optional render.py *.project.json for title/captions/chapters checks")
    parser.add_argument("--sheet", help="Optional existing contact sheet PNG path")
    parser.add_argument("--no-save", action="store_true", help="Do not write <video>.grade.json")
    parser.add_argument("--skill-dir", help="Path to ffmpeg-skill scripts folder")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    load_config()
    skill_scripts_dir = resolve_skill_scripts_dir(args.skill_dir)
    report = grade_video(
        skill_scripts_dir=skill_scripts_dir,
        video_path=Path(args.video),
        fmt=args.format,
        platform=args.platform,
        project_path=Path(args.project) if args.project else None,
        sheet_path=Path(args.sheet) if args.sheet else None,
        save_report=not args.no_save,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Virality Grade [{report['format']} / {report['platform']}]: {report['score']}/100 — {report['verdict']}")
        for k, v in report["breakdown"].items():
            print(f"  {k}: {v}/20")
        if report["critiques"]:
            print("Actionable improvements:")
            for c in report["critiques"]:
                print(f"  - {c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())




