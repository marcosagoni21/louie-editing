# louie-editing

Automated **15–30 second** vertical gameplay clipping pipeline for **League of Legends** and other games, exporting platform-verified `9:16` (`1080x1920`) videos for **YouTube Shorts**, **TikTok**, and **Instagram Reels**.

Built on top of [`kajisho5/ffmpeg-skill`](https://github.com/kajisho5/ffmpeg-skill) (41 local FFmpeg tools) and the [`affaan-m/ecc` `video-editing`](https://github.com/affaan-m/ecc) workflow, running 100% locally with Python + FFmpeg.

## Folder Structure

```text
.
├── raw_footage/          # Drop raw gameplay VODs/clips here (git-ignored)
├── clips_out/            # Rendered deliverables (git-ignored)
│   ├── shorts/           # YouTube Shorts (1080x1920, -14 LUFS)
│   ├── tiktok/           # TikTok (1080x1920, -14 LUFS)
│   ├── reels/            # Instagram Reels (1080x1920, -14 LUFS)
│   └── sheets/           # Optional 3x2 visual check contact sheets
├── assets/               # Optional logo, music beds, SFX, fonts
├── projects/             # Generated ffmpeg-skill project.json manifests
├── scripts/
│   └── clip_pipeline.py  # Main CLI (scan, clip, auto)
├── tests/
│   └── test_clip_pipeline.py
├── config.json           # Default clip lengths, platforms, fit mode, loudness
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

## Running Tests

```bash
python -m unittest discover -s tests -v
```
