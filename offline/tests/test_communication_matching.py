from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_SPEC = importlib.util.spec_from_file_location(
    "analyze_communication_recording", _SCRIPTS / "analyze_communication_recording.py"
)
assert _SPEC is not None and _SPEC.loader is not None
analysis = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = analysis
_SPEC.loader.exec_module(analysis)


class _Frame:
    def __init__(
        self,
        name: str,
        *,
        time_ns: int,
        air_seq: int,
        tx=None,
        rx=None,
        flags: int = 0x00,
    ):
        self.path = Path(name)
        self.identity = {"radio_time_ns": time_ns, "air_frame_seq": air_seq}
        self.metadata = {
            "tx_packets": (
                [] if tx is None else [{"packet_sequence": tx, "flags": flags}]
            ),
            "rx_packets": (
                [] if rx is None else [{"packet_sequence": rx, "flags": flags}]
            ),
            "ofdm": {
                "fft_size": 1024,
                "cp_length": 128,
                "num_symbols": 100,
                "sample_rate_hz": 50_000_000,
            },
            "rf": {"time_source": "internal"},
        }

    def load_npy(self, name, mmap_mode=None, required=False):
        del name, mmap_mode, required
        return None

    def load_bytes(self, name, required=False):
        del name, required
        return None


class _GridFrame:
    def __init__(self, arrays, metadata):
        self._arrays = arrays
        self.metadata = metadata

    def load_npy(self, name, mmap_mode=None, required=False):
        del mmap_mode, required
        return self._arrays.get(name)


class _BitFrame:
    def __init__(self, *, metadata, coded_bits=None, llr=None):
        self.metadata = metadata
        self._coded_bits = coded_bits
        self._llr = llr

    def load_npy(self, name, mmap_mode=None, required=False):
        del mmap_mode, required
        return self._llr if name == "llr" else None

    def load_bytes(self, name, required=False):
        del required
        return self._coded_bits if name == "tx_coded_bits" else None


class _AdaptiveLinkFrame:
    def __init__(self, name: str, *, transmitter: bool, coded=None, llr=None):
        self.path = Path(name)
        self.identity = {"radio_time_ns": 1_000_000, "air_frame_seq": 3}
        packet = {
            "packet_sequence": 19,
            "flags": 0x04,
            "payload_offset": 0,
            "payload_size": 1,
        }
        if transmitter:
            packet.update(
                {
                    "coded_bit_offset": 0,
                    "coded_bit_count": int(coded.size),
                    "qpsk_offset": 0,
                    "qpsk_count": 0,
                }
            )
        self.metadata = {
            "tx_packets": [packet] if transmitter else [],
            "rx_packets": [] if transmitter else [packet],
            "waveform": {"modulation": "per_subcarrier", "ldpc_n": 1008},
            "power_control": {"constellation_names": ["16QAM"]},
        }
        self._transmitter = transmitter
        self._coded = coded
        self._llr = llr

    def load_npy(self, name, mmap_mode=None, required=False):
        del mmap_mode, required
        return self._llr if name == "llr" else None

    def load_bytes(self, name, required=False):
        del required
        if self._transmitter and name == "tx_coded_bits":
            return self._coded
        if self._transmitter and name == "tx_payload":
            return b"\x5a"
        if not self._transmitter and name == "decoded_payload":
            return b"\x5a"
        return None


class _PlotFrame:
    def __init__(self, grid, resource_map, constellations=None):
        self._arrays = {
            "tx_symbol_grid": grid,
            "tx_resource_type": resource_map,
            "rx_equalized_grid": grid,
        }
        self.metadata = {
            "ofdm": {"fft_size": int(grid.shape[0])},
            "waveform": {
                "modulation": "per_subcarrier" if constellations else "QPSK"
            },
        }
        if constellations:
            self.metadata["power_control"] = {
                "constellation_names": list(constellations)
            }

    def load_npy(self, name, mmap_mode=None, required=False):
        del mmap_mode, required
        return self._arrays.get(name)


