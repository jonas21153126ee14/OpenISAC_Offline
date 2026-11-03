#pragma once

#include <array>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

// Opt-in pilot acquisition marker. Symbol 3 remains the channel reference;
// symbol 4 differs only by BPSK signs on non-comb-pilot carriers. No payload RE.
// [magic:16 | random session:64 | generated frame:64 | CRC-32:32], big endian,
// MSB first, repeated five times. Session/frame zero are reserved as invalid.
// Generated frame ID is NOT air_frame_seq: the recorded TX maps them together.
// Emergency idle fallback templates have no marker and must not be paired.
namespace openisac::pilot_identity {
constexpr std::size_t reference_symbol = 3;
constexpr std::size_t marker_symbol = 4;
constexpr std::size_t word_bytes = 22;
constexpr std::size_t word_bits = word_bytes * 8;
constexpr std::size_t repetitions = 5;
constexpr std::size_t carrier_count = word_bits * repetitions;

inline std::uint32_t crc32(const std::uint8_t* data, std::size_t size) {
    std::uint32_t crc = 0xffffffffU;
    for (std::size_t i = 0; i < size; ++i) {
        crc ^= data[i];
        for (unsigned j = 0; j < 8; ++j)
            crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    }
    return ~crc;
}

inline std::array<std::uint8_t, word_bytes> encode(std::uint64_t session, std::uint64_t frame) {
    if (session == 0 || frame == 0) throw std::invalid_argument("pilot identity cannot be zero");
    std::array<std::uint8_t, word_bytes> result{};
    result[0] = 0xd3; result[1] = 0xa5;
    for (unsigned i = 0; i < 8; ++i) {
        result[2 + i] = static_cast<std::uint8_t>(session >> (56 - 8 * i));
        result[10 + i] = static_cast<std::uint8_t>(frame >> (56 - 8 * i));
    }
    const auto crc = crc32(result.data(), 18);
    for (unsigned i = 0; i < 4; ++i)
        result[18 + i] = static_cast<std::uint8_t>(crc >> (24 - 8 * i));
    return result;
}

inline void apply(std::complex<float>* symbol, const std::vector<int>& carriers,
                  std::uint64_t session, std::uint64_t frame) {
    if (carriers.size() < carrier_count) throw std::invalid_argument("not enough pilot identity carriers");
    const auto word = encode(session, frame);
    for (std::size_t i = 0; i < carrier_count; ++i) {
        const auto bit = i % word_bits;
        if ((word[bit / 8] >> (7 - bit % 8)) & 1U) symbol[carriers[i]] = -symbol[carriers[i]];
    }
}
} // namespace openisac::pilot_identity
