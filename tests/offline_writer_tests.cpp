#include "offline/BinaryWriter.hpp"
#include "offline/NpyWriter.hpp"

#include <chrono>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using openisac::offline::BinaryWriter;
using openisac::offline::NpyWriter;

class TemporaryDirectory final {
public:
    TemporaryDirectory() {
        const auto nonce = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        path_ = std::filesystem::temp_directory_path() /
                ("openisac-offline-writer-tests-" + std::to_string(nonce));
        if (!std::filesystem::create_directory(path_)) {
            throw std::runtime_error("failed to create test directory: " + path_.string());
        }
    }

    ~TemporaryDirectory() {
        std::error_code error;
        std::filesystem::remove_all(path_, error);
    }

    const std::filesystem::path& path() const {
        return path_;
    }

    TemporaryDirectory(const TemporaryDirectory&) = delete;
    TemporaryDirectory& operator=(const TemporaryDirectory&) = delete;

private:
    std::filesystem::path path_;
};

class TestContext final {
public:
    void check(bool condition, const std::string& message) {
        ++checks_;
        if (!condition) {
            ++failures_;
            std::cerr << "FAIL: " << message << '\n';
        }
    }

    template <typename Callable>
    void expect_throw(Callable&& callable, const std::string& message) {
        ++checks_;
        try {
            callable();
            ++failures_;
            std::cerr << "FAIL: expected exception: " << message << '\n';
        } catch (const std::exception&) {
        }
    }

    int result() const {
        if (failures_ == 0U) {
            std::cout << "OfflineWriterTests: " << checks_ << " checks passed\n";
            return 0;
        }
        std::cerr << "OfflineWriterTests: " << failures_ << " of " << checks_
                  << " checks failed\n";
        return 1;
    }

private:
    std::size_t checks_ = 0U;
    std::size_t failures_ = 0U;
};

std::vector<std::uint8_t> read_bytes(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in.is_open()) {
        throw std::runtime_error("failed to read test artifact: " + path.string());
    }
    return std::vector<std::uint8_t>(
        std::istreambuf_iterator<char>(in),
        std::istreambuf_iterator<char>());
}

std::size_t npy_payload_offset(const std::vector<std::uint8_t>& bytes) {
    if (bytes.size() < 10U) {
        throw std::runtime_error("NPY test artifact is too short");
    }
    const std::size_t header_size =
        static_cast<std::size_t>(bytes[8]) |
        (static_cast<std::size_t>(bytes[9]) << 8U);
    return 10U + header_size;
}

std::string npy_header(const std::vector<std::uint8_t>& bytes) {
    const std::size_t payload_offset = npy_payload_offset(bytes);
    if (payload_offset > bytes.size()) {
        throw std::runtime_error("NPY test header exceeds file size");
    }
    return std::string(bytes.begin() + 10, bytes.begin() + payload_offset);
}

std::uint32_t read_u32_le(const std::uint8_t* src) {
    return static_cast<std::uint32_t>(src[0]) |
           (static_cast<std::uint32_t>(src[1]) << 8U) |
           (static_cast<std::uint32_t>(src[2]) << 16U) |
           (static_cast<std::uint32_t>(src[3]) << 24U);
}

