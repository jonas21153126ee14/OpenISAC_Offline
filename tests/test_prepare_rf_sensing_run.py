"""Contract tests only; no radios, networking, or changes to existing runs."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/prepare_rf_sensing_run.py"
spec = importlib.util.spec_from_file_location("prepare_run", SCRIPT)
prep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prep)


class PrepareRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def command(self, output, group="D", extra=()):
        return [sys.executable, "-B", str(SCRIPT),
            "--bs-base", str(ROOT/"config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml"),
            "--ue-base", str(ROOT/"config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml"),
            "--output", str(output), "--run-id", output.name, "--group", group,
            "--tx-gain", "0", "--bs-rx-gain", "10", "--ue-rx-gain", "10",
            "--alignment", "85", *extra]

    def generate(self, group="D", extra=()):
        output = self.base/(group+str(len(list(self.base.iterdir()))))
        result = subprocess.run(self.command(output, group, extra), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return output, [yaml.safe_load((output/f"{role}.yaml").read_text(encoding="utf-8")) for role in ["BS", "UE"]]

    def test_both_groups_share_rate_two_preserve_hardware_and_freeze(self):
        for group in "QD":
            for rate in [2]:
                with self.subTest(group=group, rate=rate):
                    output, (bs, ue) = self.generate(group, ["--rate", str(rate)])
                    self.assertEqual(bs["power_control"]["constellations"], ue["power_control"]["constellations"])
                    self.assertEqual(bs["rf_sampling"]["sample_rate"], 61440000)
                    self.assertFalse(bs["power_control"]["dynamic_enabled"])
                    self.assertEqual(bs["power_control"]["minimum_average_rate"], 2)
                    self.assertEqual(bs["power_control"]["optimizer_minimum_average_rate"], 2)
                    self.assertEqual(bs["power_control"]["optimizer_power_policy"], "uniform" if group=="Q" else "optimized")
                    self.assertFalse(ue["uplink"]["enabled"])
                    self.assertEqual(bs["sensing"]["symbol_offset"], 3)
                    self.assertEqual(bs["clock_time"]["clock_source"], "internal")
                    self.assertEqual(float(ue["downlink"]["equalizer_mag_floor"]), 1e-6)
                    self.assertEqual(json.loads((output/"run_sheet.json").read_text())["hardware_validation"], "NOT_RUN")

    def test_q_is_uniform_qpsk_and_supports_lower_sample_rate(self):
        _, (bs, ue) = self.generate("Q", ["--sample-rate", "30720000", "--diagnostic-iq", "--cpis", "8"])
        self.assertEqual(set(bs["power_control"]["constellations"]), {"QPSK"})
        self.assertEqual(bs["power_control"]["minimum_average_rate"], 2)
        self.assertTrue(ue["offline_recorder"]["save_raw_iq"])

    def test_output_is_never_overwritten(self):
        output, _ = self.generate()
        before = (output/"BS.yaml").read_bytes()
        result = subprocess.run(self.command(output), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((output/"BS.yaml").read_bytes(), before)

    def test_wrong_pair_and_control_symbol_sampling_rejected(self):
        _, pair = self.generate()
        for change in ["frequency", "pilot", "power"]:
            bs, ue = copy.deepcopy(pair)
            if change == "frequency":
                ue["downlink"]["center_freq"] += 1e6
            elif change == "pilot":
                bs["sensing"]["symbol_offset"] = 0
            else:
                bs["power_control"]["power_linear"][0] = 5
            with self.subTest(change=change), self.assertRaises(ValueError):
                prep.check_pair(bs, ue, "D", 2)

    def test_q_is_valid_formal_baseline_and_old_groups_are_rejected(self):
        output, (bs, ue) = self.generate("Q", ["--stage", "evaluation", "--distance-m", "4.5"])
        record = json.loads((output/"run_sheet.json").read_text())
        self.assertEqual(record["minimum_rate"], 2)
        self.assertEqual(record["optimized_minimum_rate_bits"], 2)
        self.assertEqual(record["comparison_protocol"], "pure_QPSK_uniform_vs_frozen_D_rmin2")
        self.assertEqual(set(bs["power_control"]["power_linear"]), {1.0})
        for group in "ABC":
            result = subprocess.run(self.command(self.base/("reject_"+group), group), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
        bs["power_control"]["constellations"][0] = "16QAM"
        ue["power_control"]["constellations"][0] = "16QAM"
        with self.assertRaises(ValueError):
            prep.check_pair(bs, ue, "Q", 2)

    def test_old_rates_and_mismatched_constraints_are_rejected(self):
        for rate in [4, 6]:
            output = self.base/("old_rate_"+str(rate))
            result = subprocess.run(self.command(output, extra=["--rate", str(rate)]), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())
        _, pair = self.generate("D")
        for key in ["minimum_average_rate", "optimizer_minimum_average_rate"]:
            bs, ue = copy.deepcopy(pair)
            bs["power_control"][key] = ue["power_control"][key] = 6
            with self.subTest(key=key), self.assertRaises(ValueError):
                prep.check_pair(bs, ue, "D", 2)

    def test_d_loads_recomputed_plan_without_replacing_power_vector(self):
        output, (bs, ue) = self.generate("D")
        plan = json.loads((prep.BUNDLE/"D_r2.json").read_text())
        record = json.loads((output/"run_sheet.json").read_text())
        self.assertEqual(bs["power_control"]["power_linear"], plan["power"])
        self.assertEqual(ue["power_control"]["power_linear"], plan["power"])
        self.assertEqual(record["achieved_rate_bits"], plan["achieved_rate"])
        self.assertEqual(record["plan_sha256"], prep.sha(prep.BUNDLE/"D_r2.json"))

    def test_target_evaluation_requires_measured_distance(self):
        result = subprocess.run(self.command(self.base/"bad", extra=["--stage", "evaluation"]), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.base/"bad").exists())

    def test_preparation_does_not_modify_base_yamls(self):
        paths = [ROOT/f"config/{r}_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml" for r in ["BS", "UE"]]
        before = [p.read_bytes() for p in paths]
        self.generate("D")
        self.assertEqual(before, [p.read_bytes() for p in paths])


if __name__ == "__main__":
    unittest.main()
