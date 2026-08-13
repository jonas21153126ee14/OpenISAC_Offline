from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline.RD import (
    RadarProcessingConfig,
    estimate_channel,
    range_doppler_from_channel,
)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: verify_sensing_rd_interop.py <fixture-executable>")
    fixture = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="openisac-rd-interop-") as temporary:
        output = Path(temporary) / "fixture"
        subprocess.run([str(fixture), str(output)], check=True)

        tx = np.load(output / "tx_symbol_grid.npy")
        rx = np.load(output / "rx_symbol_grid.npy")
        runtime_pre = np.load(output / "sensing_channel_pre_mti.npy")
        runtime_rd = np.load(output / "runtime_rd_complex.npy")

        estimated, valid = estimate_channel(rx, tx)
        if not valid.all():
            raise AssertionError("non-constant-power fixture unexpectedly produced invalid RE")
        expected_pre = np.zeros_like(runtime_pre)
        expected_pre[:, : estimated.shape[1]] = estimated
        np.testing.assert_allclose(runtime_pre, expected_pre, rtol=2e-6, atol=2e-6)

        offline = range_doppler_from_channel(
            runtime_pre,
            RadarProcessingConfig(
                sample_rate_hz=8.0e6,
                carrier_frequency_hz=2.4e9,
                fft_size=8,
                cp_length=2,
                range_fft_size=16,
                doppler_fft_size=8,
                enable_mti=False,
                doppler_fftshift=False,
                amplitude_normalization="none",
            ),
        )
        np.testing.assert_allclose(
            offline.rd_complex,
            runtime_rd,
            rtol=2e-5,
            atol=2e-5,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
