import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import longform_pipeline  # noqa: E402


class TestLongformPipelineUnit(unittest.TestCase):
    def test_parse_clip_spec(self) -> None:
        c1 = longform_pipeline.parse_clip_spec("longform/raw_footage/vod.mp4@1:10-4:30|Lane Phase")
        self.assertEqual(c1["in"], 70.0)
        self.assertEqual(c1["out"], 270.0)
        self.assertEqual(c1["_label"], "Lane Phase")

        c2 = longform_pipeline.parse_clip_spec("longform/raw_footage/intro.mp4")
        self.assertNotIn("in", c2)
        self.assertNotIn("out", c2)

        with self.assertRaises(ValueError):
            longform_pipeline.parse_clip_spec("bad.mp4@5:00-2:00")

    def test_compute_chapters_from_clips(self) -> None:
        clips = [
            {"src": "a.mp4", "in": 0.0, "out": 60.0, "_label": "Intro"},
            {"src": "a.mp4", "in": 120.0, "out": 240.0, "_label": "Teamfight"},
        ]
        chapters = longform_pipeline.compute_chapters_from_clips(clips, {}, transition_dur=0.5)
        self.assertEqual(chapters[0]["at"], "00:00.00")
        self.assertEqual(chapters[0]["title"], "Intro")
        self.assertEqual(chapters[1]["at"], "00:59.50")
        self.assertEqual(chapters[1]["title"], "Teamfight")

    def test_build_longform_project(self) -> None:
        proj = longform_pipeline.build_longform_project(
            clips=[
                {"src": "raw_footage/a.mp4", "in": 10.0, "out": 40.0},
                {"src": "raw_footage/b.mp4", "in": 5.0, "out": 25.0},
            ],
            output_video=Path("longform/exports/ep1_youtube.mp4"),
            fps=60,
            remove_silence=True,
            title="Ranked Climb Ep 1",
        )
        self.assertEqual(proj["template"], "youtube")
        self.assertEqual(proj["frame"], {"aspect": "16:9", "width": 1920, "fps": 60})
        self.assertEqual(proj["transition"]["type"], "fade")
        self.assertIn("silence", proj)
        self.assertEqual(proj["check"]["platform"], "youtube")


class TestLongformPipelineEndToEnd(unittest.TestCase):
    def test_assemble_end_to_end_youtube(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_vid = tmp_path / "vod_sample.mp4"
            out_dir = tmp_path / "exports"
            xml_out = tmp_path / "timeline.xml"

            gen = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=1920x1080:rate=30:duration=12",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=48000:duration=12",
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
                    str(ROOT_DIR / "scripts" / "longform_pipeline.py"),
                    "assemble",
                    "--name",
                    "lf_smoke",
                    "--clip",
                    f"{raw_vid}@0-4|Opening",
                    "--clip",
                    f"{raw_vid}@6-10|Ending",
                    "--fps",
                    "30",
                    "--fast",
                    "--overwrite",
                    "--output-dir",
                    str(out_dir),
                    "--export-timeline",
                    str(xml_out),
                    "--json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(Path(payload["output"]).is_file())
            self.assertTrue(xml_out.is_file())
            self.assertTrue(payload["render"].get("verified"), msg=payload)


if __name__ == "__main__":
    unittest.main()
