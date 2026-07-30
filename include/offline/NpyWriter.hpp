#pragma once

#include <complex>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <vector>

namespace openisac::offline {

/**
 * Minimal NumPy v1.0 writer for the dtypes used by Offline Dataset v1.
 *
 * Arrays are always written in C order with explicit little-endian descriptors
 * for multi-byte values. No Python runtime or third-party NPY library is used.
 */
class NpyWriter final {
public:
    static void write_uint8(
        const std::filesystem::path& path,
        const std::uint8_t* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    static void write_int16(
        const std::filesystem::path& path,
        const std::int16_t* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    static void write_int32(
        const std::filesystem::path& path,
        const std::int32_t* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    static void write_float32(
        const std::filesystem::path& path,
        const float* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    static void write_float64(
        const std::filesystem::path& path,
        const double* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    static void write_complex64(
        const std::filesystem::path& path,
        const std::complex<float>* values,
        std::size_t count,
        const std::vector<std::size_t>& shape,
        bool overwrite = false);

    /**
     * Convert OpenISAC's contiguous [symbol][subcarrier] grid into Dataset
     * canonical [subcarrier][ofdm_symbol] order while writing.
     */
    static void write_complex64_grid_symbol_major(
        const std::filesystem::path& path,
        const std::complex<float>* symbol_major_values,
        std::size_t num_symbols,
        std::size_t fft_size,
        bool overwrite = false);

    NpyWriter() = delete;
};

}  // namespace openisac::offline
