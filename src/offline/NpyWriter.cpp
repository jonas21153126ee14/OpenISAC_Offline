#include "offline/NpyWriter.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace openisac::offline {
namespace {

constexpr std::array<std::uint8_t, 6> kNpyMagic{{0x93U, 'N', 'U', 'M', 'P', 'Y'}};
constexpr std::size_t kNpyPrefixBytes = 10U;
constexpr std::size_t kNpyAlignment = 16U;
constexpr std::size_t kBufferBytes = 64U * 1024U;

std::string display_path(const std::filesystem::path& path) {
    return path.string();
}

void validate_source(const void* data, std::size_t count, const char* label) {
    if (count != 0U && data == nullptr) {
        throw std::invalid_argument(std::string(label) + " source is null while count is non-zero");
    }
}

std::size_t checked_shape_count(const std::vector<std::size_t>& shape) {
    std::size_t product = 1U;
    for (const std::size_t dimension : shape) {
        if (dimension != 0U && product > std::numeric_limits<std::size_t>::max() / dimension) {
            throw std::overflow_error("NPY shape element count overflow");
        }
        product *= dimension;
    }
    return product;
}

void validate_shape_count(const std::vector<std::size_t>& shape, std::size_t count) {
    const std::size_t expected = checked_shape_count(shape);
    if (expected != count) {
        std::ostringstream message;
        message << "NPY shape contains " << expected << " elements but source contains " << count;
        throw std::invalid_argument(message.str());
    }
}

std::string shape_literal(const std::vector<std::size_t>& shape) {
    if (shape.empty()) {
        return "()";
    }
    std::ostringstream out;
    out << '(';
    for (std::size_t i = 0U; i < shape.size(); ++i) {
        if (i != 0U) {
            out << ", ";
        }
        out << shape[i];
    }
    if (shape.size() == 1U) {
        out << ',';
    }
    out << ')';
    return out.str();
}

std::string make_header(const char* descriptor, const std::vector<std::size_t>& shape) {
    std::ostringstream dictionary;
    dictionary << "{'descr': '" << descriptor
               << "', 'fortran_order': False, 'shape': " << shape_literal(shape) << ", }";
    std::string header = dictionary.str();
    const std::size_t used_with_newline = kNpyPrefixBytes + header.size() + 1U;
    const std::size_t padding =
        (kNpyAlignment - (used_with_newline % kNpyAlignment)) % kNpyAlignment;
    header.append(padding, ' ');
    header.push_back('\n');
    if (header.size() > std::numeric_limits<std::uint16_t>::max()) {
        throw std::length_error("NPY v1.0 header exceeds uint16 length");
    }
    return header;
}

std::ofstream open_output(const std::filesystem::path& path, bool overwrite) {
    if (path.empty()) {
        throw std::invalid_argument("NPY path must not be empty");
    }
    const auto parent = path.parent_path();
    if (!parent.empty() && !std::filesystem::is_directory(parent)) {
        throw std::runtime_error("NPY parent directory does not exist: " + display_path(parent));
    }
    if (!overwrite && std::filesystem::exists(path)) {
        throw std::runtime_error("refusing to overwrite existing NPY artifact: " + display_path(path));
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) {
        throw std::runtime_error("failed to open NPY artifact: " + display_path(path));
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
            throw std::runtime_error("failed while writing NPY artifact: " + display_path(path));
        }
        offset += chunk;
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

void write_header(
    std::ofstream& out,
    const std::filesystem::path& path,
    const char* descriptor,
    const std::vector<std::size_t>& shape) {
    const std::string header = make_header(descriptor, shape);
    write_all(out, kNpyMagic.data(), kNpyMagic.size(), path);
    const std::array<std::uint8_t, 2> version{{1U, 0U}};
    write_all(out, version.data(), version.size(), path);
    std::array<std::uint8_t, 2> header_length{};
    store_u16_le(header_length.data(), static_cast<std::uint16_t>(header.size()));
    write_all(out, header_length.data(), header_length.size(), path);
    write_all(
        out,
        reinterpret_cast<const std::uint8_t*>(header.data()),
        header.size(),
        path);
}

void finish_output(std::ofstream& out, const std::filesystem::path& path) {
    out.flush();
    if (!out) {
        throw std::runtime_error("failed to flush NPY artifact: " + display_path(path));
    }
    out.close();
    if (!out) {
        throw std::runtime_error("failed to close NPY artifact: " + display_path(path));
    }
}

template <typename Encoder>
void write_npy_encoded(
    const std::filesystem::path& path,
    const char* descriptor,
    std::size_t count,
    std::size_t encoded_width,
    const std::vector<std::size_t>& shape,
    bool overwrite,
    Encoder&& encode) {
    validate_shape_count(shape, count);
    if (encoded_width != 0U && count > std::numeric_limits<std::size_t>::max() / encoded_width) {
        throw std::overflow_error("NPY payload byte count overflow");
    }
    auto out = open_output(path, overwrite);
    write_header(out, path, descriptor, shape);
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

void NpyWriter::write_uint8(
    const std::filesystem::path& path,
    const std::uint8_t* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "uint8");
    write_npy_encoded(path, "|u1", count, 1U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        dst[0] = values[i];
    });
}

void NpyWriter::write_int16(
    const std::filesystem::path& path,
    const std::int16_t* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "int16");
    write_npy_encoded(path, "<i2", count, 2U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u16_le(dst, static_cast<std::uint16_t>(values[i]));
    });
}

