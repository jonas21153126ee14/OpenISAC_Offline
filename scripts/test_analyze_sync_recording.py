#!/usr/bin/env python3

from __future__ import annotations

import unittest
import sys
from pathlib import Path

import numpy as np

_SCRIPTS_DIR = Path(__file__).resolve().parent
_REPOSITORY_ROOT = _SCRIPTS_DIR.parent
for candidate in (_REPOSITORY_ROOT, _SCRIPTS_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from offline import DatasetFormatError, DatasetLoader, schema

from analyze_sync_recording import (
    analyze_bs_tx_frame,
    generate_zc_symbol,
    replay_cfo_training,
    replay_secondary_sync,
    replay_zc,
    signal_metrics,
)


class _FakeFrame:
    def __init__(self, iq: np.ndarray):
        self.path = Path("synthetic_bs_frame")
        self.metadata = {"tx_send_complete": True, "local_capture_index": 0}
        self._iq = iq

    def has_artifact(self, name: str) -> bool:
        return name == "tx_raw_iq"

    def load_iq(self, name: str, **_: object) -> np.ndarray:
        if name != "tx_raw_iq":
            raise KeyError(name)
        return self._iq


class AnalyzeSyncRecordingTest(unittest.TestCase):
    @staticmethod
    def _pre_sync_metadata() -> dict[str, object]:
        return {
            "schema": schema.FRAME_SCHEMA,
            "version": schema.FRAME_VERSION,
            "status": schema.FRAME_STATUS_COMPLETE,
            "dataset_id": "test",
            "node_id": "ue0",
            "role": schema.ROLE_UE_SYNC_SEARCH_RX,
            "link_direction": schema.LINK_DIRECTION_DOWNLINK,
            "record_kind": schema.RECORD_KIND_SYNC_SEARCH_BATCH,
            "local_capture_index": 0,
            "identity": {
                "air_frame_seq": None,
                "frame_start_symbol_index": None,
                "radio_time_ns": None,
                "first_sample_index": None,
                "generation": 0,
                "host_time_ns": 1,
            },
            "stream": {
                "source_stream_index": 0,
                "state": "SYNC_SEARCH",
                "requested_sample_count": 10,
                "transferred_sample_count": 0,
                "call_count": 1,
                "metadata_entries_dropped": 0,
                "complete": False,
                "stale_generation": False,
                "chunks": [{
                    "destination_sample_offset": 0,
                    "requested_sample_count": 10,
                    "transferred_sample_count": 0,
                    "radio_time_ns": -1,
                    "host_time_ns": 1,
                    "error_code": "TIMEOUT",
                    "has_time_spec": False,
                    "start_of_burst": False,
                    "end_of_burst": False,
                    "more_fragments": False,
                    "fragment_offset": 0,
                    "out_of_sequence": False,
                }],
            },
            "sync_search": {
                "evaluated": False,
                "sync_found": False,
                "secondary_sync_enabled": True,
                "secondary_sync_used": False,
                "cfo_training_enabled": True,
                "cfo_valid": False,
                "alignment_scheduled": False,
                "zc_root": 29,
                "cfo_training_period_samples": 16,
                "zc_position_samples": -1,
                "zc_peak_power": 0.0,
                "zc_average_power": 0.0,
                "zc_peak_to_average": 0.0,
                "zc_peak_to_average_db": -300.0,
                "zc_threshold_ratio": 100.0,
                "secondary_sync_metric": 0.0,
                "cfo_training_metric": 0.0,
                "cfo_hz": 0.0,
                "available_symbols": 0,
                "alignment_samples": 0,
            },
            "artifacts": {},
        }

    def test_replay_finds_inserted_zc(self) -> None:
        rng = np.random.default_rng(1234)
        fft_size = 256
        cp_length = 32
        position = 173
        samples = (
            rng.normal(size=1200) + 1j * rng.normal(size=1200)
        ).astype(np.complex64) * 0.01
        samples[position : position + fft_size + cp_length] += (
            generate_zc_symbol(fft_size, cp_length, 29) * 0.1
        )

        result = replay_zc(samples, fft_size, cp_length, 29)

        self.assertTrue(result["evaluated"])
        self.assertEqual(result["position_samples"], position)
        self.assertGreater(result["peak_to_average"], 100.0)

    def test_short_capture_is_not_evaluated(self) -> None:
        result = replay_zc(np.zeros(10, dtype=np.complex64), 256, 32, 29)
        self.assertFalse(result["evaluated"])
        self.assertEqual(result["reason"], "insufficient_samples")

    def test_signal_metrics_flags_nonfinite(self) -> None:
        samples = np.asarray([0.0 + 0.0j, np.nan + 0.0j, 1.0 + 0.0j], dtype=np.complex64)
        result = signal_metrics(samples)
        self.assertEqual(result["sample_count"], 3)
        self.assertEqual(result["nonfinite_samples"], 1)

    def test_bs_baseband_reference_classification(self) -> None:
        fft_size = 256
        cp_length = 32
        samples = np.zeros(900, dtype=np.complex64)
        samples[100 : 100 + fft_size + cp_length] = generate_zc_symbol(
            fft_size, cp_length, 29
        )

        result = analyze_bs_tx_frame(
            _FakeFrame(samples),
            fft_size=fft_size,
            cp_length=cp_length,
            zc_root=29,
            threshold=100.0,
        )

        self.assertEqual(result["classification"], "bs_baseband_zc_present")

    def test_secondary_sync_replay_finds_repeated_symbols(self) -> None:
        fft_size = 64
        cp_length = 8
        symbol_length = fft_size + cp_length
        position = 31
        rng = np.random.default_rng(9)
        useful = (
            rng.normal(size=fft_size) + 1j * rng.normal(size=fft_size)
        ).astype(np.complex64)
        samples = np.zeros(400, dtype=np.complex64)
        samples[position + cp_length : position + cp_length + fft_size] = useful
        samples[
            position + symbol_length + cp_length :
            position + symbol_length + cp_length + fft_size
        ] = useful

        result = replay_secondary_sync(samples, fft_size, cp_length, 1_000_000.0)

        brute_metrics = []
        for start in range(samples.size - 2 * symbol_length + 1):
            first = samples[start + cp_length : start + cp_length + fft_size]
            second = samples[
                start + symbol_length + cp_length :
                start + symbol_length + cp_length + fft_size
            ]
            correlation = np.vdot(first, second)
            energy = float(np.vdot(second, second).real)
            brute_metrics.append(float(abs(correlation) ** 2 / max(energy * energy, 1.0e-12)))
        self.assertTrue(result["evaluated"])
        reported_position = result["coarse_symbol_start"]
        self.assertAlmostEqual(brute_metrics[reported_position], max(brute_metrics), places=5)
        self.assertAlmostEqual(result["metric"], max(brute_metrics), places=5)

    def test_cfo_training_replay(self) -> None:
        fft_size = 64
        cp_length = 8
        period = 8
        sample_rate = 1_000_000.0
        expected_cfo = 12_500.0
        base = np.tile(
            np.exp(1j * 2.0 * np.pi * np.arange(period) / period),
            fft_size // period,
        )
        indices = np.arange(fft_size)
        useful = base * np.exp(1j * 2.0 * np.pi * expected_cfo * indices / sample_rate)
        samples = np.zeros(200, dtype=np.complex64)
        symbol_start = 20
        samples[
            symbol_start + cp_length : symbol_start + cp_length + fft_size
        ] = useful.astype(np.complex64)

        result = replay_cfo_training(
            samples,
            symbol_start,
            fft_size,
            cp_length,
            period,
            sample_rate,
        )

        self.assertTrue(result["evaluated"])
        self.assertAlmostEqual(result["metric"], 1.0, places=5)
        self.assertAlmostEqual(result["cfo_hz"], expected_cfo, places=2)

    def test_pre_sync_metadata_contract(self) -> None:
        loader = object.__new__(DatasetLoader)
        loader._manifest = {"dataset_id": "test"}
        metadata = self._pre_sync_metadata()
        entry = {
            "node_id": "ue0",
            "role": schema.ROLE_UE_SYNC_SEARCH_RX,
            "local_capture_index": 0,
        }

        loader._validate_frame_metadata(metadata, Path("metadata.json"), entry)
        metadata["stream"]["call_count"] = 2
        with self.assertRaises(DatasetFormatError):
            loader._validate_frame_metadata(metadata, Path("metadata.json"), entry)


if __name__ == "__main__":
    unittest.main()
