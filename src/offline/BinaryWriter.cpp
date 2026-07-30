#include "offline/BinaryWriter.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <type_traits>

namespace openisac::offline {
namespace {

constexpr std::size_t kBufferBytes = 64U * 1024U;

std::string display_path(const std::filesystem::path& path) {
    return path.string();
}

void validate_source(const void* data, std::size_t count, const char* label) {
    if (count != 0U && data == nullptr) {
        throw std::invalid_argument(std::string(label) + " source is null while count is non-zero");
    }
}

std::size_t checked_byte_count(std::size_t count, std::size_t element_size) {
    if (element_size != 0U && count > std::numeric_limits<std::size_t>::max() / element_size) {
        throw std::overflow_error("binary artifact byte count overflow");
    }
    return count * element_size;
}

std::ofstream open_output(const std::filesystem::path& path, bool overwrite) {
    if (path.empty()) {
        throw std::invalid_argument("binary artifact path must not be empty");
    }
    const auto parent = path.parent_path();
    if (!parent.empty() && !std::filesystem::is_directory(parent)) {
        throw std::runtime_error(
            "binary artifact parent directory does not exist: " + display_path(parent));
    }
    if (!overwrite && std::filesystem::exists(path)) {
        throw std::runtime_error("refusing to overwrite existing artifact: " + display_path(path));
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) {
        throw std::runtime_error("failed to open binary artifact: " + display_path(path));
    }
    return out;
}

void write_all(
    std::ofstream& out,
    const std::uint8_t* data,
    std::size_t count,
    const std::filesystem::path& path) {
    const auto max_chunk = static_cast<std::size_t>(std::numeric_limits<std::streamsize>::max());
    std::size_t offset = 0U;
    while (offset < count) {
        const std::size_t chunk = std::min(count - offset, max_chunk);
        out.write(
            reinterpret_cast<const char*>(data + offset),
            static_cast<std::streamsize>(chunk));
        if (!out) {
            throw std::runtime_error("failed while writing binary artifact: " + display_path(path));
        }
        offset += chunk;
    }
}

void finish_output(std::ofstream& out, const std::filesystem::path& path) {
    out.flush();
    if (!out) {
        throw std::runtime_error("failed to flush binary artifact: " + display_path(path));
    }
    out.close();
    if (!out) {
        throw std::runtime_error("failed to close binary artifact: " + display_path(path));
    }
}

void store_u16_le(std::uint8_t* dst, std::uint16_t value) {
    dst[0] = static_cast<std::uint8_t>(value & 0xffU);
    dst[1] = static_cast<std::uint8_t>((value >> 8U) & 0xffU);
}

void store_u32_le(std::uint8_t* dst, std::uint32_t value) {
    for (unsigned int i = 0; i < 4U; ++i) {
        dst[i] = static_cast<std::uint8_t>((value >> (8U * i)) & 0xffU);
    }
}

void store_u64_le(std::uint8_t* dst, std::uint64_t value) {
    for (unsigned int i = 0; i < 8U; ++i) {
        dst[i] = static_cast<std::uint8_t>((value >> (8U * i)) & 0xffU);
    }
}

std::uint32_t float_bits(float value) {
    static_assert(sizeof(float) == sizeof(std::uint32_t), "float32 is required");
    static_assert(std::numeric_limits<float>::is_iec559, "IEEE-754 float32 is required");
    std::uint32_t bits = 0U;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits;
}

std::uint64_t double_bits(double value) {
    static_assert(sizeof(double) == sizeof(std::uint64_t), "float64 is required");
    static_assert(std::numeric_limits<double>::is_iec559, "IEEE-754 float64 is required");
    std::uint64_t bits = 0U;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits;
}

template <typename Encoder>
void write_encoded(
    const std::filesystem::path& path,
    std::size_t count,
    std::size_t encoded_width,
    bool overwrite,
    Encoder&& encode) {
    checked_byte_count(count, encoded_width);
    auto out = open_output(path, overwrite);
    std::array<std::uint8_t, kBufferBytes> buffer{};
    const std::size_t elements_per_chunk = buffer.size() / encoded_width;
    std::size_t offset = 0U;
    while (offset < count) {
        const std::size_t chunk_count = std::min(count - offset, elements_per_chunk);
        for (std::size_t i = 0U; i < chunk_count; ++i) {
            encode(offset + i, buffer.data() + i * encoded_width);
        }
        write_all(out, buffer.data(), chunk_count * encoded_width, path);
        offset += chunk_count;
    }
    finish_output(out, path);
}

}  // namespace

void BinaryWriter::write_bytes(
    const std::filesystem::path& path,
    const std::uint8_t* data,
    std::size_t count,
    bool overwrite) {
    validate_source(data, count, "byte");
    auto out = open_output(path, overwrite);
    write_all(out, data, count, path);
    finish_output(out, path);
}

void BinaryWriter::write_bits_u8(
    const std::filesystem::path& path,
    const std::uint8_t* bits,
    std::size_t count,
    bool overwrite) {
    validate_source(bits, count, "bit");
    for (std::size_t i = 0U; i < count; ++i) {
        if (bits[i] > 1U) {
            std::ostringstream message;
            message << "bit artifact contains value " << static_cast<unsigned int>(bits[i])
                    << " at index " << i << ": " << display_path(path);
            throw std::invalid_argument(message.str());
        }
    }
    write_bytes(path, bits, count, overwrite);
}

void BinaryWriter::write_int16_le(
    const std::filesystem::path& path,
    const std::int16_t* values,
    std::size_t count,
    bool overwrite) {
    validate_source(values, count, "int16");
    write_encoded(path, count, 2U, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u16_le(dst, static_cast<std::uint16_t>(values[i]));
    });
}

void BinaryWriter::write_int32_le(
    const std::filesystem::path& path,
    const std::int32_t* values,
    std::size_t count,
    bool overwrite) {
    validate_source(values, count, "int32");
    write_encoded(path, count, 4U, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, static_cast<std::uint32_t>(values[i]));
    });
}

void BinaryWriter::write_float32_le(
    const std::filesystem::path& path,
    const float* values,
    std::size_t count,
    bool overwrite) {
    validate_source(values, count, "float32");
    write_encoded(path, count, 4U, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, float_bits(values[i]));
    });
}

void BinaryWriter::write_float64_le(
    const std::filesystem::path& path,
    const double* values,
    std::size_t count,
    bool overwrite) {
    validate_source(values, count, "float64");
    write_encoded(path, count, 8U, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u64_le(dst, double_bits(values[i]));
    });
}

void BinaryWriter::write_complex64_iq_le(
    const std::filesystem::path& path,
    const std::complex<float>* values,
    std::size_t count,
    bool overwrite) {
    validate_source(values, count, "complex64");
    write_encoded(path, count, 8U, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, float_bits(values[i].real()));
        store_u32_le(dst + 4U, float_bits(values[i].imag()));
    });
}

}  // namespace openisac::offline
