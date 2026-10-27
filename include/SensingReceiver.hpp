#pragma once

#include "power_control/AllocationPlan.hpp"

#include <algorithm>
#include <cctype>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>

namespace openisac::sensing {

using ReceiverMode = power_control::SensingFilterMode;

inline std::string uppercase_receiver_name(std::string name) {
    std::transform(name.begin(), name.end(), name.begin(),
        [](unsigned char c) { return static_cast<char>(std::toupper(c)); });
    return name;
}

inline ReceiverMode parse_receiver_mode(const std::string& name) {
    const auto normalized = uppercase_receiver_name(name);
    if (normalized == "RF") return ReceiverMode::ReciprocalFilter;
    if (normalized == "MF") return ReceiverMode::MatchedFilter;
    throw std::invalid_argument("sensing.receiver must be RF or MF; got '" + name + "'");
}

// Bitwise finite check remains effective in the real-time -ffast-math build.
inline bool valid_reference_components(const std::complex<float>& tx) {
    std::uint32_t bits[2];
    static_assert(sizeof(bits) == sizeof(tx));
    std::memcpy(bits, &tx, sizeof(bits));
    // Also prevent overflow of |X|^2. Inspect memory before any floating-point
    // accessor/arithmetic, which fast-math is allowed to assume is finite.
    return (bits[0] & 0x7fffffffU) < 0x5f000000U &&
           (bits[1] & 0x7fffffffU) < 0x5f000000U;
}

template<bool Reciprocal>
inline std::complex<float> filter_sample(
    const std::complex<float>& rx, const std::complex<float>& tx)
{
    if (!valid_reference_components(tx)) return {};
    const float power = tx.real() * tx.real() + tx.imag() * tx.imag();
    if (power <= (Reciprocal ? 1.0e-12f : 0.0f)) return {};
    const float gain = Reciprocal ? 1.0f / power : 1.0f;
    return {(rx.real() * tx.real() + rx.imag() * tx.imag()) * gain,
            (rx.imag() * tx.real() - rx.real() * tx.imag()) * gain};
}

inline std::complex<float> filter_sample(
    const std::complex<float>& rx, const std::complex<float>& tx, ReceiverMode mode)
{
    return mode == ReceiverMode::MatchedFilter
        ? filter_sample<false>(rx, tx) : filter_sample<true>(rx, tx);
}

// Calibration and optimizer CSI always represent H = Y/X, including in MF mode.
inline std::complex<float> channel_from_filtered(
    const std::complex<float>& filtered, const std::complex<float>& tx, ReceiverMode mode)
{
    if (!valid_reference_components(tx)) return {};
    const float power = tx.real() * tx.real() + tx.imag() * tx.imag();
    if (power <= 1.0e-12f) return {};
    return mode == ReceiverMode::MatchedFilter ? filtered / power : filtered;
}

template<bool Reciprocal>
inline void filter_row_with_shift(
    std::complex<float>* data, const std::complex<float>* tx,
    std::size_t fft_size, std::size_t range_stride)
{
    const std::size_t half = fft_size / 2;
    if (fft_size % 2 != 0) {
        for (std::size_t k = 0; k < fft_size; ++k)
            data[k] = filter_sample<Reciprocal>(data[k], tx[k]);
        std::rotate(data, data + half + 1, data + fft_size);
        std::fill(data + fft_size, data + range_stride, std::complex<float>{});
        return;
    }
    #pragma omp simd
    for (std::size_t k = 0; k < half; ++k) {
        const auto first = filter_sample<Reciprocal>(data[k], tx[k]);
        const auto second = filter_sample<Reciprocal>(data[k + half], tx[k + half]);
        data[k] = second;
        data[k + half] = first;
    }
    std::fill(data + fft_size, data + range_stride, std::complex<float>{});
}

inline void filter_row_with_shift(
    std::complex<float>* data, const std::complex<float>* tx,
    std::size_t fft_size, std::size_t range_stride, ReceiverMode mode)
{
    if (mode == ReceiverMode::MatchedFilter) {
        filter_row_with_shift<false>(data, tx, fft_size, range_stride);
    } else {
        filter_row_with_shift<true>(data, tx, fft_size, range_stride);
    }
}

} // namespace openisac::sensing
