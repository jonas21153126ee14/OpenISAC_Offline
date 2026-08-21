from __future__ import annotations

import importlib.util
import sys
import unittest
import tempfile
from pathlib import Path


_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "preflight_recording.py"
_SPEC = importlib.util.spec_from_file_location("preflight_recording", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
preflight = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = preflight
_SPEC.loader.exec_module(preflight)


def _config(*, maximum: int = 10, channels: int = 2, bistatic: bool = True):
    return {
        "ofdm_frame": {"fft_size": 64, "cp_length": 8, "num_symbols": 10},
        "sensing": {
            "range_fft_size": 64,
            "doppler_fft_size": 10,
            "rx_channel_count": channels,
            "bi_enabled": bistatic,
        },
        "offline_recorder": {"max_frames": maximum},
    }


class RecordingPreflightTests(unittest.TestCase):
    def test_monostatic_capacity_has_no_ue_allocation(self):
        estimate = preflight.estimate_capacity(_config(maximum=2, channels=1), None)

        self.assertGreater(estimate.bs_sensing_bytes, 0)
        self.assertEqual(estimate.ue_communication_bytes, 0)
        self.assertEqual(estimate.ue_sensing_bytes, 0)

    def test_estimate_covers_all_four_reports(self):
        estimate = preflight.estimate_capacity(_config(), _config())
        self.assertGreater(estimate.bs_communication_bytes, 0)
        self.assertGreater(estimate.bs_sensing_bytes, 0)
        self.assertGreater(estimate.ue_communication_bytes, 0)
        self.assertGreater(estimate.ue_sensing_bytes, 0)
        self.assertGreater(estimate.metadata_bytes, 0)
        self.assertEqual(
            estimate.total_bytes,
            estimate.bs_communication_bytes
            + estimate.bs_sensing_bytes
            + estimate.ue_communication_bytes
            + estimate.ue_sensing_bytes
            + estimate.metadata_bytes,
        )

    def test_unbounded_recording_requires_explicit_assumption(self):
        with self.assertRaisesRegex(ValueError, "assume-max-frames"):
            preflight.estimate_capacity(_config(maximum=0), _config())
        estimate = preflight.estimate_capacity(
            _config(maximum=0), _config(), assume_max_frames=5
        )
        self.assertGreater(estimate.total_bytes, 0)

    def test_sensing_estimate_includes_pair_pre_post_mti_and_runtime_rd(self):
        estimate = preflight.estimate_capacity(
            _config(maximum=1, channels=1),
            _config(maximum=1, channels=1),
        )
        grid_re = 64 * 10
        frame_samples = (64 + 8) * 10
        batch = (2 * 10 * 64 + 10 * 64) * 8
        self.assertEqual(
            estimate.bs_sensing_bytes,
            frame_samples * 8 + grid_re * 8 + batch,
        )
        self.assertEqual(
            estimate.ue_sensing_bytes,
            grid_re * 16 + batch,
        )

    def test_mismatched_ofdm_is_rejected(self):
        ue = _config()
        ue["ofdm_frame"]["fft_size"] = 128
        with self.assertRaisesRegex(ValueError, "必須一致"):
            preflight.estimate_capacity(_config(), ue)

    def test_communication_minimal_overrides_disable_large_artifacts_and_sensing(self):
        full = preflight.estimate_capacity(_config(), _config())
        bs = _config()
        ue = _config()
        for config in (bs, ue):
            config["offline_recorder"].update(
                {
                    "profile": "communication_minimal",
                    "save_grid": False,
                    "save_channel": False,
                }
            )

        minimal = preflight.estimate_capacity(bs, ue)

        self.assertGreater(minimal.bs_communication_bytes, 0)
        self.assertGreater(minimal.ue_communication_bytes, 0)
        self.assertEqual(minimal.bs_sensing_bytes, 0)
        self.assertEqual(minimal.ue_sensing_bytes, 0)
        self.assertLess(minimal.total_bytes, full.total_bytes)

    def test_physical_usrp_pair_does_not_require_simulation_section(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = Path(temporary)
            (launch / "BS.yaml").write_text("bs", encoding="utf-8")
            (launch / "UE.yaml").write_text("ue", encoding="utf-8")
            bs = _config()
            ue = _config()
            for config, dataset_id in ((bs, "physical_bs"), (ue, "physical_ue")):
                config["radio"] = {"radio_backend": "uhd"}
                config["usrp_device"] = {
                    "device_args": "type=x300,addr=192.168.40.2",
                    "clock_source": "external",
                    "time_source": "external",
                }
                config["uplink"] = {
                    "enabled": True,
                    "duplex_mode": "tdd",
                    "symbol_start": 90,
                    "symbol_count": 10,
                    "guard_symbols": 1,
                }
                config["offline_recorder"].update(
                    {
                        "enable": True,
                        "output_dir": "data/run",
                        "dataset_id": dataset_id,
                        "queue_capacity_frames": 64,
                        "start_trigger": "first_payload",
                        "start_frame": 0,
                        "frame_stride": 1,
                        "yaml_snapshots": ["BS.yaml", "UE.yaml"],
                    }
                )

            errors, warnings = preflight._recording_pair_issues(bs, ue, launch)

            self.assertEqual(errors, [])
            self.assertTrue(warnings)

    def test_physical_pair_rejects_disabled_uplink_on_one_side(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = Path(temporary)
            (launch / "BS.yaml").write_text("bs", encoding="utf-8")
            (launch / "UE.yaml").write_text("ue", encoding="utf-8")
            bs = _config()
            ue = _config()
            for config, dataset_id in ((bs, "physical_bs"), (ue, "physical_ue")):
                config["radio"] = {"radio_backend": "uhd"}
                config["usrp_device"] = {
                    "device_args": "type=x300,addr=192.168.40.2",
                    "clock_source": "external",
                }
                config["uplink"] = {
                    "enabled": True,
                    "duplex_mode": "tdd",
                    "symbol_start": 90,
                    "symbol_count": 10,
                    "guard_symbols": 1,
                }
                config["offline_recorder"].update(
                    {
                        "enable": True,
                        "output_dir": "data/run",
                        "dataset_id": dataset_id,
                        "queue_capacity_frames": 64,
                        "start_trigger": "first_payload",
                        "start_frame": 0,
                        "frame_stride": 1,
                        "yaml_snapshots": ["BS.yaml", "UE.yaml"],
                    }
                )
            ue["uplink"]["enabled"] = False

            errors, _ = preflight._recording_pair_issues(bs, ue, launch)

            self.assertTrue(any("uplink.enabled" in item for item in errors))

    def test_n310_monostatic_profile_requires_sensing_rx_and_single_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = Path(temporary)
            (launch / "BS.yaml").write_text("bs", encoding="utf-8")
            bs = _config(channels=1)
            bs.update(
                {
                    "radio": {"radio_backend": "uhd"},
                    "rf_sampling": {"sample_rate": 30_720_000},
                    "usrp_device": {
                        "device_args": (
                            "type=n3xx,addr=192.168.20.2,"
                            "master_clock_rate=122.88e6"
                        )
                    },
                    "clock_time": {
                        "clock_source": "internal",
                        "time_source": "internal",
                    },
                    "uplink": {"enabled": False},
                }
            )
            bs["sensing"]["rx_channels"] = [
                {"usrp_channel": 0, "rx_antenna": "RX2"}
            ]
            bs["offline_recorder"].update(
                {
                    "enable": True,
                    "profile": "sensing_full",
                    "queue_capacity_frames": 64,
                    "start_trigger": "immediate",
                    "frame_stride": 1,
                    "yaml_snapshots": ["BS.yaml"],
                }
            )

            errors, warnings = preflight._recording_monostatic_issues(bs, launch)

            self.assertEqual(errors, [])
            self.assertTrue(warnings)

    def test_n310_pair_allows_internal_clocks_with_warning(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = Path(temporary)
            for name in ("BS.yaml", "UE.yaml"):
                (launch / name).write_text(name, encoding="utf-8")
            bs = _config(channels=1)
            ue = _config(channels=1)
            for config, dataset_id in ((bs, "n310_bs"), (ue, "n310_ue")):
                config.update(
                    {
                        "radio": {"radio_backend": "uhd"},
                        "rf_sampling": {"sample_rate": 30_720_000},
                        "usrp_device": {
                            "device_args": (
                                "type=n3xx,addr=192.168.20.2,"
                                "master_clock_rate=122.88e6"
                            )
                        },
                        "clock_time": {
                            "clock_source": "internal",
                            "time_source": "internal",
                        },
                        "uplink": {"enabled": False},
                        "downlink": {"tx_channel": 0, "rx_channel": 0},
                    }
                )
                config["offline_recorder"].update(
                    {
                        "enable": True,
                        "output_dir": "data/run",
                        "dataset_id": dataset_id,
                        "queue_capacity_frames": 64,
                        "start_trigger": "first_payload",
                        "start_frame": 0,
                        "frame_stride": 1,
                        "yaml_snapshots": ["BS.yaml", "UE.yaml"],
                    }
                )
            bs["sensing"]["rx_channels"] = [
                {"usrp_channel": 0, "rx_antenna": "RX2"}
            ]

            errors, warnings = preflight._recording_pair_issues(bs, ue, launch)

            self.assertEqual(errors, [])
            self.assertTrue(any("internal/internal" in item for item in warnings))


if __name__ == "__main__":
    unittest.main()
