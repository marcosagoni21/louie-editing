# Longform YouTube Video Editing Workspace

Dedicated workspace for full **16:9** (`1920x1080`, `60 fps`, `-14 LUFS`) YouTube videos — full-game highlights, montages, guides, and commentary edits — separate from the `15–30s` vertical Shorts/TikTok/Reels pipeline.

## Directory Layout

```text
longform/
├── raw_footage/          # Longform VODs, commentary recordings, B-roll (git-ignored)
├── exports/              # Final 16:9 YouTube MP4s + thumbnail PNGs (git-ignored)
│   └── thumbnails/       # Extracted thumbnail frames & contact sheets
├── projects/             # Generated render manifests (*.project.json) & XML timelines
└── assets/               # Intros, outros, background music beds (git-ignored media)
    ├── intros/
    ├── outros/
    └── music/
```

## Quick Commands (run from repo root)

### 1. Scan longform raw footage
```bash
python scripts/longform_pipeline.py scan
```

### 2. Assemble clips into a 16:9 YouTube video (with intro, outro, music & chapters)
```bash
python scripts/longform_pipeline.py assemble \
  --name "ranked_climb_ep01" \
  --intro longform/assets/intros/intro.mp4 \
  --clip "longform/raw_footage/game1.mp4@02:10-06:30|Early Game Leads" \
  --clip "longform/raw_footage/game1.mp4@18:40-24:15|Baron Teamfight" \
  --outro longform/assets/outros/outro.mp4 \
  --music longform/assets/music/bg_beat.mp3 \
  --title "Road to Challenger - Ep 1" \
  --remove-silence \
  --hw
```

### 3. Auto-cutdown a long VOD into a highlight compilation
```bash
python scripts/longform_pipeline.py cutdown \
  --input longform/raw_footage/full_vod.mp4 \
  --target-minutes 10 \
  --name "vod_highlights" \
  --hw
```

### 4. Export a timeline for DaVinci Resolve / Premiere Pro / Final Cut
Add `--export-timeline longform/projects/ranked_climb_ep01.xml` (or `.fcpxml`) to `assemble` or `cutdown`.

### 5. Extract thumbnail candidates
```bash
python scripts/longform_pipeline.py thumbnail --input longform/exports/ranked_climb_ep01_youtube.mp4 --sheet
```
