#include "offline/BinaryWriter.hpp"
#include "offline/NpyWriter.hpp"

#include <complex>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {

using openisac::offline::BinaryWriter;
using openisac::offline::NpyWriter;

constexpr std::size_t kFftSize = 8U;
constexpr std::size_t kNumSymbols = 4U;
constexpr std::size_t kSampleCount = 16U;

void emit_fixture(const std::filesystem::path& output_dir) {
    if (!std::filesystem::is_directory(output_dir)) {
        throw std::runtime_error("fixture output directory does not exist: " + output_dir.string());
    }

    const std::vector<std::uint8_t> payload{0xaaU, 0x55U, 0x10U, 0xefU};
    const std::vector<std::uint8_t> bits{1U, 0U, 1U, 0U, 1U, 1U, 0U, 0U};
    const std::vector<std::int16_t> i2{-32768, -2, 0, 7, 32767};
    const std::vector<std::int32_t> i4{-2147483647 - 1, -3, 0, 9, 2147483647};
    const std::vector<float> f4{-2.5F, 0.0F, 1.0F, 3.25F};
    const std::vector<double> f8{-7.5, 0.0, 1.0, 9.125};
    const std::vector<std::complex<float>> c8{
        {1.0F, -1.0F},
        {-2.5F, 3.25F},
        {0.0F, 0.5F},
    };

    std::vector<std::complex<float>> iq(kSampleCount);
    for (std::size_t i = 0U; i < iq.size(); ++i) {
        iq[i] = {
            static_cast<float>(i),
            static_cast<float>(iq.size() - 1U - i),
        };
    }

    std::vector<std::complex<float>> symbol_major(kNumSymbols * kFftSize);
    for (std::size_t symbol = 0U; symbol < kNumSymbols; ++symbol) {
        for (std::size_t subcarrier = 0U; subcarrier < kFftSize; ++subcarrier) {
            symbol_major[symbol * kFftSize + subcarrier] = {
                static_cast<float>(subcarrier),
                static_cast<float>(symbol),
            };
        }
    }

    BinaryWriter::write_bytes(output_dir / "payload.bin", payload.data(), payload.size());
    BinaryWriter::write_bits_u8(output_dir / "bits.bin", bits.data(), bits.size());
    BinaryWriter::write_complex64_iq_le(output_dir / "iq.bin", iq.data(), iq.size());

    NpyWriter::write_uint8(output_dir / "u1.npy", bits.data(), bits.size(), {bits.size()});
    NpyWriter::write_int16(output_dir / "i2.npy", i2.data(), i2.size(), {i2.size()});
    NpyWriter::write_int32(output_dir / "i4.npy", i4.data(), i4.size(), {i4.size()});
    NpyWriter::write_float32(output_dir / "f4.npy", f4.data(), f4.size(), {2U, 2U});
    NpyWriter::write_float64(output_dir / "f8.npy", f8.data(), f8.size(), {f8.size()});
    NpyWriter::write_complex64(output_dir / "c8.npy", c8.data(), c8.size(), {c8.size()});
    NpyWriter::write_complex64_grid_symbol_major(
        output_dir / "tx_symbol_grid.npy",
        symbol_major.data(),
        kNumSymbols,
        kFftSize);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: OfflineWriterFixture <existing-output-directory>\n";
        return 2;
    }
    try {
        emit_fixture(std::filesystem::path(argv[1]));
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "OfflineWriterFixture error: " << error.what() << '\n';
        return 1;
    }
}
