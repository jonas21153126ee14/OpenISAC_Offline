"""Cross-language checks for the dependency-free C++ Offline Dataset writers."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

# When CTest invokes this file by absolute path, Python puts offline/tests
# rather than the repository root on sys.path.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader, schema
from offline.tests.synthetic_dataset import (
    M_SYMBOLS,
    N_SUBCARRIERS,
    SAMPLE_COUNT,
    SEED,
    build_synthetic_bs_dataset,
)


def _assert_array(path: Path, dtype: str, shape: tuple[int, ...], expected: np.ndarray) -> None:
    actual = np.load(path, mmap_mode="r")
    assert isinstance(actual, np.memmap), path
    assert actual.dtype.str == dtype, (path, actual.dtype.str, dtype)
    assert actual.shape == shape, (path, actual.shape, shape)
    assert actual.flags.c_contiguous, path
    np.testing.assert_array_equal(actual, expected)


def verify(fixture_executable: Path) -> None:
    if not fixture_executable.is_file():
        raise FileNotFoundError(f"C++ fixture executable not found: {fixture_executable}")

    with tempfile.TemporaryDirectory(prefix="openisac-cpp-interop-") as temp_name:
        temp_root = Path(temp_name)
        emitted = temp_root / "cpp"
        emitted.mkdir()
        subprocess.run([str(fixture_executable), str(emitted)], check=True)

        bits = np.array([1, 0, 1, 0, 1, 1, 0, 0], dtype=np.uint8)
        _assert_array(emitted / "u1.npy", "|u1", (8,), bits)
        _assert_array(
            emitted / "i2.npy",
            "<i2",
            (5,),
            np.array([-32768, -2, 0, 7, 32767], dtype="<i2"),
        )
        _assert_array(
            emitted / "i4.npy",
            "<i4",
            (5,),
            np.array([-2147483648, -3, 0, 9, 2147483647], dtype="<i4"),
        )
        _assert_array(
            emitted / "f4.npy",
            "<f4",
            (2, 2),
            np.array([[-2.5, 0.0], [1.0, 3.25]], dtype="<f4"),
        )
        _assert_array(
            emitted / "f8.npy",
            "<f8",
            (4,),
            np.array([-7.5, 0.0, 1.0, 9.125], dtype="<f8"),
        )
        _assert_array(
            emitted / "c8.npy",
            "<c8",
            (3,),
            np.array([1.0 - 1.0j, -2.5 + 3.25j, 0.0 + 0.5j], dtype="<c8"),
        )

        expected_grid = (
            np.arange(N_SUBCARRIERS, dtype=np.float32).reshape(N_SUBCARRIERS, 1)
            + 1j * np.arange(M_SYMBOLS, dtype=np.float32).reshape(1, M_SYMBOLS)
        ).astype("<c8")
        _assert_array(
            emitted / "tx_symbol_grid.npy",
            "<c8",
            (N_SUBCARRIERS, M_SYMBOLS),
            expected_grid,
        )

        expected_iq = (
            np.arange(SAMPLE_COUNT, dtype=np.float32)
            + 1j * np.arange(SAMPLE_COUNT, dtype=np.float32)[::-1]
        ).astype("<c8")
        raw_iq = np.fromfile(emitted / "iq.bin", dtype="<c8")
        np.testing.assert_array_equal(raw_iq, expected_iq)
        assert (emitted / "payload.bin").read_bytes() == bytes([0xAA, 0x55, 0x10, 0xEF])
        np.testing.assert_array_equal(
            np.fromfile(emitted / "bits.bin", dtype=np.uint8),
            bits,
        )

        dataset_root = build_synthetic_bs_dataset(temp_root, seed=SEED)
        frame_dir = (
            dataset_root
            / "nodes"
            / "bs0"
            / "roles"
            / schema.ROLE_BS_DOWNLINK_TX
            / "frames"
            / "frame000000000"
        )
        shutil.copyfile(emitted / "bits.bin", frame_dir / schema.ARTIFACT_TX_BITS_BIN)
        shutil.copyfile(
            emitted / "tx_symbol_grid.npy",
            frame_dir / schema.ARTIFACT_TX_SYMBOL_GRID_NPY,
        )
        shutil.copyfile(emitted / "iq.bin", frame_dir / schema.ARTIFACT_TX_RAW_IQ_BIN)

        loader = DatasetLoader(dataset_root)
        frame = loader.get_frame("bs0", schema.ROLE_BS_DOWNLINK_TX, 0)
        np.testing.assert_array_equal(frame.load_bytes("tx_bits", required=True), bits.tobytes())
        np.testing.assert_array_equal(
            frame.load_npy("tx_symbol_grid", required=True),
            expected_grid,
        )
        loaded_iq = frame.load_iq("tx_raw_iq", required=True)
        assert isinstance(loaded_iq, np.memmap)
        np.testing.assert_array_equal(loaded_iq, expected_iq)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(
            "usage: verify_cpp_writer_interop.py <OfflineWriterFixture>",
            file=sys.stderr,
        )
        return 2
    verify(Path(argv[1]).resolve())
    print("C++ writer -> NumPy -> DatasetLoader interoperability: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
