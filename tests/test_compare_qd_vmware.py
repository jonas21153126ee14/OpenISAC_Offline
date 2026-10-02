import json
from pathlib import Path
import sys
import tempfile
import unittest
import argparse
import numpy as np

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from scripts.compare_qd_vmware import prepare, payload_power, make_plans
from unittest.mock import patch


class QDComparisonFairness(unittest.TestCase):
    def test_paired_waveforms_share_conditions_and_keep_dl_independent_of_scene(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            configs = {}
            for group, scene in (("Q", "empty"), ("D", "strong_weak")):
                directory = root/group/"seed101"
                directory.parent.mkdir()
                plan = dict(ids=[1]*1024, power=[1.]*1024, communication_noise=.03)
                prepare(directory, group, 101, -20, 100, {"tx_power": .0025, "sha256": "test"}, 15,
                        scene=scene, plan=plan)
                configs[group] = yaml.safe_load((directory/"BS.yaml").read_text())
                self.assertFalse(configs[group]["uplink"]["enabled"])
                self.assertEqual(configs[group]["radio"]["radio_backend"], "sim")
                self.assertEqual(configs[group]["offline_recorder"]["max_frames"], 100)
                self.assertEqual(configs[group]["sensing"]["symbol_offset"], 3)
                prep = json.loads((directory/"preparation.json").read_text())
                # audit_live adds this report field; preparation must not duplicate it.
                self.assertNotIn("physical_hardware_verified", prep)
            q, d = (configs[g] for g in ("Q", "D"))
            for field in ("noise_seed", "noise_power_dbfs", "comm_noise_power_dbfs",
                          "comm_multipath_taps", "bistatic_targets"):
                self.assertEqual(q["simulation"][field], d["simulation"][field])
            self.assertTrue(d["simulation"]["bistatic_targets"])
            self.assertLess(d["simulation"]["bistatic_targets"][0]["gain_db"], -200)
            self.assertFalse(d["simulation"]["snr_control_enable"])
            self.assertFalse(d["simulation"]["sensing_snr_control_enable"])
            for field in ("cpu_cores", "rf_sampling", "ofdm_frame"):
                self.assertEqual(q[field], d[field])
            for cfg in (q, d):
                pc = cfg["power_control"]
                self.assertAlmostEqual(sum(pc["power_linear"])/1024, 1, places=7)
                self.assertEqual(pc["minimum_average_rate"], 2)
                self.assertEqual(pc["experiment_tx_rms"], .05)
                self.assertFalse(pc["dynamic_enabled"])
                self.assertEqual(pc["optimizer_ber_threshold"], 1e-4)
                self.assertEqual(pc["optimizer_communication_noise"], .03)
            self.assertEqual(len(d["power_control"]["optimizer_allowed_constellations"]), 16)

    def test_legacy_d_plan_cannot_be_used(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "calibrated receiver"):
                prepare(Path(temp)/"D", "D", 1, -20, 100, {"tx_power":.0025}, 15)

    def test_actual_payload_power_uses_unitary_fft_and_native_order(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)/"roles/bs_downlink_tx/frames/0"
            directory.mkdir(parents=True)
            allocation = np.linspace(.5,1.5,1024)
            grid = np.tile(np.sqrt(.0025*allocation), (100,1))
            samples = np.fft.ifft(grid, norm="ortho")
            np.save(directory/"tx.npy", np.concatenate([samples[:,-128:],samples], axis=1).ravel())
            (directory/"metadata.json").write_text(json.dumps(dict(stream=dict(complete=True),
                artifacts=dict(tx_raw_iq=dict(path="tx.npy", digital_scale=np.sqrt(.0025/1024))))))
            result = payload_power(Path(temp), allocation)
            self.assertAlmostEqual(result["minimum"], .0025)
            self.assertAlmostEqual(result["maximum"], .0025)
            self.assertEqual(result["payload_symbols"], 5)

    def test_analysis_does_not_generate_or_launch_missing_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "existing fair plans"):
                make_plans(argparse.Namespace(output=Path(temp), command="analyze"), {})

    def test_optimizer_excludes_fixed_pilots_and_adds_their_noise_cost(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/"SensingExperimentPlan").write_bytes(b"test planner")
            pilots = list(range(0,1024,64))
            def planner(command, input, **kwargs):
                fields = input.split()
                n = int(fields[0])
                self.assertEqual(n, 1008)
                allowed = int(fields[3])
                weights = np.asarray(fields[4+allowed+n:4+allowed+2*n], dtype=float)
                return argparse.Namespace(stdout=json.dumps(dict(ids=[1]*n, power=[1.]*n,
                    ber_minimum_power=[.5]*n, predicted_weighted_objective=float(weights.sum()),
                    predicted_analytic_metric=0)))
            with patch("scripts.compare_qd_vmware.subprocess.run", side_effect=planner):
                result = make_plans(argparse.Namespace(output=root, build=root, command="scout", dl_snr=15),
                    dict(tx_power=.0025, payload_power=dict(minimum=.0025), pilot_positions=pilots, sha256="test"))
            for group in ("Q","D"):
                self.assertEqual(len(result[group]["power"]),1024)
                self.assertTrue(all(result[group]["power"][i]==1 for i in pilots))
                self.assertAlmostEqual(result[group]["predicted_weighted_objective"],
                    float(((np.hamming(1024)/np.hamming(1024).mean())**2).sum()))


if __name__ == "__main__":
    unittest.main()
