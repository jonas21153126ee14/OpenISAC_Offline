"""Isolation launchers must explicitly retain manual CPU placement."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import config_web_editor as editor
import isolate_cpus as isolate


class CpuLaunchers(unittest.TestCase):
    def test_isolation_wrapper_overrides_auto_with_manual(self):
        with patch.object(isolate, "load_saved_plan", return_value=None), \
             patch.object(isolate, "total_cpu_count", return_value=8), \
             patch.object(isolate.subprocess, "call", return_value=0) as run:
            self.assertEqual(isolate.run_application(["./BS"], cwd=ROOT), 0)
        command = run.call_args.args[0]
        self.assertIn("--setenv=OPENISAC_CPU_AFFINITY=manual", command)
        self.assertEqual(command[-1], "./BS")

    def test_web_isolation_override_and_direct_launch(self):
        for isolated in (False, True):
            with self.subTest(isolated=isolated):
                controller = editor.ProcessController("BS", ROOT, "./BS", ROOT / "scripts/isolate_cpus.py")
                process = Mock()
                process.poll.return_value = None
                process.pid = 123
                with patch.object(controller, "_run_checked"), \
                     patch.object(controller, "_cleanup_unit"), \
                     patch.object(controller, "_popen_checked", return_value=process) as run, \
                     patch.object(editor.threading.Thread, "start"):
                    controller.start("./BS", {"isolated_cpu_spec": "2,3", "process_cpu_spec": "0-7"}, isolated)
                command = run.call_args.args[0]
                self.assertEqual("--setenv=OPENISAC_CPU_AFFINITY=manual" in command, isolated)
                self.assertEqual(command[-1], "./BS")

    def test_web_schema_retains_cpu_policy_on_roundtrip(self):
        for role in ("BS", "UE"):
            data, layout, _, _ = editor.load_yaml_with_layout(
                role.lower(), ROOT / f"config/{role}_Sim_Record.yaml", ())
            rendered = yaml.safe_load(editor.render_yaml(role.lower(), layout, data))
            self.assertEqual(rendered["cpu_cores"]["affinity_mode"], "auto")
            self.assertEqual(rendered["cpu_cores"]["reserved_physical_cores"], 2)


if __name__ == "__main__":
    unittest.main()
