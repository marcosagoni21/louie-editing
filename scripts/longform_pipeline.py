#!/usr/bin/env python3
"""Longform 16:9 YouTube video editing pipeline.

Dedicated workspace pipeline under `longform/` for assembling full-length
YouTube videos (gameplay highlights, montages, guides, VOD cutdowns) with
optional intros/outros, silence removal, music ducking, chapter markers,
thumbnail extraction, and NLE timeline XML export.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from clip_pipeline import (  # noqa: E402
    ROOT_DIR,
    find_raw_videos,
    format_timestamp,
    load_config,
    parse_timestamp,
    probe_video,
    resolve_skill_scripts_dir,
    run_skill_json,
    sanitize_slug,
)


def parse_clip_spec(spec: str) -> Dict[str, Any]:
    """Parse 'path.mp4[@start-end][|Chapter Title]' into a render clip entry."""
    label: Optional[str] = None
    body = spec.strip()
    if "|" in body:
        body, label = body.split("|", 1)
        label = label.strip() or None

    in_sec: Optional[float] = None
    out_sec: Optional[float] = None
    if "@" in body:
        src_part, range_part = body.rsplit("@", 1)
        if "-" not in range_part:
            raise ValueError(f"Clip range must be START-END in '{spec}'")
        start_str, end_str = range_part.split("-", 1)
        in_sec = parse_timestamp(start_str)
        out_sec = parse_timestamp(end_str)
        if out_sec <= in_sec:
            raise ValueError(f"Clip end must be > start in '{spec}'")
    else:
        src_part = body

    src_path = Path(src_part.strip()).expanduser()
    clip: Dict[str, Any] = {"src": str(src_path)}
    if in_sec is not None:
        clip["in"] = round(in_sec, 3)
    if out_sec is not None:
        clip["out"] = round(out_sec, 3)
    if label:
        clip["_label"] = label
    return clip


def compute_chapters_from_clips(
    clips: Sequence[Dict[str, Any]],
    durations_by_src: Dict[str, float],
    transition_dur: float = 0.0,
) -> List[Dict[str, str]]:
    """Build YouTube chapter markers from labeled clip specs."""
    chapters: List[Dict[str, str]] = []
    cursor = 0.0
    for idx, clip in enumerate(clips):
        in_s = float(clip.get("in", 0.0))
        out_s = clip.get("out")
        if out_s is not None:
            seg_len = max(0.0, float(out_s) - in_s)
        else:
            seg_len = max(0.0, float(durations_by_src.get(clip["src"], 0.0)) - in_s)
        label = clip.get("_label")
        if label:
            chapters.append({"at": format_timestamp(cursor), "title": label})
        cursor = max(0.0, cursor + seg_len - (transition_dur if idx < len(clips) - 1 else 0.0))
    return chapters


def build_longform_project(
    clips: Sequence[Dict[str, Any]],
    output_video: Path,
    width: int = 1920,
    fps: int = 60,
    transition_type: str = "fade",
    transition_duration: float = 0.4,
    remove_silence: bool = False,
    silence_threshold: float = -38.0,
    min_silence: float = 0.8,
    music_path: Optional[Path] = None,
    music_volume_db: float = -18.0,
    duck_music: bool = True,
    music_fade_out: float = 2.5,
    title: Optional[str] = None,
    subtitle: Optional[str] = None,
    brand_path: Optional[Path] = None,
    chapters: Optional[Sequence[Dict[str, str]]] = None,
    lufs: float = -14.0,
    tp: float = -1.0,
) -> Dict[str, Any]:
    clean_clips: List[Dict[str, Any]] = []
    for c in clips:
        entry: Dict[str, Any] = {"src": str(Path(c["src"]).resolve())}
        if "in" in c:
            entry["in"] = c["in"]
        if "out" in c:
            entry["out"] = c["out"]
        if "speed" in c:
            entry["speed"] = c["speed"]
        clean_clips.append(entry)

    project: Dict[str, Any] = {
        "template": "youtube",
        "output": str(output_video.resolve()),
        "clips": clean_clips,
        "frame": {"aspect": "16:9", "width": int(width), "fps": int(fps)},
        "graphics": [],
        "overlays": [],
        "loudness": {"lufs": lufs, "tp": tp},
        "export": {"preset": "youtube", "normalize": True},
        "check": {"platform": "youtube", "content": True},
    }

    if len(clean_clips) > 1 and transition_type != "none":
        project["transition"] = {"type": transition_type, "duration": float(transition_duration)}

    if remove_silence:
        project["silence"] = {"threshold": float(silence_threshold), "min_silence": float(min_silence)}

    if music_path:
        project["audio"] = {
            "music": str(music_path.resolve()),
            "music_volume": float(music_volume_db),
            "duck": bool(duck_music),
            "music_fade_out": float(music_fade_out),
        }

    if title:
        graphic: Dict[str, Any] = {"template": "title", "title": title, "start": 0, "end": 4}
        if subtitle:
            graphic["subtitle"] = subtitle
        project["graphics"].append(graphic)

    if chapters:
        project["chapters"] = list(chapters)

    if brand_path and brand_path.exists():
        project["brand"] = str(brand_path.resolve())

    return project


def _longform_dirs(cfg: Dict[str, Any]) -> Tuple[Path, Path, Path]:
    lf = cfg.get("longform", {})
    raw_dir = ROOT_DIR / lf.get("raw_footage_dir", "longform/raw_footage")
    exports_dir = ROOT_DIR / lf.get("exports_dir", "longform/exports")
    projects_dir = ROOT_DIR / lf.get("projects_dir", "longform/projects")
    return raw_dir, exports_dir, projects_dir


def _run_render_project(
    skill_scripts_dir: Path,
    project: Dict[str, Any],
    proj_file: Path,
    use_hw: bool = False,
    fast: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
    export_timeline: Optional[Path] = None,
) -> Dict[str, Any]:
    proj_file.parent.mkdir(parents=True, exist_ok=True)
    Path(project["output"]).parent.mkdir(parents=True, exist_ok=True)
    with proj_file.open("w", encoding="utf-8") as fh:
        json.dump(project, fh, indent=2)

    if export_timeline:
        export_timeline.parent.mkdir(parents=True, exist_ok=True)
        run_skill_json(
            skill_scripts_dir,
            "render.py",
            [str(proj_file), "--export-timeline", str(export_timeline)],
            check=True,
        )

    cmd_args = [str(proj_file), "--json-brief"]
    if use_hw:
        cmd_args.append("--hw")
    if fast:
        cmd_args.append("--fast")
    if overwrite:
        cmd_args.append("--overwrite")
    if dry_run:
        cmd_args.append("--dry-run")

    return run_skill_json(skill_scripts_dir, "render.py", cmd_args, check=not dry_run)


def cmd_scan(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    default_raw, _, _ = _longform_dirs(cfg)
    raw_dir = Path(args.raw_dir).expanduser().resolve() if args.raw_dir else default_raw.resolve()
    videos = find_raw_videos(raw_dir, cfg["video_extensions"])
    if not videos:
        print(f"No longform raw videos found in: {raw_dir}")
        return 0

    rows: List[Dict[str, Any]] = []
    for vid in videos:
        probe = probe_video(skill_scripts_dir, vid)
        vinfo = probe.get("video") or {}
        rows.append(
            {
                "file": str(vid),
                "name": vid.name,
                "duration_sec": round(float(probe.get("duration") or 0.0), 2),
                "resolution": f"{vinfo.get('width', '?')}x{vinfo.get('height', '?')}",
                "fps": vinfo.get("fps"),
                "codec": vinfo.get("codec"),
            }
        )

    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            print(
                f"{row['name']} | {format_timestamp(row['duration_sec'])} ({row['duration_sec']}s) | "
                f"{row['resolution']} @ {row['fps']}fps ({row['codec']})"
            )
    return 0


def cmd_assemble(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    _, exports_dir, projects_dir = _longform_dirs(cfg)
    lf = cfg.get("longform", {})
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else exports_dir.resolve()

    clips: List[Dict[str, Any]] = []
    if args.intro:
        clips.append({"src": str(Path(args.intro).expanduser().resolve()), "_label": "Intro"})

    if args.edl:
        edl_path = Path(args.edl).expanduser().resolve()
        with edl_path.open("r", encoding="utf-8") as fh:
            edl_items = json.load(fh)
        for item in edl_items:
            clips.append(item)

    for spec in args.clip or []:
        clips.append(parse_clip_spec(spec))

    if args.outro:
        clips.append({"src": str(Path(args.outro).expanduser().resolve()), "_label": "Outro"})

    if not clips:
        raise ValueError("Provide at least one --clip or --edl input.")

    durations_by_src: Dict[str, float] = {}
    for c in clips:
        src_path = Path(c["src"]).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Clip source not found: {src_path}")
        c["src"] = str(src_path)
        if "out" not in c and str(src_path) not in durations_by_src:
            probe = probe_video(skill_scripts_dir, src_path)
            durations_by_src[str(src_path)] = float(probe.get("duration") or 0.0)

    chapters = None
    if args.chapters:
        ch_path = Path(args.chapters).expanduser().resolve()
        chapters = [
            {"at": line.split(" ", 1)[0], "title": line.split(" ", 1)[1]}
            for line in ch_path.read_text(encoding="utf-8").splitlines()
            if " " in line.strip()
        ]
    else:
        auto_ch = compute_chapters_from_clips(
            clips,
            durations_by_src,
            transition_dur=float(args.transition_duration) if args.transition != "none" else 0.0,
        )
        if auto_ch:
            chapters = auto_ch

    slug = sanitize_slug(args.name or Path(clips[0]["src"]).stem)
    out_file = out_dir / f"{slug}_youtube.mp4"
    proj_file = projects_dir / f"{slug}_youtube.project.json"
    brand_path = Path(args.brand).expanduser() if args.brand else (ROOT_DIR / "brand.json")
    duck_cfg = lf.get("music_ducking", {})

    project = build_longform_project(
        clips=clips,
        output_video=out_file,
        width=int(args.width or 1920),
        fps=int(args.fps or lf.get("default_fps", 60)),
        transition_type=args.transition,
        transition_duration=float(args.transition_duration),
        remove_silence=args.remove_silence,
        music_path=Path(args.music).expanduser() if args.music else None,
        music_volume_db=float(duck_cfg.get("volume_db", -18.0)),
        duck_music=bool(duck_cfg.get("duck", True)),
        music_fade_out=float(duck_cfg.get("fade_out_sec", 2.5)),
        title=args.title,
        subtitle=args.subtitle,
        brand_path=brand_path if brand_path.exists() else None,
        chapters=chapters,
        lufs=float(lf.get("loudness", {}).get("lufs", -14.0)),
        tp=float(lf.get("loudness", {}).get("tp", -1.0)),
    )

    timeline_path = Path(args.export_timeline).expanduser().resolve() if args.export_timeline else None
    render_res = _run_render_project(
        skill_scripts_dir=skill_scripts_dir,
        project=project,
        proj_file=proj_file,
        use_hw=args.hw or bool(cfg.get("use_hw", False)),
        fast=args.fast,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        export_timeline=timeline_path,
    )

    grade_res: Optional[Dict[str, Any]] = None
    if args.grade and not args.dry_run and out_file.exists():
        from virality_grader import grade_video

        grade_res = grade_video(
            skill_scripts_dir=skill_scripts_dir,
            video_path=out_file,
            fmt="longform",
            platform="youtube",
            project_path=proj_file,
            save_report=True,
        )

    payload = {
        "output": str(out_file),
        "project": str(proj_file),
        "timeline": str(timeline_path) if timeline_path else None,
        "chapters": chapters or [],
        "grade": grade_res,
        "render": render_res,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        grade_str = f", grade={grade_res['score']}/100" if grade_res else ""
        print(f"[youtube] {out_file} -> status={render_res.get('status', 'ok')}, verified={render_res.get('verified')}{grade_str}")
        if chapters:
            print("Chapters:")
            for ch in chapters:
                print(f"  {ch['at']} {ch['title']}")
    return 0


def cmd_cutdown(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    _, exports_dir, projects_dir = _longform_dirs(cfg)
    lf = cfg.get("longform", {})
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"Input video not found: {input_path}")

    target_sec = max(60.0, float(args.target_minutes) * 60.0)
    scenes = run_skill_json(
        skill_scripts_dir,
        "scenes.py",
        [
            str(input_path),
            "--highlights",
            str(args.segments),
            "--target",
            str(int(target_sec)),
            "--max-scene",
            str(int(args.max_segment_sec)),
            "--json",
        ],
    )
    highlights = sorted(scenes.get("highlights", []) or [], key=lambda h: float(h.get("start", 0.0)))
    if not highlights:
        raise RuntimeError(f"No highlight segments detected in {input_path}")

    clips: List[Dict[str, Any]] = []
    if args.intro:
        clips.append({"src": str(Path(args.intro).expanduser().resolve()), "_label": "Intro"})
    for idx, h in enumerate(highlights, start=1):
        clips.append(
            {
                "src": str(input_path),
                "in": round(float(h["start"]), 3),
                "out": round(float(h["end"]), 3),
                "_label": f"Highlight {idx}",
            }
        )
    if args.outro:
        clips.append({"src": str(Path(args.outro).expanduser().resolve()), "_label": "Outro"})

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else exports_dir.resolve()
    slug = sanitize_slug(args.name or f"{input_path.stem}_cutdown")
    out_file = out_dir / f"{slug}_youtube.mp4"
    proj_file = projects_dir / f"{slug}_youtube.project.json"
    duck_cfg = lf.get("music_ducking", {})

    chapters = compute_chapters_from_clips(
        clips,
        {},
        transition_dur=float(args.transition_duration) if args.transition != "none" else 0.0,
    )
    project = build_longform_project(
        clips=clips,
        output_video=out_file,
        width=int(args.width or 1920),
        fps=int(args.fps or lf.get("default_fps", 60)),
        transition_type=args.transition,
        transition_duration=float(args.transition_duration),
        remove_silence=args.remove_silence,
        music_path=Path(args.music).expanduser() if args.music else None,
        music_volume_db=float(duck_cfg.get("volume_db", -18.0)),
        duck_music=bool(duck_cfg.get("duck", True)),
        music_fade_out=float(duck_cfg.get("fade_out_sec", 2.5)),
        title=args.title,
        chapters=chapters,
        lufs=float(lf.get("loudness", {}).get("lufs", -14.0)),
        tp=float(lf.get("loudness", {}).get("tp", -1.0)),
    )

    timeline_path = Path(args.export_timeline).expanduser().resolve() if args.export_timeline else None
    render_res = _run_render_project(
        skill_scripts_dir=skill_scripts_dir,
        project=project,
        proj_file=proj_file,
        use_hw=args.hw or bool(cfg.get("use_hw", False)),
        fast=args.fast,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        export_timeline=timeline_path,
    )
    grade_res: Optional[Dict[str, Any]] = None
    if args.grade and not args.dry_run and out_file.exists():
        from virality_grader import grade_video

        grade_res = grade_video(
            skill_scripts_dir=skill_scripts_dir,
            video_path=out_file,
            fmt="longform",
            platform="youtube",
            project_path=proj_file,
            save_report=True,
        )

    payload = {"output": str(out_file), "project": str(proj_file), "chapters": chapters, "grade": grade_res, "render": render_res}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        grade_str = f", grade={grade_res['score']}/100" if grade_res else ""
        print(f"[youtube-cutdown] {out_file} -> status={render_res.get('status', 'ok')}, verified={render_res.get('verified')}{grade_str}")
    return 0


def cmd_thumbnail(args: argparse.Namespace, cfg: Dict[str, Any], skill_scripts_dir: Path) -> int:
    _, exports_dir, _ = _longform_dirs(cfg)
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"Video not found: {input_path}")

    thumb_dir = (Path(args.output_dir).expanduser().resolve() if args.output_dir else (exports_dir / "thumbnails").resolve())
    thumb_dir.mkdir(parents=True, exist_ok=True)
    look_args = [str(input_path)]
    if args.at:
        for ts in args.at:
            look_args.extend(["--at", str(parse_timestamp(ts))])
        look_args.extend(["-o", str(thumb_dir / f"{input_path.stem}_thumb"), "--json-brief"])
    else:
        look_args.extend(["--tiles", "4x3", "-o", str(thumb_dir / f"{input_path.stem}_sheet.png"), "--json-brief"])
    if args.overwrite:
        look_args.append("--overwrite")

    res = run_skill_json(skill_scripts_dir, "look.py", look_args, check=True)
    print(json.dumps(res, indent=2) if args.json else f"Saved thumbnail output under: {thumb_dir}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Longform 16:9 YouTube video assembly and editing pipeline.")
    parser.add_argument("--config", help="Path to config.json")
    parser.add_argument("--skill-dir", help="Path to ffmpeg-skill scripts folder")

    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan longform raw_footage folder for input videos")
    p_scan.add_argument("--raw-dir", help="Raw footage directory (default: longform/raw_footage)")
    p_scan.add_argument("--json", action="store_true", help="Print JSON output")

    p_ass = sub.add_parser("assemble", help="Assemble clips, intro/outro, music & chapters into a 16:9 YouTube video")
    p_ass.add_argument("--name", help="Base name for export output")
    p_ass.add_argument("--clip", action="append", help="Clip spec 'path.mp4[@start-end][|Chapter Title]' (repeatable)")
    p_ass.add_argument("--edl", help="Path to JSON EDL array of clips")
    p_ass.add_argument("--intro", help="Intro video path")
    p_ass.add_argument("--outro", help="Outro video path")
    p_ass.add_argument("--music", help="Background music bed path")
    p_ass.add_argument("--title", help="Main title for graphics layer")
    p_ass.add_argument("--subtitle", help="Subtitle for title graphic")
    p_ass.add_argument("--transition", choices=["fade", "dissolve", "wipe", "none"], default="fade")
    p_ass.add_argument("--transition-duration", type=float, default=0.4)
    p_ass.add_argument("--remove-silence", action="store_true", help="Auto-remove silent dead air")
    p_ass.add_argument("--chapters", help="Path to chapters text file (e.g. '00:00 Intro')")
    p_ass.add_argument("--brand", help="Path to brand.json")
    p_ass.add_argument("--width", type=int, help="Output width (default 1920)")
    p_ass.add_argument("--fps", type=int, help="Output FPS (default 60)")
    p_ass.add_argument("--output-dir", help="Output export folder")
    p_ass.add_argument("--export-timeline", help="Export DaVinci/Premiere XML timeline path (.xml or .fcpxml)")
    p_ass.add_argument("--hw", action="store_true", help="Use GPU encoding (NVENC)")
    p_ass.add_argument("--fast", action="store_true", help="Use fast x264 preset")
    p_ass.add_argument("--overwrite", action="store_true", help="Overwrite existing files")
    p_ass.add_argument("--dry-run", action="store_true", help="Generate project JSON without rendering")
    p_ass.add_argument("--grade", action="store_true", help="Run longform virality grader on output")
    p_ass.add_argument("--json", action="store_true", help="Print JSON output")

    p_cut = sub.add_parser("cutdown", help="Auto-cutdown a long VOD into a highlight compilation")
    p_cut.add_argument("--input", required=True, help="Input longform VOD")
    p_cut.add_argument("--name", help="Base name for export")
    p_cut.add_argument("--target-minutes", type=float, default=10.0, help="Target duration in minutes")
    p_cut.add_argument("--segments", type=int, default=8, help="Number of highlight segments to pick")
    p_cut.add_argument("--max-segment-sec", type=float, default=90.0, help="Max length per segment")
    p_cut.add_argument("--intro", help="Intro video path")
    p_cut.add_argument("--outro", help="Outro video path")
    p_cut.add_argument("--music", help="Background music bed path")
    p_cut.add_argument("--title", help="Title graphic")
    p_cut.add_argument("--transition", choices=["fade", "dissolve", "wipe", "none"], default="fade")
    p_cut.add_argument("--transition-duration", type=float, default=0.4)
    p_cut.add_argument("--remove-silence", action="store_true")
    p_cut.add_argument("--width", type=int)
    p_cut.add_argument("--fps", type=int)
    p_cut.add_argument("--output-dir")
    p_cut.add_argument("--export-timeline")
    p_cut.add_argument("--hw", action="store_true")
    p_cut.add_argument("--fast", action="store_true")
    p_cut.add_argument("--overwrite", action="store_true")
    p_cut.add_argument("--dry-run", action="store_true")
    p_cut.add_argument("--grade", action="store_true", help="Run longform virality grader on output")
    p_cut.add_argument("--json", action="store_true")

    p_thumb = sub.add_parser("thumbnail", help="Extract thumbnail frame candidates or contact sheet PNGs")
    p_thumb.add_argument("--input", required=True, help="Video path")
    p_thumb.add_argument("--at", action="append", help="Seek timestamp(s) e.g. --at 12.5 (repeatable)")
    p_thumb.add_argument("--sheet", action="store_true", help="Generate a 4x3 contact sheet PNG")
    p_thumb.add_argument("--output-dir", help="Output directory for PNGs")
    p_thumb.add_argument("--overwrite", action="store_true")
    p_thumb.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(Path(args.config) if args.config else None)
    skill_scripts_dir = resolve_skill_scripts_dir(args.skill_dir)

    if args.command == "scan":
        return cmd_scan(args, cfg, skill_scripts_dir)
    if args.command == "assemble":
        return cmd_assemble(args, cfg, skill_scripts_dir)
    if args.command == "cutdown":
        return cmd_cutdown(args, cfg, skill_scripts_dir)
    if args.command == "thumbnail":
        return cmd_thumbnail(args, cfg, skill_scripts_dir)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())




