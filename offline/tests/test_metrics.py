from __future__ import annotations

import math
import unittest

import numpy as np

from offline.BER import (
    MetricResult,
    bit_error_rate,
    block_error_rate,
    coded_ber,
    information_ber,
    packet_error_rate,
)
from offline.SER import error_vector_magnitude, symbol_error_rate


class CommunicationMetricsTest(unittest.TestCase):
    def test_information_and_coded_ber_known_errors(self) -> None:
        reference = np.array([0, 1, 1, 0, 1, 0, 0, 1], dtype=np.uint8)
        received = np.array([0, 0, 1, 0, 1, 1, 0, 1], dtype=np.uint8)
        expected = MetricResult(numerator=2, denominator=8, rate=0.25)
        self.assertEqual(information_ber(reference, received), expected)
        self.assertEqual(coded_ber(reference, received), expected)

    def test_ber_validates_bits(self) -> None:
        with self.assertRaisesRegex(ValueError, "other than 0 or 1"):
            bit_error_rate([0, 2], [0, 1])

    def test_length_policy_is_strict_by_default(self) -> None:
        with self.assertRaisesRegex(ValueError, "lengths differ"):
            bit_error_rate([0, 1, 0], [0, 1])
        result = bit_error_rate([0, 1, 0], [1, 1], length_policy="truncate")
        self.assertEqual(result, MetricResult(1, 2, 0.5))

    def test_empty_metric_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "at least one"):
            bit_error_rate([], [])

    def test_reference_provenance_guard(self) -> None:
        with self.assertRaisesRegex(ValueError, "transmitter_ground_truth"):
            bit_error_rate(
                [0, 1],
                [0, 1],
                provenance="receiver_hard_decision",
            )
        result = bit_error_rate(
            [0, 1],
            [0, 1],
            provenance="receiver_hard_decision",
            allow_non_ground_truth=True,
        )
        self.assertEqual(result.rate, 0.0)

    def test_bler_counts_partial_final_block(self) -> None:
        result = block_error_rate(
            [0, 0, 1, 1, 0],
            [0, 1, 1, 1, 1],
            block_size=2,
        )
        self.assertEqual(result, MetricResult(2, 3, 2 / 3))

    def test_packet_error_rate(self) -> None:
        result = packet_error_rate(
            [b"abc", b"def", b"ghi"],
            [b"abc", b"dEf", b"ghi"],
        )
        self.assertEqual(result, MetricResult(1, 3, 1 / 3))

    def test_packet_length_policy(self) -> None:
        with self.assertRaisesRegex(ValueError, "packet 0 lengths differ"):
            packet_error_rate([b"abc"], [b"ab"])
        result = packet_error_rate([b"abc"], [b"ab"], length_policy="truncate")
        self.assertEqual(result.rate, 0.0)

    def test_ser_known_errors(self) -> None:
        result = symbol_error_rate([0, 1, 2, 3], [0, 3, 2, 0])
        self.assertEqual(result, MetricResult(2, 4, 0.5))

    def test_evm_known_value_and_db(self) -> None:
        reference = np.array([1 + 0j, 0 + 1j], dtype=np.complex64)
        received = np.array([1.1 + 0j, 0 + 0.9j], dtype=np.complex64)
        result = error_vector_magnitude(reference, received)
        self.assertAlmostEqual(result.numerator, 0.02, places=6)
        self.assertAlmostEqual(result.denominator, 2.0, places=6)
        self.assertAlmostEqual(result.rate, 0.1, places=6)
        self.assertAlmostEqual(result.evm_db, -20.0, places=5)

    def test_zero_reference_energy_and_non_finite_evm_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "energy"):
            error_vector_magnitude([0j], [1j])
        with self.assertRaisesRegex(ValueError, "finite"):
            error_vector_magnitude([1 + 0j], [complex(math.nan, 0)])


if __name__ == "__main__":
    unittest.main()
