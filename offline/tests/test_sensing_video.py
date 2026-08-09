from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "analyze_sensing_recording.py"
_SPEC = importlib.util.spec_from_file_location("analyze_sensing_recording_video", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
sensing = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = sensing
_SPEC.loader.exec_module(sensing)


class SensingVideoTests(unittest.TestCase):
    def test_missing_ffmpeg_returns_warning(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            frame = output / "frame0.png"
            frame.write_bytes(b"png")
            with mock.patch.object(sensing.shutil, "which", return_value=None):
                videos, warnings = sensing._create_video_variants(
                    output,
                    {("dataset", "bs_monostatic_rx_ch0"): [frame]},
                    ffmpeg=None,
                )
        self.assertEqual(videos, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("ffmpeg", warnings[0])

    def test_creates_both_slow_motion_variants(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            frames = []
            for index in range(2):
                path = output / f"frame{index}.png"
                path.write_bytes(b"png")
                frames.append(path)

            def fake_run(command, **kwargs):
                Path(command[-1]).write_bytes(b"mp4")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sensing.subprocess, "run", side_effect=fake_run):
                videos, warnings = sensing._create_video_variants(
                    output,
                    {("dataset", "ue_bistatic"): frames},
                    ffmpeg="ffmpeg",
                )

            self.assertEqual(warnings, [])
            self.assertEqual({item["speed"] for item in videos}, {0.1, 0.01})
            self.assertTrue(all(Path(item["path"]).is_file() for item in videos))
            self.assertFalse(list(output.glob("*.ffconcat")))


if __name__ == "__main__":
    unittest.main()
