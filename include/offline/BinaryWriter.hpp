#pragma once

#include <complex>
#include <cstddef>
#include <cstdint>
#include <filesystem>

namespace openisac::offline {

/**
 * Dependency-free writers for Dataset v1 binary artifacts.
 *
 * Every multi-byte value is serialized explicitly in little-endian order.
 * Existing files are rejected by default so higher-level frame transactions
 * cannot silently replace a previously committed artifact.
 */
class BinaryWriter final {
public:
    static void write_bytes(
        const std::filesystem::path& path,
        const std::uint8_t* data,
        std::size_t count,
        bool overwrite = false);

    static void write_bits_u8(
        const std::filesystem::path& path,
        const std::uint8_t* bits,
        std::size_t count,
        bool overwrite = false);

    static void write_int16_le(
        const std::filesystem::path& path,
        const std::int16_t* values,
        std::size_t count,
        bool overwrite = false);

    static void write_int32_le(
        const std::filesystem::path& path,
        const std::int32_t* values,
        std::size_t count,
        bool overwrite = false);

    static void write_float32_le(
        const std::filesystem::path& path,
        const float* values,
        std::size_t count,
        bool overwrite = false);

    static void write_float64_le(
        const std::filesystem::path& path,
        const double* values,
        std::size_t count,
        bool overwrite = false);

    static void write_complex64_iq_le(
        const std::filesystem::path& path,
        const std::complex<float>* values,
        std::size_t count,
        bool overwrite = false);

    BinaryWriter() = delete;
};

}  // namespace openisac::offline
