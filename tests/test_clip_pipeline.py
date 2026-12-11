import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import clip_pipeline  # noqa: E402


class TestClipPipelineUnit(unittest.TestCase):
    def test_parse_timestamp(self) -> None:
        self.assertEqual(clip_pipeline.parse_timestamp("15"), 15.0)
        self.assertEqual(clip_pipeline.parse_timestamp("1:30"), 90.0)
        self.assertEqual(clip_pipeline.parse_timestamp("01:02:05.5"), 3725.5)
        with self.assertRaises(ValueError):
            clip_pipeline.parse_timestamp("-5")

    def test_resolve_clip_range_validates_15_to_30s(self) -> None:
        start_s, end_s = clip_pipeline.resolve_clip_range("0:10", None, 20, 120.0)
        self.assertEqual((start_s, end_s), (10.0, 30.0))

        with self.assertRaises(ValueError):
            clip_pipeline.resolve_clip_range("0:10", "0:18", None, 120.0)

        with self.assertRaises(ValueError):
            clip_pipeline.resolve_clip_range("0:10", "0:55", None, 120.0)

        s2, e2 = clip_pipeline.resolve_clip_range(
            "0:10", "0:55", None, 120.0, allow_any_duration=True
        )
        self.assertEqual((s2, e2), (10.0, 55.0))

    def test_parse_platforms_aliases(self) -> None:
        self.assertEqual(
            clip_pipeline.parse_platforms("youtube-shorts, tiktok, instagram"),
            ["shorts", "tiktok", "reels"],
        )

    def test_propose_highlight_windows_non_overlapping(self) -> None:
        scenes_data = {
            "audio_peaks": [
                {"time": 18.0, "level": -4.0},
                {"time": 21.0, "level": -5.0},
                {"time": 65.0, "level": -3.0},
                {"time": 110.0, "level": -6.0},
            ]
        }
        windows = clip_pipeline.propose_highlight_windows(
            scenes_data=scenes_data,
            video_duration=150.0,
            count=3,
            target_sec=20.0,
            min_sec=15.0,
            max_sec=30.0,
            pre_roll_sec=8.0,
            min_gap_sec=5.0,
        )
        self.assertEqual(len(windows), 3)
        for w in windows:
            self.assertGreaterEqual(w["duration"], 15.0)
            self.assertLessEqual(w["duration"], 30.0)
        for a, b in zip(windows, windows[1:]):
            self.assertGreaterEqual(b["start"] - a["end"], 5.0)

    def test_build_render_project_structure(self) -> None:
        proj = clip_pipeline.build_render_project(
            input_video=Path("raw_footage/game.mp4"),
            output_video=Path("clips_out/shorts/play_shorts.mp4"),
            platform="shorts",
            start_s=12.0,
            end_s=34.0,
            fit_mode="blur",
            title="PENTAKILL",
        )
        self.assertEqual(proj["template"], "shorts")
        self.assertEqual(proj["frame"]["fit"], "blur")
        self.assertEqual(proj["clips"][0]["in"], 12.0)
        self.assertEqual(proj["clips"][0]["out"], 34.0)
        self.assertEqual(proj["graphics"][0]["template"], "hook")
        self.assertEqual(proj["check"]["platform"], "shorts")

    def test_skill_scripts_discovered(self) -> None:
        scripts_dir = clip_pipeline.resolve_skill_scripts_dir()
        self.assertTrue((scripts_dir / "render.py").is_file())
        self.assertTrue((scripts_dir / "scenes.py").is_file())


class TestClipPipelineEndToEnd(unittest.TestCase):
    def test_clip_end_to_end_real_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_vid = tmp_path / "sample_lol.mp4"
            out_dir = tmp_path / "out"

            gen = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=1280x720:rate=30:duration=25",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=48000:duration=25",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(raw_vid),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT_DIR / "scripts" / "clip_pipeline.py"),
                    "clip",
                    "--input",
                    str(raw_vid),
                    "--start",
                    "2",
                    "--duration",
                    "16",
                    "--platforms",
                    "shorts,tiktok,reels",
                    "--fit",
                    "blur",
                    "--fast",
                    "--overwrite",
                    "--output-dir",
                    str(out_dir),
                    "--name",
                    "smoke_test",
                    "--json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            results = json.loads(proc.stdout)
            self.assertEqual(len(results), 3)
            for item in results:
                out_file = Path(item["output"])
                self.assertTrue(out_file.is_file(), f"Missing output: {out_file}")
                self.assertTrue(
                    item["render"].get("verified"),
                    f"Output failed verification for {item['platform']}: {item['render']}",
                )


if __name__ == "__main__":
    unittest.main()