class CommunicationMatchingTests(unittest.TestCase):
    def test_packet_sequence_wins_over_misleading_local_air_sequence(self):
        tx0 = _Frame("tx0", time_ns=0, air_seq=100, tx=7)
        tx1 = _Frame("tx1", time_ns=1, air_seq=101, tx=8)
        rx0 = _Frame("rx0", time_ns=2, air_seq=100, rx=8)
        rx1 = _Frame("rx1", time_ns=3, air_seq=101, rx=7)
        matches = analysis._match_by_packet_sequence([tx0, tx1], [rx0, rx1])
        self.assertEqual(
            {(tx.path.name, rx.path.name) for tx, rx in matches},
            {("tx0", "rx1"), ("tx1", "rx0")},
        )

    def test_sim_radio_time_accepts_constant_process_start_offset(self):
        tx = [_Frame(f"tx{i}", time_ns=i * 10_000_000, air_seq=i) for i in range(4)]
        rx = [
            _Frame(f"rx{i}", time_ns=5_000_000 + i * 10_000_000, air_seq=900 + i)
            for i in range(4)
        ]
        backends = {frame.path: "sim" for frame in tx + rx}
        matches, detail = analysis._match_by_radio_time(tx, rx, backends)
        self.assertEqual(len(matches), 4)
        self.assertTrue(detail["accepted"])
        self.assertEqual(detail["median_offset_ns"], 5_000_000.0)

    def test_packet_anchor_extends_only_the_same_physical_time_offset(self):
        anchor_tx = _Frame("anchor_tx", time_ns=10_000_000, air_seq=1, tx=77)
        anchor_rx = _Frame("anchor_rx", time_ns=13_000_000, air_seq=900, rx=77)
        tx = [_Frame(f"tx{i}", time_ns=20_000_000 + i * 10_000_000, air_seq=i) for i in range(2)]
        rx = [
            _Frame("unrelated", time_ns=21_000_000, air_seq=1000),
            _Frame("rx0", time_ns=23_000_000, air_seq=1001),
            _Frame("rx1", time_ns=33_000_000, air_seq=1002),
        ]
        matches, detail = analysis._match_by_anchored_radio_time(
            tx, rx, [(anchor_tx, anchor_rx)]
        )
        self.assertEqual(
            [(left.path.name, right.path.name) for left, right in matches],
            [("tx0", "rx0"), ("tx1", "rx1")],
        )
        self.assertTrue(detail["accepted"])

    def test_unanchored_time_alignment_is_not_a_ground_truth_match(self):
        tx = [
            _Frame(
                f"tx{i}",
                time_ns=i * 10_000_000,
                air_seq=i,
                tx=10 + i * 10,
            )
            for i in range(4)
        ]
        rx = [
            _Frame(
                f"rx{i}",
                time_ns=5_000_000 + i * 10_000_000,
                air_seq=900 + i,
                rx=15 + i * 10,
            )
            for i in range(4)
        ]
        backends = {frame.path: "sim" for frame in tx + rx}

        metrics, rows = analysis._aggregate_link_metrics(
            "downlink", tx, rx, backends
        )

        self.assertEqual(metrics["matched_frames"], 0)
        self.assertEqual(metrics["diagnostic_time_aligned_frames"], 4)
        self.assertIsNone(metrics["matching_key"])
        self.assertFalse(metrics["ground_truth_valid"])
        self.assertIsNone(metrics["coded_ber"])
        self.assertIsNone(metrics["information_ber"])
        self.assertIsNone(metrics["ser"])
        self.assertEqual(rows, [])

    def test_qpsk_ser_can_be_derived_from_coded_bit_pairs(self):
        reference = analysis.np.asarray([0, 0, 0, 1, 1, 0, 1, 1], dtype=analysis.np.uint8)
        received = analysis.np.asarray([0, 0, 1, 1, 1, 0, 0, 1], dtype=analysis.np.uint8)

        errors, symbols = analysis._qpsk_ser_from_coded_bits(reference, received)

        self.assertEqual(symbols, 4)
        self.assertEqual(errors, 2)

    def test_power_control_coded_bits_align_without_legacy_qpsk_counts(self):
        coded = analysis.np.asarray([0, 1, 1, 0, 1, 0], dtype=analysis.np.uint8)
        hard = analysis.np.asarray([0, 0, 1, 0, 1, 1], dtype=analysis.np.uint8)
        control = analysis.np.ones(analysis.PACKET_CONTROL_BITS, dtype=analysis.np.float32)
        llr = analysis.np.concatenate(
            (
                control,
                analysis.np.where(hard[:4] == 0, 1.0, -1.0),
                control,
                analysis.np.where(hard[4:] == 0, 1.0, -1.0),
            )
        )
        packets = [
            {
                "flags": 0x00,
                "coded_bit_offset": 0,
                "coded_bit_count": 4,
                "qpsk_offset": 0,
                "qpsk_count": 0,
            },
            {
                "flags": 0x04,
                "coded_bit_offset": 4,
                "coded_bit_count": 2,
                "qpsk_offset": 0,
                "qpsk_count": 0,
            },
        ]
        tx = _BitFrame(metadata={"tx_packets": packets}, coded_bits=coded)
        rx = _BitFrame(metadata={}, llr=llr)

        aligned = analysis._coded_bits_from_llr(tx, rx)

        self.assertIsNotNone(aligned)
        reference, received = aligned
        analysis.np.testing.assert_array_equal(reference, coded)
        analysis.np.testing.assert_array_equal(received, hard)

    def test_downlink_aggregate_reports_power_control_coded_ber(self):
        coded = analysis.np.asarray([0, 1, 1, 0], dtype=analysis.np.uint8)
        hard = analysis.np.asarray([0, 0, 1, 0], dtype=analysis.np.uint8)
        llr = analysis.np.concatenate(
            (
                analysis.np.ones(
                    analysis.PACKET_CONTROL_BITS, dtype=analysis.np.float32
                ),
                analysis.np.where(hard == 0, 1.0, -1.0),
            )
        )
        tx = _AdaptiveLinkFrame("tx", transmitter=True, coded=coded)
        rx = _AdaptiveLinkFrame("rx", transmitter=False, llr=llr)

        metrics, rows = analysis._aggregate_link_metrics(
            "downlink", [tx], [rx], {}
        )

        self.assertEqual(metrics["coded_ber"], 0.25)
        self.assertEqual(metrics["coded_bits"], 4)
        self.assertEqual(metrics["coded_ber_coverage"], 1.0)
        self.assertEqual(rows[0]["coded_bit_source"], "hard decisions derived from payload-resource LLR")

    def test_matched_frame_coverage_is_relative_to_transmitted_frames(self):
        tx0 = _Frame("tx0", time_ns=0, air_seq=1, tx=7)
        tx1 = _Frame("tx1", time_ns=10_000_000, air_seq=2, tx=8)
        rx0 = _Frame("rx0", time_ns=1_000_000, air_seq=101, rx=7)

        metrics, _ = analysis._aggregate_link_metrics(
            "downlink", [tx0, tx1], [rx0], {}
        )

        self.assertEqual(metrics["matched_frames"], 1)
        self.assertEqual(metrics["matched_frame_coverage"], 0.5)

    def test_matched_frame_coverage_uses_only_effective_payload_flags(self):
        payload_tx = _Frame("payload_tx", time_ns=0, air_seq=1, tx=7, flags=0x04)
        control_tx = _Frame("control_tx", time_ns=10_000_000, air_seq=2, tx=8, flags=0x01)
        payload_rx = _Frame("payload_rx", time_ns=1_000_000, air_seq=101, rx=7, flags=0x04)

        metrics, _ = analysis._aggregate_link_metrics(
            "downlink", [payload_tx, control_tx], [payload_rx], {}
        )

        self.assertEqual(metrics["effective_payload_tx_frames"], 1)
        self.assertEqual(metrics["matched_frames"], 1)
        self.assertEqual(metrics["matched_frame_coverage"], 1.0)

    def test_wire_protocol_has_exactly_two_effective_payload_flags(self):
        accepted = {
            value
            for value in range(0x100)
            if analysis.schema.is_user_payload_packet_flags(value)
        }
        self.assertEqual(accepted, {0x00, 0x04})

    def test_ser_uses_recorded_16qam_constellation_not_qpsk_quadrants(self):
        alphabet = analysis.CONSTELLATION_POINTS["16QAM"]
        tx_grid = analysis.np.asarray([[alphabet[0]]], dtype=analysis.np.complex64)
        rx_grid = analysis.np.asarray([[alphabet[1]]], dtype=analysis.np.complex64)
        resource = analysis.np.ones((1, 1), dtype=analysis.np.uint8)
        metadata = {
            "waveform": {"modulation": "per_subcarrier"},
            "power_control": {
                "constellation_names": ["16QAM"],
                "power_linear": [1.0],
            },
        }
        tx = _GridFrame(
            {"tx_symbol_grid": tx_grid, "tx_resource_type": resource}, metadata
        )
        rx = _GridFrame({"rx_equalized_grid": rx_grid}, metadata)

        metrics = analysis._payload_grid_metrics(tx, rx)

        self.assertEqual(metrics["symbols"], 1)
        self.assertEqual(metrics["symbol_errors"], 1)
        self.assertEqual(metrics["ser"], 1.0)

    def test_packet_sequence_anchor_counts_undecoded_packet_as_loss(self):
        anchor_tx = _Frame("anchor_tx", time_ns=0, air_seq=1, tx=70)
        anchor_rx = _Frame("anchor_rx", time_ns=1_000_000, air_seq=101, rx=70)
        lost_tx = _Frame("lost_tx", time_ns=10_000_000, air_seq=2, tx=71)
        lost_rx = _Frame("lost_rx", time_ns=11_000_000, air_seq=102)

        metrics, rows = analysis._aggregate_link_metrics(
            "downlink", [anchor_tx, lost_tx], [anchor_rx, lost_rx], {}
        )

        self.assertEqual(metrics["matching_key"], "packet_sequence+anchored_radio_time")
        self.assertEqual(metrics["packets"], 2)
        self.assertEqual(metrics["delivered_packets"], 1)
        self.assertEqual(metrics["lost_packets"], 1)
        self.assertEqual(metrics["per"], 0.5)
        self.assertEqual(len(rows), 2)

    def test_long_radio_time_diagnostic_does_not_materialize_quadratic_pairs(self):
        frame_count = 10_000
        tx = [
            _Frame(f"tx{i}", time_ns=i * 2_304_000, air_seq=i)
            for i in range(frame_count)
        ]
        rx = [
            _Frame(f"rx{i}", time_ns=9_216_000 + i * 2_304_000, air_seq=900 + i)
            for i in range(frame_count)
        ]
        backends = {frame.path: "sim" for frame in tx + rx}

        matches, detail = analysis._match_by_radio_time(tx, rx, backends)

        self.assertEqual(len(matches), frame_count)
        self.assertTrue(detail["accepted"])
        self.assertEqual(detail["median_offset_ns"], 9_216_000.0)

    def test_constellation_metric_text_includes_ground_truth_rates_and_evm(self):
        text = analysis._constellation_metric_text(
            {
                "coded_ber": 0.0125,
                "information_ber": 0.00625,
                "ser": 0.025,
                "per": 0.05,
                "information_ber_coverage": 0.8,
                "evm_db": -21.25,
                "matched_frames": 321,
            }
        )

        self.assertIn("Coded BER: 0.012500 (1.25%)", text)
        self.assertIn("Payload BER: 0.006250 (0.62%)", text)
        self.assertIn("SER: 0.025000 (2.50%)", text)
        self.assertIn("PER: 0.050000 (5.00%)", text)
        self.assertIn("Payload BER coverage: 80.00%", text)
        self.assertIn("EVM: -21.250 dB", text)
        self.assertIn("Matched frames: 321", text)

    def test_constellation_plot_data_uses_plan_names_and_non_payload_label(self):
        grid = analysis.np.asarray(
            [
                [1 + 1j, 1 - 1j, -1 + 1j],
                [2 + 2j, 2 - 2j, -2 + 2j],
                [3 + 3j, 3 - 3j, -3 + 3j],
                [4 + 4j, 4 - 4j, -4 + 4j],
            ],
            dtype=analysis.np.complex64,
        )
        resource = analysis.np.asarray(
            [[2, 1, 2], [2, 1, 2], [2, 1, 2], [2, 1, 2]],
            dtype=analysis.np.uint8,
        )
        frame = _PlotFrame(
            grid,
            resource,
            ("QPSK", "16QAM", "64QAM", "256QAM"),
        )
        context = analysis._tx_plot_context([frame])

        _, payload_labels = analysis._collect_constellation_plot_data(
            [frame],
            "tx_symbol_grid",
            context,
            100,
            payload_only=True,
            transmitter_role=True,
        )
        _, all_labels = analysis._collect_constellation_plot_data(
            [frame],
            "tx_symbol_grid",
            context,
            100,
            payload_only=False,
            transmitter_role=True,
        )

        self.assertEqual(
            set(payload_labels), {"QPSK", "16QAM", "64QAM", "256QAM"}
        )
        self.assertIn(analysis.NON_PAYLOAD_LABEL, set(all_labels))

    def test_constellation_plots_cover_all_four_communication_roles(self):
        grid = analysis.np.asarray(
            [[1 + 1j, 1 - 1j], [-1 + 1j, -1 - 1j]],
            dtype=analysis.np.complex64,
        )
        resource = analysis.np.full(grid.shape, 2, dtype=analysis.np.uint8)
        mixed = _PlotFrame(grid, resource, ("QPSK", "16QAM"))
        qpsk = _PlotFrame(grid, resource)
        frames = {
            analysis.schema.ROLE_BS_DOWNLINK_TX: [mixed],
            analysis.schema.ROLE_UE_DOWNLINK_RX: [mixed],
            analysis.schema.ROLE_UE_UPLINK_TX: [qpsk],
            analysis.schema.ROLE_BS_UPLINK_RX: [qpsk],
        }
        plotted_roles = [item[0] for item in analysis.COMMUNICATION_PLOT_ROLES]
        self.assertEqual(plotted_roles, list(frames))

        paths = [
            f"constellation_{role}_{suffix}.png"
            for role in plotted_roles
            for suffix in ("all_re", "payload_only")
        ]
        reports = analysis._node_communication_reports(
            frames,
            {"downlink": {}, "uplink": {}},
            {},
            paths,
        )
        self.assertEqual(len(reports["bs"]["plots"]), 4)
        self.assertEqual(len(reports["ue"]["plots"]), 4)


if __name__ == "__main__":
    unittest.main()
