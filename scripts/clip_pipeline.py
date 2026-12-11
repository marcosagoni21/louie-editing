#!/usr/bin/env python3
"""Gameplay short-form clip pipeline for League of Legends & gaming VODs.

Wraps the installed `ffmpeg-skill` toolchain to turn raw 16:9 gameplay footage
into verified 15-30 second 9:16 clips for YouTube Shorts, TikTok, and
Instagram Reels.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config.json"
VALID_PLATFORMS = ("shorts", "tiktok", "reels")
VALID_FITS = ("blur", "crop", "pad")


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    path = config_path or DEFAULT_CONFIG_PATH
    defaults: Dict[str, Any] = {
        "raw_footage_dir": "raw_footage",
        "output_dir": "clips_out",
        "projects_dir": "projects",
        "min_clip_sec": 15.0,
        "max_clip_sec": 30.0,
        "default_clip_sec": 22.0,
        "platforms": ["shorts", "tiktok", "reels"],
        "default_fit": "blur",
        "default_fps": 30,
        "loudness": {"lufs": -14.0, "tp": -1.0},
        "auto_highlights": {
            "clips_per_video": 3,
            "rank_by": "audio",
            "pre_roll_sec": 4.0,
            "post_roll_sec": 4.0,
            "min_gap_sec": 5.0,
        },
        "video_extensions": [".mp4", ".mkv", ".mov", ".webm", ".avi", ".ts", ".m4v"],
        "use_hw": False,
    }
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        defaults.update(loaded)
    return defaults


def resolve_skill_scripts_dir(explicit_dir: Optional[str] = None) -> Path:
    candidates: List[Path] = []
    if explicit_dir:
        p = Path(explicit_dir).expanduser()
        candidates.extend([p / "scripts", p])
    env_dir = os.environ.get("FFMPEG_SKILL_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        candidates.extend([p / "scripts", p])

    home = Path.home()
    for base in (
        home / ".cline" / "skills" / "ffmpeg-skill",
        home / ".agents" / "skills" / "ffmpeg-skill",
        home / ".claude" / "skills" / "ffmpeg-skill",
    ):
        candidates.append(base / "scripts")

    for candidate in candidates:
        if (candidate / "render.py").is_file() and (candidate / "probe.py").is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        "Could not locate ffmpeg-skill scripts (expected render.py & probe.py under "
        "~/.cline/skills/ffmpeg-skill/scripts or FFMPEG_SKILL_DIR)."
    )


def parse_timestamp(value: str | float | int) -> float:
    """Parse seconds, mm:ss, or hh:mm:ss(.ms) into float seconds."""
    if isinstance(value, (int, float)):
        secs = float(value)
        if secs < 0:
            raise ValueError(f"Timestamp must be non-negative: {value}")
        return secs

    raw = str(value).strip()
    if not raw:
        raise ValueError("Empty timestamp")

    if ":" not in raw:
        secs = float(raw)
        if secs < 0:
            raise ValueError(f"Timestamp must be non-negative: {value}")
        return secs

    parts = raw.split(":")
    if len(parts) == 2:
        mins, secs = parts
        total = int(mins) * 60 + float(secs)
    elif len(parts) == 3:
        hrs, mins, secs = parts
        total = int(hrs) * 3600 + int(mins) * 60 + float(secs)
    else:
        raise ValueError(f"Invalid timestamp format: {value}")

    if total < 0:
        raise ValueError(f"Timestamp must be non-negative: {value}")
    return total


def format_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    rem = seconds % 60
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{rem:05.2f}"
    return f"{mins:02d}:{rem:05.2f}"


def sanitize_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return slug or "clip"


def resolve_clip_range(
    start: str | float | int,
    end: Optional[str | float | int],
    duration: Optional[str | float | int],
    video_duration: Optional[float],
    min_sec: float = 15.0,
    max_sec: float = 30.0,
    allow_any_duration: bool = False,
) -> Tuple[float, float]:
    """Validate and resolve a [start, end] window in seconds."""
    start_s = parse_timestamp(start)
    if end is not None and duration is not None:
        raise ValueError("Pass either --end or --duration, not both.")
    if end is not None:
        end_s = parse_timestamp(end)
    elif duration is not None:
        end_s = start_s + parse_timestamp(duration)
    else:
        raise ValueError("Either --end or --duration must be provided.")

    if video_duration is not None:
        if start_s >= video_duration:
            raise ValueError(
                f"Start time {start_s:.2f}s exceeds video duration {video_duration:.2f}s."
            )
        end_s = min(end_s, video_duration)

    clip_len = end_s - start_s
    if clip_len <= 0:
        raise ValueError(f"End ({end_s:.2f}s) must be greater than start ({start_s:.2f}s).")

    if not allow_any_duration:
        if clip_len < min_sec - 1e-6 or clip_len > max_sec + 1e-6:
            raise ValueError(
                f"Clip length {clip_len:.2f}s is outside the {min_sec:.0f}-{max_sec:.0f}s "
                "short-form range (pass --allow-any-duration to override)."
            )

    return round(start_s, 3), round(end_s, 3)


def parse_platforms(platforms_arg: str) -> List[str]:
    items = [p.strip().lower() for p in platforms_arg.split(",") if p.strip()]
    if not items:
        raise ValueError("At least one platform must be specified.")
    aliases = {"yt-shorts": "shorts", "youtube-shorts": "shorts", "ig": "reels", "instagram": "reels"}
    normalized: List[str] = []
    for item in items:
        mapped = aliases.get(item, item)
        if mapped not in VALID_PLATFORMS:
            raise ValueError(f"Unsupported platform '{item}'. Choose from: {', '.join(VALID_PLATFORMS)}")
        if mapped not in normalized:
            normalized.append(mapped)
    return normalized


def find_raw_videos(raw_dir: Path, extensions: Sequence[str]) -> List[Path]:
    if not raw_dir.exists():
        return []
    ext_set = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions}
    files = [p for p in raw_dir.rglob("*") if p.is_file() and p.suffix.lower() in ext_set]
    return sorted(files, key=lambda p: p.name.lower())


def run_skill_json(
    skill_scripts_dir: Path,
    script_name: str,
    args: Sequence[str],
    check: bool = True,
) -> Dict[str, Any]:
    cmd = [sys.executable, str(skill_scripts_dir / script_name), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"{script_name} failed: {detail}")
    stdout = proc.stdout.strip()
    if not stdout:
        return {"returncode": proc.returncode, "stderr": proc.stderr.strip()}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        first_brace = stdout.find("{")
        last_brace = stdout.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            try:
                return json.loads(stdout[first_brace : last_brace + 1])
            except json.JSONDecodeError:
                pass
        return {
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": proc.stderr.strip(),
        }


def probe_video(skill_scripts_dir: Path, video_path: Path) -> Dict[str, Any]:
    data = run_skill_json(skill_scripts_dir, "probe.py", [str(video_path), "--json"])
    if isinstance(data, list):
        return data[0]
    if "files" in data and isinstance(data["files"], list) and data["files"]:
        return data["files"][0]
    return data


def _overlaps(a: Tuple[float, float], b: Tuple[float, float], min_gap: float) -> bool:
    return not (a[1] + min_gap <= b[0] or b[1] + min_gap <= a[0])


def propose_highlight_windows(
    scenes_data: Dict[str, Any],
    video_duration: float,
    count: int = 3,
    target_sec: float = 22.0,
    min_sec: float = 15.0,
    max_sec: float = 30.0,
    pre_roll_sec: float = 10.0,
    min_gap_sec: float = 5.0,
) -> List[Dict[str, Any]]:
    """Build non-overlapping 15-30s gameplay highlight windows from scenes.py output."""
    if video_duration <= 0:
        return []

    target_len = max(min_sec, min(max_sec, target_sec))
    if video_duration <= max_sec:
        return [
            {
                "start": 0.0,
                "end": round(video_duration, 3),
                "duration": round(video_duration, 3),
                "score": 0.0,
                "reason": "full_short_source",
            }
        ]

    candidates: List[Tuple[float, float, str]] = []

    for peak in scenes_data.get("audio_peaks", []) or []:
        t = peak.get("time") or peak.get("start")
        if t is None:
            continue
        level = peak.get("level")
        rms = peak.get("rms")
        if rms is not None:
            score = float(rms)
        elif level is not None:
            score = float(level)
        else:
            score = 0.0
        candidates.append((float(t), score, "audio_peak"))

    for h in scenes_data.get("highlights", []) or []:
        s = float(h.get("start", 0.0))
        e = float(h.get("end", s + target_len))
        mid = (s + e) / 2.0
        score = float(h.get("score", h.get("energy", -20.0)))
        candidates.append((mid, score, "scene_highlight"))

    if candidates:
        candidates.sort(key=lambda item: item[1], reverse=True)
    else:
        step = max(target_len + min_gap_sec, video_duration / max(count, 1))
        t = target_len / 2.0
        while t < video_duration and len(candidates) < count * 2:
            candidates.append((t, 0.0, "uniform_sample"))
            t += step

    chosen: List[Dict[str, Any]] = []
    chosen_ranges: List[Tuple[float, float]] = []

    for anchor, score, reason in candidates:
        if len(chosen) >= count:
            break
        start_s = max(0.0, anchor - pre_roll_sec)
        end_s = start_s + target_len
        if end_s > video_duration:
            end_s = video_duration
            start_s = max(0.0, end_s - target_len)

        span = (round(start_s, 3), round(end_s, 3))
        if span[1] - span[0] < min_sec - 1e-3:
            continue
        if any(_overlaps(span, prev, min_gap_sec) for prev in chosen_ranges):
            continue

        chosen_ranges.append(span)
        chosen.append(
            {
                "start": span[0],
                "end": span[1],
                "duration": round(span[1] - span[0], 3),
                "anchor": round(anchor, 3),
                "score": round(score, 3),
                "reason": reason,
            }
        )

    chosen.sort(key=lambda item: item["start"])
    return chosen


def build_render_project(
    input_video: Path,
    output_video: Path,
    platform: str,
    start_s: float,
    end_s: float,
    fit_mode: str = "blur",
    fps: Optional[int] = 30,
    title: Optional[str] = None,
    cues_path: Optional[Path] = None,
    srt_path: Optional[Path] = None,
    brand_path: Optional[Path] = None,
    lufs: float = -14.0,
    tp: float = -1.0,
) -> Dict[str, Any]:
    frame_cfg: Dict[str, Any] = {"aspect": "9:16", "width": 1080, "fit": fit_mode}
    if fps:
        frame_cfg["fps"] = int(fps)

    project: Dict[str, Any] = {
        "template": platform,
        "output": str(output_video),
        "clips": [
            {
                "src": str(input_video),
                "in": round(start_s, 3),
                "out": round(end_s, 3),
            }
        ],
        "frame": frame_cfg,
        "graphics": [],
        "overlays": [],
        "loudness": {"lufs": lufs, "tp": tp},
        "export": {"preset": platform, "normalize": True},
        "check": {"platform": platform, "content": True},
    }

    if title:
        hook_end = min(3.0, max(1.0, (end_s - start_s) * 0.25))
        project["graphics"].append(
            {
                "template": "hook",
                "title": title,
                "start": 0,
                "end": round(hook_end, 2),
            }
        )

    if srt_path:
        project["captions"] = {"srt": str(srt_path), "animate": "pop", "karaoke": True}
    elif cues_path:
        project["captions"] = {"text": str(cues_path), "animate": "pop", "karaoke": True}

    if brand_path and brand_path.exists():
        project["brand"] = str(brand_path)

    return project


def render_clip_for_platforms(
    skill_scripts_dir: Path,
    input_video: Path,
    clip_name: str,
    start_s: float,
    end_s: float,
    platforms: Sequence[str],
    output_dir: Path,
    projects_dir: Path,
    fit_mode: str = "blur",
    fps: Optional[int] = 30,
    title: Optional[str] = None,
    cues_path: Optional[Path] = None,
    srt_path: Optional[Path] = None,
    brand_path: Optional[Path] = None,
    lufs: float = -14.0,
    tp: float = -1.0,
    use_hw: bool = False,
    fast: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
    make_sheet: bool = False,
    run_grade: bool = False,
) -> List[Dict[str, Any]]:
    projects_dir.mkdir(parents=True, exist_ok=True)
    results: List[Dict[str, Any]] = []

    for platform in platforms:
        plat_dir = output_dir / platform
        plat_dir.mkdir(parents=True, exist_ok=True)
        out_file = plat_dir / f"{clip_name}_{platform}.mp4"
        proj_file = projects_dir / f"{clip_name}_{platform}.project.json"

        project = build_render_project(
            input_video=input_video.resolve(),
            output_video=out_file.resolve(),
            platform=platform,
            start_s=start_s,
            end_s=end_s,
            fit_mode=fit_mode,
            fps=fps,
            title=title,
            cues_path=cues_path.resolve() if cues_path else None,
            srt_path=srt_path.resolve() if srt_path else None,
            brand_path=brand_path.resolve() if brand_path else None,
            lufs=lufs,
            tp=tp,
        )

        with proj_file.open("w", encoding="utf-8") as fh:
            json.dump(project, fh, indent=2)

        cmd_args = [str(proj_file), "--json-brief"]
        if use_hw:
            cmd_args.append("--hw")
        if fast:
            cmd_args.append("--fast")
        if overwrite:
            cmd_args.append("--overwrite")
        if dry_run:
            cmd_args.append("--dry-run")

        render_res = run_skill_json(skill_scripts_dir, "render.py", cmd_args, check=not dry_run)

        sheet_path: Optional[Path] = None
        if make_sheet and not dry_run and out_file.exists():
            sheets_dir = output_dir / "sheets"
            sheets_dir.mkdir(parents=True, exist_ok=True)
            sheet_path = sheets_dir / f"{clip_name}_{platform}_sheet.png"
            look_args = [
                str(out_file),
                "--tiles",
                "3x2",
                "--safe",
                platform,
                "-o",
                str(sheet_path),
                "--json-brief",
            ]
            if overwrite:
                look_args.append("--overwrite")
            run_skill_json(skill_scripts_dir, "look.py", look_args, check=False)

        grade_res: Optional[Dict[str, Any]] = None
        if run_grade and not dry_run and out_file.exists():
            from virality_grader import grade_video

            grade_res = grade_video(
                skill_scripts_dir=skill_scripts_dir,
                video_path=out_file,
                fmt="short",
                platform=platform,
                project_path=proj_file,
                sheet_path=sheet_path,
                save_report=True,
            )

        results.append(
            {
                "platform": platform,
                "output": str(out_file),
                "project": str(proj_file),
                "sheet": str(sheet_path) if sheet_path else None,
                "grade": grade_res,
                "render": render_res,
            }
        )

    return results


def cmd_scan(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    raw_dir = Path(args.raw_dir or (ROOT_DIR / cfg["raw_footage_dir"])).resolve()
    videos = find_raw_videos(raw_dir, cfg["video_extensions"])
    if not videos:
        print(f"No raw videos found in: {raw_dir}")
        return 0

    report: List[Dict[str, Any]] = []
    for vid in videos:
        probe = probe_video(skill_scripts_dir, vid)
        duration = float(probe.get("duration") or 0.0)
        video_info = probe.get("video") or {}
        entry: Dict[str, Any] = {
            "file": str(vid),
            "name": vid.name,
            "duration_sec": round(duration, 2),
            "resolution": f"{video_info.get('width', '?')}x{video_info.get('height', '?')}",
            "fps": video_info.get("fps"),
            "codec": video_info.get("codec"),
        }
        if args.highlights:
            scenes = run_skill_json(
                skill_scripts_dir,
                "scenes.py",
                [str(vid), "--audio-peaks", "--highlights", str(args.count), "--max-scene", "30", "--json"],
            )
            entry["proposed_clips"] = propose_highlight_windows(
                scenes_data=scenes,
                video_duration=duration,
                count=args.count,
                target_sec=float(cfg.get("default_clip_sec", 22.0)),
                min_sec=float(cfg.get("min_clip_sec", 15.0)),
                max_sec=float(cfg.get("max_clip_sec", 30.0)),
                pre_roll_sec=float(cfg["auto_highlights"].get("pre_roll_sec", 10.0)),
                min_gap_sec=float(cfg["auto_highlights"].get("min_gap_sec", 5.0)),
            )
        report.append(entry)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report:
            print(
                f"{item['name']} | {item['duration_sec']}s | {item['resolution']} "
                f"@ {item['fps']}fps ({item['codec']})"
            )
            for idx, clip in enumerate(item.get("proposed_clips", []), start=1):
                print(
                    f"  clip {idx}: {format_timestamp(clip['start'])} -> {format_timestamp(clip['end'])} "
                    f"({clip['duration']}s, {clip['reason']})"
                )
    return 0


def cmd_clip(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"Input video not found: {input_path}")

    probe = probe_video(skill_scripts_dir, input_path)
    video_duration = float(probe.get("duration") or 0.0)
    min_sec = float(cfg.get("min_clip_sec", 15.0))
    max_sec = float(cfg.get("max_clip_sec", 30.0))

    start_s, end_s = resolve_clip_range(
        start=args.start,
        end=args.end,
        duration=args.duration,
        video_duration=video_duration,
        min_sec=min_sec,
        max_sec=max_sec,
        allow_any_duration=args.allow_any_duration,
    )

    platforms = parse_platforms(args.platforms or ",".join(cfg.get("platforms", VALID_PLATFORMS)))
    fit_mode = args.fit or cfg.get("default_fit", "blur")
    output_dir = Path(args.output_dir or (ROOT_DIR / cfg["output_dir"])).resolve()
    projects_dir = ROOT_DIR / cfg.get("projects_dir", "projects")
    clip_name = sanitize_slug(args.name or f"{input_path.stem}_{int(start_s)}s_{int(end_s)}s")
    brand_path = Path(args.brand).expanduser() if args.brand else (ROOT_DIR / "brand.json")

    results = render_clip_for_platforms(
        skill_scripts_dir=skill_scripts_dir,
        input_video=input_path,
        clip_name=clip_name,
        start_s=start_s,
        end_s=end_s,
        platforms=platforms,
        output_dir=output_dir,
        projects_dir=projects_dir,
        fit_mode=fit_mode,
        fps=args.fps or cfg.get("default_fps", 30),
        title=args.title,
        cues_path=Path(args.cues) if args.cues else None,
        srt_path=Path(args.srt) if args.srt else None,
        brand_path=brand_path if brand_path.exists() else None,
        lufs=float(cfg.get("loudness", {}).get("lufs", -14.0)),
        tp=float(cfg.get("loudness", {}).get("tp", -1.0)),
        use_hw=args.hw or bool(cfg.get("use_hw", False)),
        fast=args.fast,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        make_sheet=args.sheet,
        run_grade=args.grade,
    )

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for res in results:
            status = res["render"].get("status", "ok")
            verified = res["render"].get("verified")
            grade_str = f", grade={res['grade']['score']}/100" if res.get("grade") else ""
            print(f"[{res['platform']}] {res['output']} -> status={status}, verified={verified}{grade_str}")
    return 0


def cmd_auto(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    if args.input:
        videos = [Path(args.input).expanduser().resolve()]
        if not videos[0].is_file():
            raise FileNotFoundError(f"Input video not found: {videos[0]}")
    else:
        raw_dir = Path(args.raw_dir or (ROOT_DIR / cfg["raw_footage_dir"])).resolve()
        videos = find_raw_videos(raw_dir, cfg["video_extensions"])
        if not videos:
            print(f"No raw videos found in: {raw_dir}")
            return 0

    platforms = parse_platforms(args.platforms or ",".join(cfg.get("platforms", VALID_PLATFORMS)))
    fit_mode = args.fit or cfg.get("default_fit", "blur")
    output_dir = Path(args.output_dir or (ROOT_DIR / cfg["output_dir"])).resolve()
    projects_dir = ROOT_DIR / cfg.get("projects_dir", "projects")
    min_sec = float(cfg.get("min_clip_sec", 15.0))
    max_sec = float(cfg.get("max_clip_sec", 30.0))
    target_sec = float(args.clip_length or cfg.get("default_clip_sec", 22.0))
    count = int(args.count or cfg["auto_highlights"].get("clips_per_video", 3))
    brand_path = Path(args.brand).expanduser() if args.brand else (ROOT_DIR / "brand.json")

    all_results: List[Dict[str, Any]] = []
    for vid in videos:
        probe = probe_video(skill_scripts_dir, vid)
        duration = float(probe.get("duration") or 0.0)
        scenes = run_skill_json(
            skill_scripts_dir,
            "scenes.py",
            [str(vid), "--audio-peaks", "--highlights", str(count), "--max-scene", str(int(max_sec)), "--json"],
        )
        windows = propose_highlight_windows(
            scenes_data=scenes,
            video_duration=duration,
            count=count,
            target_sec=target_sec,
            min_sec=min_sec,
            max_sec=max_sec,
            pre_roll_sec=float(cfg["auto_highlights"].get("pre_roll_sec", 10.0)),
            min_gap_sec=float(cfg["auto_highlights"].get("min_gap_sec", 5.0)),
        )
        for idx, win in enumerate(windows, start=1):
            clip_name = sanitize_slug(f"{vid.stem}_clip{idx:02d}_{int(win['start'])}s_{int(win['end'])}s")
            rendered = render_clip_for_platforms(
                skill_scripts_dir=skill_scripts_dir,
                input_video=vid,
                clip_name=clip_name,
                start_s=win["start"],
                end_s=win["end"],
                platforms=platforms,
                output_dir=output_dir,
                projects_dir=projects_dir,
                fit_mode=fit_mode,
                fps=args.fps or cfg.get("default_fps", 30),
                title=args.title,
                brand_path=brand_path if brand_path.exists() else None,
                lufs=float(cfg.get("loudness", {}).get("lufs", -14.0)),
                tp=float(cfg.get("loudness", {}).get("tp", -1.0)),
                use_hw=args.hw or bool(cfg.get("use_hw", False)),
                fast=args.fast,
                overwrite=args.overwrite,
                dry_run=args.dry_run,
                make_sheet=args.sheet,
                run_grade=args.grade,
            )
            all_results.append({"source": str(vid), "window": win, "outputs": rendered})

    if args.json:
        print(json.dumps(all_results, indent=2))
    else:
        for item in all_results:
            win = item["window"]
            print(
                f"{Path(item['source']).name} [{format_timestamp(win['start'])}-{format_timestamp(win['end'])}] "
                f"({win['duration']}s):"
            )
            for out in item["outputs"]:
                print(f"  -> [{out['platform']}] {out['output']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated 15-30s gameplay clip pipeline for YouTube Shorts, TikTok, and Instagram Reels."
    )
    parser.add_argument("--config", help="Path to config.json (default: repo root config.json)")
    parser.add_argument("--skill-dir", help="Path to ffmpeg-skill directory or its scripts/ folder")

    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan raw footage folder and optionally propose 15-30s highlights")
    p_scan.add_argument("--raw-dir", help="Folder containing raw gameplay videos")
    p_scan.add_argument("--highlights", action="store_true", help="Analyze audio peaks and propose 15-30s windows")
    p_scan.add_argument("--count", type=int, default=3, help="Highlights per video when --highlights is set")
    p_scan.add_argument("--json", action="store_true", help="Print JSON output")

    p_clip = sub.add_parser("clip", help="Cut and export a specific 15-30s clip for Shorts, TikTok, and Reels")
    p_clip.add_argument("--input", required=True, help="Path to raw gameplay video")
    p_clip.add_argument("--start", required=True, help="Start time (seconds, mm:ss, or hh:mm:ss)")
    p_clip.add_argument("--end", help="End time (seconds, mm:ss, or hh:mm:ss)")
    p_clip.add_argument("--duration", help="Clip duration in seconds (alternative to --end)")
    p_clip.add_argument("--name", help="Base name for output clip files")
    p_clip.add_argument("--platforms", help="Comma-separated: shorts,tiktok,reels (default from config.json)")
    p_clip.add_argument("--fit", choices=VALID_FITS, help="9:16 framing: blur (default for LoL), crop, or pad")
    p_clip.add_argument("--fps", type=int, help="Target FPS (default 30)")
    p_clip.add_argument("--title", help="Optional 0-3s hook text card")
    p_clip.add_argument("--cues", help="Optional cue file for burned-in animated captions")
    p_clip.add_argument("--srt", help="Optional SRT file for burned-in animated captions")
    p_clip.add_argument("--brand", help="Optional brand.json path")
    p_clip.add_argument("--output-dir", help="Output root directory (default: clips_out)")
    p_clip.add_argument("--allow-any-duration", action="store_true", help="Allow clips outside 15-30s")
    p_clip.add_argument("--hw", action="store_true", help="Use GPU encoding (NVENC) via ffmpeg-skill")
    p_clip.add_argument("--fast", action="store_true", help="Use veryfast x264 preset for quick preview")
    p_clip.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    p_clip.add_argument("--dry-run", action="store_true", help="Generate project.json & plan without rendering")
    p_clip.add_argument("--sheet", action="store_true", help="Generate a 3x2 safe-zone contact sheet PNG")
    p_clip.add_argument("--grade", action="store_true", help="Run format-aware virality grader on output")
    p_clip.add_argument("--json", action="store_true", help="Print JSON output")

    p_auto = sub.add_parser("auto", help="Auto-detect top 15-30s highlights and export across platforms")
    p_auto.add_argument("--input", help="Single raw video (omit to process all files in --raw-dir)")
    p_auto.add_argument("--raw-dir", help="Folder containing raw gameplay videos")
    p_auto.add_argument("--count", type=int, help="Number of 15-30s clips to extract per video")
    p_auto.add_argument("--clip-length", type=float, help="Target clip length in seconds (15-30)")
    p_auto.add_argument("--platforms", help="Comma-separated: shorts,tiktok,reels")
    p_auto.add_argument("--fit", choices=VALID_FITS, help="9:16 framing: blur, crop, or pad")
    p_auto.add_argument("--fps", type=int, help="Target FPS (default 30)")
    p_auto.add_argument("--title", help="Optional 0-3s hook text card")
    p_auto.add_argument("--brand", help="Optional brand.json path")
    p_auto.add_argument("--output-dir", help="Output root directory")
    p_auto.add_argument("--hw", action="store_true", help="Use GPU encoding (NVENC)")
    p_auto.add_argument("--fast", action="store_true", help="Use veryfast x264 preset")
    p_auto.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    p_auto.add_argument("--dry-run", action="store_true", help="Plan without rendering")
    p_auto.add_argument("--sheet", action="store_true", help="Generate contact sheets for visual check")
    p_auto.add_argument("--grade", action="store_true", help="Run format-aware virality grader on outputs")
    p_auto.add_argument("--json", action="store_true", help="Print JSON output")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(Path(args.config) if args.config else None)
    skill_scripts_dir = resolve_skill_scripts_dir(args.skill_dir)

    if args.command == "scan":
        return cmd_scan(args, cfg, skill_scripts_dir)
    if args.command == "clip":
        return cmd_clip(args, cfg, skill_scripts_dir)
    if args.command == "auto":
        return cmd_auto(args, cfg, skill_scripts_dir)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())





