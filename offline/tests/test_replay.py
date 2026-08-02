from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from offline import (
    DatasetLoader,
    ReferenceQpskReceiverDSPAdapter,
    ReplayError,
    ReplayMode,
    ReplaySource,
    compare_iq_and_grid,
    replay_frame,
    run_replay,
    schema,
)
from offline.tests.synthetic_dataset import (
    build_synthetic_bs_dataset,
    build_synthetic_ue_dataset,
)


def _read_json(path: Path) -> dict:
    with path.open("r", encoding=schema.JSON_ENCODING) as stream:
        return json.load(stream)


def _write_json(path: Path, value: dict) -> None:
    with path.open("w", encoding=schema.JSON_ENCODING) as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")


def _write_iq(path: Path, iq: np.ndarray) -> None:
    values = np.asarray(iq, dtype=np.complex64)
    interleaved = np.empty(values.size * 2, dtype=np.dtype(schema.FLOAT32_LE))
    interleaved[0::2] = values.real
    interleaved[1::2] = values.imag
    path.write_bytes(interleaved.tobytes())


def _make_consistent_ue_dataset(root: Path) -> Path:
    dataset = build_synthetic_ue_dataset(root, include_partial=False)
    frame_dir = (
        dataset
        / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000"
    )
    metadata_path = frame_dir / "metadata.json"
    metadata = _read_json(metadata_path)
    fft_size = int(metadata["ofdm"]["fft_size"])
    cp_length = int(metadata["ofdm"]["cp_length"])
    grid = np.load(frame_dir / "rx_symbol_grid.npy")
    body = np.fft.ifft(grid, axis=0) * np.sqrt(fft_size)
    iq = np.concatenate(
        [
            np.concatenate((body[-cp_length:, symbol], body[:, symbol]))
            for symbol in range(grid.shape[1])
        ]
    ).astype(np.complex64)
    _write_iq(frame_dir / "rx_raw_iq.bin", iq)
    metadata["artifacts"]["rx_raw_iq"]["sample_count"] = int(iq.size)
    metadata["artifacts"]["rx_raw_iq"]["shape"] = [int(iq.size * 2)]
    _write_json(metadata_path, metadata)
    return dataset


