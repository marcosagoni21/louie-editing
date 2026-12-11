# louie-editing

Automated **15–30 second** vertical gameplay clipping pipeline for **League of Legends** and other games, exporting platform-verified `9:16` (`1080x1920`) videos for **YouTube Shorts**, **TikTok**, and **Instagram Reels**.

Built on top of [`kajisho5/ffmpeg-skill`](https://github.com/kajisho5/ffmpeg-skill) (41 local FFmpeg tools) and the [`affaan-m/ecc` `video-editing`](https://github.com/affaan-m/ecc) workflow, running 100% locally with Python + FFmpeg.

## Folder Structure

```text
.
├── raw_footage/          # Drop raw gameplay VODs/clips here for Shorts (git-ignored)
├── clips_out/            # Rendered 15-30s vertical deliverables (git-ignored)
│   ├── shorts/           # YouTube Shorts (1080x1920, -14 LUFS)
│   ├── tiktok/           # TikTok (1080x1920, -14 LUFS)
│   ├── reels/            # Instagram Reels (1080x1920, -14 LUFS)
│   └── sheets/           # Optional 3x2 visual check contact sheets
├── longform/             # Separate workspace for full 16:9 YouTube videos
│   ├── raw_footage/      # Longform VODs & commentary recordings (git-ignored)
│   ├── exports/          # Rendered 1920x1080 YouTube MP4s + thumbnails (git-ignored)
│   ├── projects/         # Longform project manifests & DaVinci/Premiere XML timelines
│   ├── assets/           # Intros, outros, and background music beds
│   └── README.md         # Longform workflow guide
├── assets/               # Shared logos, fonts, overlays
├── projects/             # Generated short-form project.json manifests
├── scripts/
│   ├── clip_pipeline.py      # Short-form 15-30s CLI (scan, clip, auto)
│   └── longform_pipeline.py  # Longform 16:9 YouTube CLI (scan, assemble, cutdown, thumbnail)
├── tests/
│   ├── test_clip_pipeline.py
│   └── test_longform_pipeline.py
├── config.json           # Default settings for both short-form & longform
└── brand.example.json    # Optional branding template (copy to brand.json)
```

## Prerequisites

- **Python 3.10+** (verified on 3.13)
- **FFmpeg 6.1+** (verified on 9.1)
- **`ffmpeg-skill`** installed in `~/.cline/skills/ffmpeg-skill` (or set `FFMPEG_SKILL_DIR`)

## Usage

### 1. Scan raw footage & find highlight moments
Put your raw recordings in `raw_footage/` (or pass `--raw-dir "D:\Recordings\LoL"`):

```bash
python scripts/clip_pipeline.py scan --highlights
```

### 2. Cut a specific 15–30s play and export to YouTube Shorts, TikTok & Reels

```bash
python scripts/clip_pipeline.py clip \
  --input raw_footage/lol_match_01.mp4 \
  --start 12:34 \
  --duration 22 \
  --title "BARON STEAL + QUADRA" \
  --fit blur \
  --sheet
```

- `--fit blur` *(default)*: keeps the entire `16:9` gameplay HUD/minimap centered on a blurred `9:16` background.
- `--fit crop`: zooms into the center `9:16` slice.
- `--hw`: enable NVIDIA NVENC GPU acceleration.
- `--cues cues.txt` or `--srt subs.srt`: burn in animated pop/karaoke captions inside platform safe zones.

### 3. Auto-clip highlights from a folder of raw gameplay

```bash
python scripts/clip_pipeline.py auto --count 3 --clip-length 22 --hw
```

## Longform YouTube Videos (`longform/`)

For full-length **16:9** YouTube videos (`1920x1080`, `60 fps`, `-14 LUFS`), use the separate `longform/` workspace and `scripts/longform_pipeline.py` (see [`longform/README.md`](longform/README.md) for all options):

```bash
# Scan longform VODs
python scripts/longform_pipeline.py scan

# Assemble segments + intro/outro + background music + chapters + Premiere/Resolve XML
python scripts/longform_pipeline.py assemble \
  --name "ranked_climb_ep01" \
  --clip "longform/raw_footage/game1.mp4@02:10-06:30|Early Game" \
  --clip "longform/raw_footage/game1.mp4@18:40-24:15|Baron Fight" \
  --remove-silence \
  --export-timeline longform/projects/ranked_climb_ep01.xml \
  --hw

# Auto-cutdown a long VOD to ~10 minutes
python scripts/longform_pipeline.py cutdown --input longform/raw_footage/vod.mp4 --target-minutes 10 --hw
```

## Virality Grader (`scripts/virality_grader.py`)

Both short-form clips and longform YouTube videos have dedicated **100-point rubrics** (5 dimensions x 20 pts) using real `ffmpeg-skill` measurements:

- **Short-form (`--format short`)**: Technical Integrity (`1080x1920`, `-14 LUFS`, 0 defects), Stop / First-3s Hook Power, Retention & Pacing (`15–30s`, dead air, motion flow), Climax & Loop Curve (late payoff & tight ending), Packaging & Safe Zones (`--title`, captions, `--sheet`).
- **Longform (`--format longform`)**: YouTube Technical (`1920x1080`, `60 fps` preferred, `-14 LUFS`), Opening Hook (first 15–20s), Pacing & Dead-Air Control, Structure & Audio Mix (chapters, transitions, stereo/ducked music), Packaging & Thumbnails.

```bash
# Grade any exported video standalone (auto-detects short vs longform)
python scripts/virality_grader.py clips_out/shorts/play_shorts.mp4 --project projects/play_shorts.project.json
python scripts/virality_grader.py longform/exports/ep01_youtube.mp4 --project longform/projects/ep01_youtube.project.json

# Or pass --grade directly while clipping/assembling:
python scripts/clip_pipeline.py clip --input raw_footage/match.mp4 --start 12:34 --duration 22 --title "BARON STEAL" --sheet --grade
python scripts/longform_pipeline.py assemble --name ep01 --clip "longform/raw_footage/vod.mp4@0:00-8:30|Game 1" --grade
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```