float read_float32_le(const std::uint8_t* src) {
    const std::uint32_t bits = read_u32_le(src);
    float value = 0.0F;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

void test_binary_writers(TestContext& test, const std::filesystem::path& root) {
    const std::vector<std::uint8_t> payload{0x00U, 0x7fU, 0xffU};
    const auto payload_path = root / "payload.bin";
    BinaryWriter::write_bytes(payload_path, payload.data(), payload.size());
    test.check(read_bytes(payload_path) == payload, "raw payload bytes must round-trip");

    const std::vector<std::uint8_t> bits{0U, 1U, 1U, 0U};
    const auto bits_path = root / "bits.bin";
    BinaryWriter::write_bits_u8(bits_path, bits.data(), bits.size());
    test.check(read_bytes(bits_path) == bits, "bit bytes must round-trip");

    const std::vector<std::uint8_t> invalid_bits{0U, 2U};
    test.expect_throw(
        [&] {
            BinaryWriter::write_bits_u8(
                root / "invalid-bits.bin",
                invalid_bits.data(),
                invalid_bits.size());
        },
        "non-binary bit value must be rejected");

    const std::vector<float> floats{1.0F, -2.5F};
    const auto float_path = root / "float32.bin";
    BinaryWriter::write_float32_le(float_path, floats.data(), floats.size());
    const std::vector<std::uint8_t> expected_float{
        0x00U, 0x00U, 0x80U, 0x3fU,
        0x00U, 0x00U, 0x20U, 0xc0U,
    };
    test.check(read_bytes(float_path) == expected_float, "float32 must be little-endian IEEE-754");

    const std::vector<double> doubles{1.0};
    const auto double_path = root / "float64.bin";
    BinaryWriter::write_float64_le(double_path, doubles.data(), doubles.size());
    const std::vector<std::uint8_t> expected_double{
        0x00U, 0x00U, 0x00U, 0x00U, 0x00U, 0x00U, 0xf0U, 0x3fU,
    };
    test.check(read_bytes(double_path) == expected_double, "float64 must be little-endian IEEE-754");

    const std::vector<std::int16_t> int16_values{-1, 0x1234};
    const auto int16_path = root / "int16.bin";
    BinaryWriter::write_int16_le(int16_path, int16_values.data(), int16_values.size());
    const std::vector<std::uint8_t> expected_i16{0xffU, 0xffU, 0x34U, 0x12U};
    test.check(read_bytes(int16_path) == expected_i16, "int16 must be little-endian");

    const std::vector<std::int32_t> int32_values{0x12345678, -1};
    const auto int32_path = root / "int32.bin";
    BinaryWriter::write_int32_le(int32_path, int32_values.data(), int32_values.size());
    const std::vector<std::uint8_t> expected_i32{
        0x78U, 0x56U, 0x34U, 0x12U, 0xffU, 0xffU, 0xffU, 0xffU,
    };
    test.check(read_bytes(int32_path) == expected_i32, "int32 must be little-endian");

    const std::vector<std::complex<float>> iq{{1.0F, -2.5F}};
    const auto iq_path = root / "iq.bin";
    BinaryWriter::write_complex64_iq_le(iq_path, iq.data(), iq.size());
    const std::vector<std::uint8_t> expected_iq{
        0x00U, 0x00U, 0x80U, 0x3fU,
        0x00U, 0x00U, 0x20U, 0xc0U,
    };
    test.check(read_bytes(iq_path) == expected_iq, "complex64 must be explicit I/Q float32");

    test.expect_throw(
        [&] { BinaryWriter::write_bytes(root / "null.bin", nullptr, 1U); },
        "null pointer with non-zero count must be rejected");
    test.expect_throw(
        [&] { BinaryWriter::write_bytes(payload_path, payload.data(), payload.size()); },
        "existing binary artifact must not be overwritten");
    test.check(read_bytes(payload_path) == payload, "overwrite rejection must preserve original bytes");
}

void test_npy_writers(TestContext& test, const std::filesystem::path& root) {
    const std::vector<std::uint8_t> u1{0U, 1U, 2U};
    const auto u1_path = root / "u1.npy";
    NpyWriter::write_uint8(u1_path, u1.data(), u1.size(), {u1.size()});
    const auto u1_bytes = read_bytes(u1_path);
    test.check(
        u1_bytes.size() >= 10U &&
            u1_bytes[0] == 0x93U &&
            std::string(u1_bytes.begin() + 1, u1_bytes.begin() + 6) == "NUMPY" &&
            u1_bytes[6] == 1U &&
            u1_bytes[7] == 0U,
        "NPY magic and v1.0 bytes must be valid");
    test.check(npy_payload_offset(u1_bytes) % 16U == 0U, "NPY payload must be 16-byte aligned");
    const std::string u1_header = npy_header(u1_bytes);
    test.check(
        u1_header.find("'descr': '|u1'") != std::string::npos &&
            u1_header.find("'fortran_order': False") != std::string::npos &&
            u1_header.find("'shape': (3,)") != std::string::npos &&
            !u1_header.empty() &&
            u1_header.back() == '\n',
        "NPY uint8 header and one-dimensional tuple must be canonical");

    const std::vector<std::int16_t> i2{-2, 3};
    const std::vector<std::int32_t> i4{-4, 5};
    const std::vector<float> f4{1.25F, -3.5F};
    const std::vector<double> f8{2.5, -7.0};
    const std::vector<std::complex<float>> c8{{1.0F, 2.0F}, {-3.0F, 4.0F}};
    NpyWriter::write_int16(root / "i2.npy", i2.data(), i2.size(), {2U});
    NpyWriter::write_int32(root / "i4.npy", i4.data(), i4.size(), {2U});
    NpyWriter::write_float32(root / "f4.npy", f4.data(), f4.size(), {2U});
    NpyWriter::write_float64(root / "f8.npy", f8.data(), f8.size(), {2U});
    NpyWriter::write_complex64(root / "c8.npy", c8.data(), c8.size(), {2U});
    test.check(
        npy_header(read_bytes(root / "i2.npy")).find("'descr': '<i2'") != std::string::npos,
        "NPY int16 descriptor must be <i2");
    test.check(
        npy_header(read_bytes(root / "i4.npy")).find("'descr': '<i4'") != std::string::npos,
        "NPY int32 descriptor must be <i4");
    test.check(
        npy_header(read_bytes(root / "f4.npy")).find("'descr': '<f4'") != std::string::npos,
        "NPY float32 descriptor must be <f4");
    test.check(
        npy_header(read_bytes(root / "f8.npy")).find("'descr': '<f8'") != std::string::npos,
        "NPY float64 descriptor must be <f8");
    test.check(
        npy_header(read_bytes(root / "c8.npy")).find("'descr': '<c8'") != std::string::npos,
        "NPY complex64 descriptor must be <c8");

    test.expect_throw(
        [&] { NpyWriter::write_uint8(root / "shape-mismatch.npy", u1.data(), u1.size(), {4U}); },
        "shape/count mismatch must be rejected");
    test.expect_throw(
        [&] {
            NpyWriter::write_uint8(
                root / "shape-overflow.npy",
                u1.data(),
                u1.size(),
                {std::numeric_limits<std::size_t>::max(), 2U});
        },
        "shape multiplication overflow must be rejected");
    test.expect_throw(
        [&] { NpyWriter::write_float32(root / "null.npy", nullptr, 1U, {1U}); },
        "NPY null pointer with non-zero count must be rejected");
    test.expect_throw(
        [&] { NpyWriter::write_uint8(u1_path, u1.data(), u1.size(), {u1.size()}); },
        "existing NPY artifact must not be overwritten");

    constexpr std::size_t num_symbols = 2U;
    constexpr std::size_t fft_size = 3U;
    const std::vector<std::complex<float>> symbol_major{
        {0.0F, 10.0F}, {1.0F, 11.0F}, {2.0F, 12.0F},
        {100.0F, 110.0F}, {101.0F, 111.0F}, {102.0F, 112.0F},
    };
    const auto grid_path = root / "grid.npy";
    NpyWriter::write_complex64_grid_symbol_major(
        grid_path,
        symbol_major.data(),
        num_symbols,
        fft_size);
    const auto grid_bytes = read_bytes(grid_path);
    const auto grid_offset = npy_payload_offset(grid_bytes);
    test.check(
        npy_header(grid_bytes).find("'shape': (3, 2)") != std::string::npos,
        "OpenISAC grid NPY shape must be (subcarrier, symbol)");
    const std::vector<std::complex<float>> expected_grid{
        {0.0F, 10.0F}, {100.0F, 110.0F},
        {1.0F, 11.0F}, {101.0F, 111.0F},
        {2.0F, 12.0F}, {102.0F, 112.0F},
    };
    bool grid_matches = grid_bytes.size() == grid_offset + expected_grid.size() * 8U;
    for (std::size_t i = 0U; grid_matches && i < expected_grid.size(); ++i) {
        const auto* encoded = grid_bytes.data() + grid_offset + i * 8U;
        grid_matches =
            read_float32_le(encoded) == expected_grid[i].real() &&
            read_float32_le(encoded + 4U) == expected_grid[i].imag();
    }
    test.check(grid_matches, "OpenISAC symbol-major grid must be physically transposed");
}

}  // namespace

int main() {
    try {
        TemporaryDirectory temporary_directory;
        TestContext test;
        test_binary_writers(test, temporary_directory.path());
        test_npy_writers(test, temporary_directory.path());
        return test.result();
    } catch (const std::exception& error) {
        std::cerr << "OfflineWriterTests fatal error: " << error.what() << '\n';
        return 2;
    }
}
