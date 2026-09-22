"""Mixed control/user BER coverage and backward-compatible MTI initialization."""
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
from offline.RD import OpenISACMTIFilter, _OPENISAC_MTI_SOS
import analyze_communication_recording as communication


class Frame:
    def __init__(self, packets, bits=None, llr=None):
        self.metadata = {'tx_packets': packets}
        self.bits = bits
        self.llr = llr

    def load_bytes(self, name, required=False):
        return self.bits if name == 'tx_coded_bits' else None

    def load_npy(self, name, **kwargs):
        return self.llr if name == 'llr' else None


class AnnouncementFix(unittest.TestCase):
    def fixture(self):
        packets = []
        bits, llr, offset = [], [], 0
        for flags, count in [(8, 10080), (4, 1008), (8, 10080), (0, 1008)]:
            payload = np.arange(count, dtype=np.uint8) % 2
            packets.append(dict(flags=flags, coded_bit_offset=offset, coded_bit_count=count))
            bits.extend(payload)
            llr.extend([1.0] * communication.PACKET_CONTROL_BITS)
            llr.extend(1.0 - payload.astype(float) * 2)
            offset += count
        return Frame(packets, bytes(bits)), Frame([], llr=np.array(llr))

    def test_mixed_control_bits_do_not_reduce_user_coverage(self):
        tx, rx = self.fixture()
        reference, received = communication._coded_bits_from_llr(tx, rx)
        expected = communication._expected_user_coded_bits(tx, len(tx.bits))
        self.assertEqual(expected, 2016)
        self.assertEqual(reference.size, expected)
        np.testing.assert_array_equal(reference, received)

    def test_missing_user_llr_still_reduces_coverage(self):
        tx, rx = self.fixture()
        rx.llr = rx.llr[:-1]
        reference, _ = communication._coded_bits_from_llr(tx, rx)
        self.assertEqual(reference.size / communication._expected_user_coded_bits(tx, len(tx.bits)), .5)

    def test_invalid_map_does_not_shrink_denominator(self):
        tx, _ = self.fixture()
        tx.metadata['tx_packets'][1]['coded_bit_count'] = len(tx.bits) * 2
        self.assertEqual(communication._expected_user_coded_bits(tx, len(tx.bits)), len(tx.bits))

    def test_static_initialization_and_legacy_transient(self):
        channel = np.full((300, 8), 7 - 3j, dtype=np.complex64)
        self.assertEqual(float(np.max(np.abs(OpenISACMTIFilter(steady_state=True).apply(channel)))), 0)
        self.assertGreater(float(np.max(np.abs(OpenISACMTIFilter().apply(channel)))), 1)

    def test_motion_and_state_across_batches(self):
        times = np.arange(4096)
        channel = (7 - 3j + .25 * np.exp(.2j * times))[:, None].astype(np.complex64)
        whole = OpenISACMTIFilter(steady_state=True).apply(channel)
        stateful = OpenISACMTIFilter(steady_state=True)
        parts = np.concatenate([stateful.apply(x) for x in np.array_split(channel, 32)])
        np.testing.assert_allclose(parts, whole, rtol=0, atol=1e-6)
        z = np.exp(-.2j)
        transfer = np.prod([(b0 + b1*z + b2*z*z) / (1 + a1*z + a2*z*z)
                            for b0, b1, b2, a1, a2 in _OPENISAC_MTI_SOS])
        self.assertAlmostEqual(float(np.sqrt(np.mean(np.abs(whole[2048:]) ** 2))),
                               .25 * abs(transfer), delta=.0005)
        stateful.reset()
        np.testing.assert_array_equal(stateful.apply(np.full((128, 1), 2 + 5j)), 0)


if __name__ == '__main__':
    unittest.main()