void NpyWriter::write_int32(
    const std::filesystem::path& path,
    const std::int32_t* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "int32");
    write_npy_encoded(path, "<i4", count, 4U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, static_cast<std::uint32_t>(values[i]));
    });
}

void NpyWriter::write_float32(
    const std::filesystem::path& path,
    const float* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "float32");
    write_npy_encoded(path, "<f4", count, 4U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, float_bits(values[i]));
    });
}

void NpyWriter::write_float64(
    const std::filesystem::path& path,
    const double* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "float64");
    write_npy_encoded(path, "<f8", count, 8U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u64_le(dst, double_bits(values[i]));
    });
}

void NpyWriter::write_complex64(
    const std::filesystem::path& path,
    const std::complex<float>* values,
    std::size_t count,
    const std::vector<std::size_t>& shape,
    bool overwrite) {
    validate_source(values, count, "complex64");
    write_npy_encoded(path, "<c8", count, 8U, shape, overwrite, [values](std::size_t i, std::uint8_t* dst) {
        store_u32_le(dst, float_bits(values[i].real()));
        store_u32_le(dst + 4U, float_bits(values[i].imag()));
    });
}

void NpyWriter::write_complex64_grid_symbol_major(
    const std::filesystem::path& path,
    const std::complex<float>* symbol_major_values,
    std::size_t num_symbols,
    std::size_t fft_size,
    bool overwrite) {
    if (num_symbols != 0U && fft_size > std::numeric_limits<std::size_t>::max() / num_symbols) {
        throw std::overflow_error("OpenISAC grid element count overflow");
    }
    const std::size_t count = num_symbols * fft_size;
    validate_source(symbol_major_values, count, "complex64 grid");
    const std::vector<std::size_t> shape{fft_size, num_symbols};
    write_npy_encoded(
        path,
        "<c8",
        count,
        8U,
        shape,
        overwrite,
        [symbol_major_values, num_symbols, fft_size](std::size_t output_index, std::uint8_t* dst) {
            const std::size_t subcarrier = output_index / num_symbols;
            const std::size_t symbol = output_index % num_symbols;
            const std::size_t input_index = symbol * fft_size + subcarrier;
            const auto value = symbol_major_values[input_index];
            store_u32_le(dst, float_bits(value.real()));
            store_u32_le(dst + 4U, float_bits(value.imag()));
        });
}

}  // namespace openisac::offline