class ReplayTest(unittest.TestCase):
    def _dataset(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return _make_consistent_ue_dataset(Path(tmp.name))

    def test_iq_replay_reconstructs_recorded_grid(self):
        loader = DatasetLoader(self._dataset())
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        replayed = replay_frame(frame, ReplayMode.IQ)
        recorded = frame.load_npy("rx_symbol_grid", required=True)
        self.assertEqual(replayed.mode, ReplayMode.IQ)
        self.assertEqual(replayed.grid.shape, recorded.shape)
        np.testing.assert_allclose(replayed.grid, recorded, rtol=2e-6, atol=2e-6)

    def test_grid_replay_uses_pre_equalizer_grid(self):
        loader = DatasetLoader(self._dataset())
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        replayed = replay_frame(frame, "grid")
        self.assertEqual(replayed.mode, ReplayMode.GRID)
        np.testing.assert_array_equal(
            replayed.grid,
            frame.load_npy("rx_symbol_grid", required=True),
        )

    def test_compare_iq_and_grid_reports_numerical_agreement(self):
        loader = DatasetLoader(self._dataset())
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        comparison = compare_iq_and_grid(frame)
        self.assertTrue(comparison["allclose"])
        self.assertLess(comparison["max_abs_error"], 2e-6)

    def test_replay_source_preserves_order_identity_and_selection(self):
        source = ReplaySource(
            self._dataset(),
            "ue0",
            schema.ROLE_UE_DOWNLINK_RX,
            ReplayMode.IQ,
            start=0,
            count=1,
        )
        frames = list(source)
        self.assertEqual(len(source), 1)
        self.assertEqual(frames[0].local_capture_index, 0)
        self.assertEqual(frames[0].identity["generation"], 4)

    def test_reference_adapter_is_deterministic_for_both_modes(self):
        dataset = self._dataset()
        adapter = ReferenceQpskReceiverDSPAdapter(noise_variance=0.5)
        iq_frame = next(
            iter(
                ReplaySource(
                    dataset, "ue0", schema.ROLE_UE_DOWNLINK_RX, ReplayMode.IQ
                )
            )
        )
        grid_frame = next(
            iter(
                ReplaySource(
                    dataset, "ue0", schema.ROLE_UE_DOWNLINK_RX, ReplayMode.GRID
                )
            )
        )
        iq_result = adapter.process(iq_frame)
        grid_result = adapter.process(grid_frame)
        self.assertEqual(iq_result.llr.shape, (2, *iq_frame.grid.shape))
        np.testing.assert_allclose(
            iq_result.equalized_grid,
            grid_result.equalized_grid,
            rtol=2e-6,
            atol=2e-6,
        )
        np.testing.assert_allclose(iq_result.llr, grid_result.llr, rtol=2e-6, atol=2e-6)

    def test_run_replay_returns_serializable_strict_report(self):
        source = ReplaySource(
            self._dataset(), "ue0", schema.ROLE_UE_DOWNLINK_RX, ReplayMode.IQ
        )
        report = run_replay(
            source,
            ReferenceQpskReceiverDSPAdapter(),
            compare_recorded_grid=True,
        )
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["frames"], 1)
        self.assertEqual(report["adapter"], "reference_qpsk_ls")
        self.assertTrue(report["recorded_grid_allclose"])
        self.assertGreater(report["llr_values"], 0)

    def test_tx_role_is_rejected_instead_of_guessing_receiver_semantics(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dataset = build_synthetic_bs_dataset(Path(tmp.name), include_partial=False)
        with self.assertRaisesRegex(ReplayError, "not a communication receiver role"):
            ReplaySource(
                dataset, "bs0", schema.ROLE_BS_DOWNLINK_TX, ReplayMode.IQ
            )

    def test_invalid_selection_and_mode_are_rejected(self):
        dataset = self._dataset()
        with self.assertRaisesRegex(ReplayError, "selection is empty"):
            ReplaySource(
                dataset,
                "ue0",
                schema.ROLE_UE_DOWNLINK_RX,
                ReplayMode.IQ,
                start=2,
            )
        with self.assertRaisesRegex(ValueError, "unsupported replay mode"):
            ReplaySource(
                dataset, "ue0", schema.ROLE_UE_DOWNLINK_RX, "invalid"
            )

    def test_invalid_duplex_window_is_rejected(self):
        dataset = self._dataset()
        metadata_path = (
            dataset
            / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json"
        )
        metadata = _read_json(metadata_path)
        metadata["duplex_period"] = {
            "active_window_offset_samples": 0,
            "active_window_sample_count": 1,
        }
        _write_json(metadata_path, metadata)
        loader = DatasetLoader(dataset)
        frame = loader.get_frame("ue0", schema.ROLE_UE_DOWNLINK_RX, 0)
        with self.assertRaisesRegex(ReplayError, "active window"):
            replay_frame(frame, ReplayMode.IQ)

    def test_grid_replay_preserves_duplex_window_metadata(self):
        dataset = self._dataset()
        metadata_path = (
            dataset
            / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000/metadata.json"
        )
        metadata = _read_json(metadata_path)
        metadata["duplex_period"] = {
            "active_window_offset_samples": 17,
            "active_window_sample_count": 40,
        }
        _write_json(metadata_path, metadata)
        frame = DatasetLoader(dataset).get_frame(
            "ue0", schema.ROLE_UE_DOWNLINK_RX, 0
        )
        replayed = replay_frame(frame, ReplayMode.GRID)
        self.assertEqual(replayed.active_window_offset_samples, 17)
        self.assertEqual(replayed.active_window_sample_count, 40)

    def test_non_finite_iq_is_rejected(self):
        dataset = self._dataset()
        frame_dir = (
            dataset
            / "nodes/ue0/roles/ue_downlink_rx/frames/frame000000000"
        )
        iq = np.fromfile(frame_dir / "rx_raw_iq.bin", dtype=np.complex64)
        iq[0] = np.complex64(complex(float("nan"), 0.0))
        _write_iq(frame_dir / "rx_raw_iq.bin", iq)
        frame = DatasetLoader(dataset).get_frame(
            "ue0", schema.ROLE_UE_DOWNLINK_RX, 0
        )
        with self.assertRaisesRegex(ReplayError, "non-finite"):
            replay_frame(frame, ReplayMode.IQ)

    def test_adapter_parameter_validation(self):
        with self.assertRaisesRegex(ValueError, "noise_variance"):
            ReferenceQpskReceiverDSPAdapter(noise_variance=0)
        with self.assertRaisesRegex(ValueError, "channel_epsilon"):
            ReferenceQpskReceiverDSPAdapter(channel_epsilon=float("nan"))


if __name__ == "__main__":
    unittest.main()
