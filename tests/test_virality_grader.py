import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import virality_grader  # noqa: E402


class TestViralityGraderUnit(unittest.TestCase):
    def test_infer_format_and_platform(self) -> None:
        short_probe = {"duration": 22.0, "video": {"width": 1080, "height": 1920}}
        self.assertEqual(virality_grader.infer_format_and_platform(short_probe), ("short", "shorts"))

        long_probe = {"duration": 620.0, "video": {"width": 1920, "height": 1080}}
        self.assertEqual(virality_grader.infer_format_and_platform(long_probe), ("longform", "youtube"))

    def test_short_vs_longform_rubric_dimensions(self) -> None:
        check_ok = {
            "rows": [
                {"check": "loudness", "status": "PASS", "value": "-14.1 LUFS"},
                {"check": "true_peak", "status": "PASS", "value": "-1.2 dBTP"},
                {"check": "black", "status": "PASS", "value": "0%"},
                {"check": "frozen", "status": "PASS", "value": "0s"},
                {"check": "silence", "status": "PASS", "value": "0%"},
                {"check": "dropouts", "status": "PASS", "value": "0"},
                {"check": "first_frame", "status": "PASS", "value": "varied"},
            ]
        }
        motion = {
            "scene_count": 6,
            "shot_count": 6,
            "static_ratio": 0.1,
            "avg_flow": 1.5,
            "median_db": -16.0,
            "max_db": -10.0,
            "dynamic_range_db": 6.0,
            "early_short_peak": True,
            "early_long_peak": True,
            "late_payoff": True,
        }
        silence = {
            "silence_count": 0,
            "silence_seconds": 0.0,
            "silence_ratio": 0.0,
            "longest_silence_sec": 0.0,
            "opening_silence_sec": 0.0,
            "trailing_silence_sec": 0.0,
        }
        ink = {"has_ink": True, "ink_fraction": 0.9}

        short_res = virality_grader.score_short(
            probe={"duration": 22.0, "video": {"width": 1080, "height": 1920, "fps": 30}},
            check_data=check_ok,
            motion=motion,
            silence=silence,
            ink=ink,
            project={
                "frame": {"fit": "blur"},
                "graphics": [{"template": "hook", "title": "BARON STEAL"}],
                "captions": {"text": "cues.txt"},
            },
            has_sheet=True,
        )
        self.assertEqual(short_res["total"], 100)
        self.assertIn("climax_and_loop", short_res["breakdown"])

        long_res = virality_grader.score_longform(
            probe={"duration": 480.0, "video": {"width": 1920, "height": 1080, "fps": 60}, "audio": {"channels": 2}},
            check_data=check_ok,
            motion=motion,
            silence=silence,
            ink=ink,
            project={
                "graphics": [{"template": "title", "title": "Road to Challenger"}],
                "chapters": [{"at": "00:00", "title": "Intro"}],
                "transition": {"type": "fade", "duration": 0.4},
                "audio": {"music": "bed.mp3"},
            },
            has_sheet=True,
        )
        self.assertEqual(long_res["total"], 100)
        self.assertIn("structure_and_audio_mix", long_res["breakdown"])


class TestViralityGraderEndToEnd(unittest.TestCase):
    def test_grade_real_short_and_longform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            short_vid = tmp_path / "short_test.mp4"
            long_vid = tmp_path / "long_test.mp4"

            for vid, size, dur in ((short_vid, "1080x1920", "16"), (long_vid, "1920x1080", "12")):
                gen = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"testsrc2=size={size}:rate=30:duration={dur}",
                        "-f",
                        "lavfi",
                        "-i",
                        f"sine=frequency=440:sample_rate=48000:duration={dur}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "ultrafast",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        str(vid),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(gen.returncode, 0, msg=gen.stderr)

            p_short = subprocess.run(
                [sys.executable, str(ROOT_DIR / "scripts" / "virality_grader.py"), str(short_vid), "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_short.returncode, 0, msg=p_short.stdout + p_short.stderr)
            r_short = json.loads(p_short.stdout)
            self.assertEqual(r_short["format"], "short")
            self.assertEqual(r_short["platform"], "shorts")
            self.assertTrue((tmp_path / "short_test.grade.json").is_file())

            p_long = subprocess.run(
                [sys.executable, str(ROOT_DIR / "scripts" / "virality_grader.py"), str(long_vid), "--format", "longform", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_long.returncode, 0, msg=p_long.stdout + p_long.stderr)
            r_long = json.loads(p_long.stdout)
            self.assertEqual(r_long["format"], "longform")
            self.assertEqual(r_long["platform"], "youtube")
            self.assertTrue((tmp_path / "long_test.grade.json").is_file())


if __name__ == "__main__":
    unittest.main()
