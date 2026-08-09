from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from offline.tests.synthetic_dataset import build_pair


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_recording.py"
_SPEC = importlib.util.spec_from_file_location("check_recording", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
check_recording = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = check_recording
_SPEC.loader.exec_module(check_recording)


class RecordingCheckTests(unittest.TestCase):
    def _recording(self) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        bs, ue = build_pair(root)
        for dataset in (bs, ue):
            manifest_path = dataset / "dataset.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            # Legacy/synthetic fixtures do not contain the complete four-link
            # role set, so keep the profile unspecified. Real current
            # communication_full/isac_full recordings are checked for all four.
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            with (dataset / "index.jsonl").open(encoding="utf-8") as index_file:
                frame_count = sum(1 for _ in index_file)
            stats = {
                "frames_committed": frame_count,
                "frames_dropped_queue_full": 0,
                "writer_failures": 0,
                "events_dropped_queue_full": 0,
                "frames_not_submitted": 0,
            }
            (dataset / "recorder_stats.json").write_text(
                json.dumps(stats, indent=2) + "\n", encoding="utf-8"
            )
        return root

    def test_complete_pair_passes(self):
        report = check_recording.inspect_recording(self._recording())
        self.assertTrue(report["health_ok"])
        self.assertEqual(report["dataset_count"], 2)

    def test_recorder_loss_fails(self):
        root = self._recording()
        stats_path = root / "synthetic_bs_dataset" / "recorder_stats.json"
        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        stats["writer_failures"] = 1
        stats_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")

        report = check_recording.inspect_recording(root)

        self.assertFalse(report["health_ok"])
        self.assertTrue(any(item["code"] == "recorder_loss" for item in report["errors"]))

    def test_no_argument_uses_directory_chooser(self):
        root = self._recording()
        with mock.patch.object(check_recording, "choose_directory", return_value=root):
            result = check_recording.main([])

        self.assertEqual(result, 0)
        self.assertTrue((root / "analysis" / "recording_check.json").is_file())


if __name__ == "__main__":
    unittest.main()
