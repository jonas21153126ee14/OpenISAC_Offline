#include "SensingReceiver.hpp"

#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

using namespace openisac::sensing;
using Complex = std::complex<float>;

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

static void close(Complex actual, Complex expected, const char* message) {
    check(std::abs(actual - expected) <= 3e-5f * (1.0f + std::abs(expected)), message);
}

int main() {
    check(parse_receiver_mode("RF") == ReceiverMode::ReciprocalFilter, "RF parsing");
    check(parse_receiver_mode("mf") == ReceiverMode::MatchedFilter, "MF parsing");
    for (const auto* invalid : {"", "auto", "MMSE", "RFF"}) {
        bool rejected = false;
        try { parse_receiver_mode(invalid); } catch (const std::invalid_argument&) { rejected = true; }
        check(rejected, "invalid receiver accepted");
    }

    constexpr std::size_t n = 16, stride = 24;
    constexpr float pi = 3.14159265358979323846f;
    const Complex gain{0.7f, -0.3f};
    std::array<Complex, n> tx{}, rx{}, truth{};
    // Nonconstant modulus, nonuniform power and actual TX backoff. Delay = 3 bins.
    for (std::size_t k = 0; k < n; ++k) {
        tx[k] = Complex{static_cast<float>(2 * (k % 4) + 1), k % 2 ? -1.0f : 3.0f} * 0.2f;
        truth[k] = gain * std::polar(1.0f, -2.0f * pi * k * 3.0f / n);
        rx[k] = tx[k] * truth[k];
    }
    std::array<std::array<Complex, stride>, 2> outputs{};
    for (std::size_t m = 0; m < 2; ++m) {
        const auto mode = m == 0 ? ReceiverMode::ReciprocalFilter : ReceiverMode::MatchedFilter;
        auto& row = outputs[m];
        row.fill({99.0f, 1.0f});
        std::copy(rx.begin(), rx.end(), row.begin());
        filter_row_with_shift(row.data(), tx.data(), n, stride, mode);
        for (std::size_t k = 0; k < n; ++k) {
            const auto actual = row[(k + n / 2) % n];
            const auto expected = m == 0 ? truth[k] : truth[k] * std::norm(tx[k]);
            close(actual, expected, "receiver output/FFT shift differs from known channel");
            close(actual, filter_sample(rx[k], tx[k], mode), "dense and sparse filters disagree");
            close(channel_from_filtered(actual, tx[k], mode), truth[k], "receiver biases CSI/calibration");
            // Deterministic additive noise must obey the same filter, not disappear.
            const Complex noise{0.02f, -0.04f};
            const auto noisy_expected = m == 0 ? (rx[k] + noise) / tx[k]
                                               : (rx[k] + noise) * std::conj(tx[k]);
            close(filter_sample(rx[k] + noise, tx[k], mode), noisy_expected, "noise transfer mismatch");
        }
        for (std::size_t k = n; k < stride; ++k)
            check(row[k] == Complex{}, "nonzero range FFT padding");
    }
    float mf_sidelobes = 0;
    for (std::size_t delay = 0; delay < n; ++delay) {
        Complex rf{}, mf{};
        for (std::size_t k = 0; k < n; ++k) {
            const auto phase = std::polar(1.0f, 2.0f * pi * k * delay / n) / static_cast<float>(n);
            rf += outputs[0][(k + n / 2) % n] * phase;
            mf += outputs[1][(k + n / 2) % n] * phase;
        }
        close(rf, delay == 3 ? gain : Complex{}, "RF failed known-delay ranging");
        if (delay != 3) mf_sidelobes += std::norm(mf);
    }
    check(mf_sidelobes > 0.01f, "MF incorrectly behaves like RF for unequal symbol powers");

    // Compact masks can select an odd number of carriers.
    for (const auto mode : {ReceiverMode::MatchedFilter, ReceiverMode::ReciprocalFilter}) {
        std::array<Complex, 5> odd{{{2, 0}, {4, 0}, {6, 0}, {99, 0}, {99, 0}}};
        const std::array<Complex, 3> reference{{{2, 0}, {2, 0}, {2, 0}}};
        filter_row_with_shift(odd.data(), reference.data(), 3, odd.size(), mode);
        const float scale = mode == ReceiverMode::MatchedFilter ? 4.0f : 1.0f;
        close(odd[0], {3 * scale, 0}, "odd FFT shift bin 0");
        close(odd[1], {scale, 0}, "odd FFT shift bin 1");
        close(odd[2], {2 * scale, 0}, "odd FFT shift bin 2");
        check(odd[3] == Complex{} && odd[4] == Complex{}, "odd FFT padding");
    }

    const Complex y{2.0f, -3.0f};
    for (const auto x : {Complex{1, 0}, Complex{0, -1}, Complex{-1, 0}, Complex{0, 1}})
        close(filter_sample(y, x, ReceiverMode::MatchedFilter),
              filter_sample(y, x, ReceiverMode::ReciprocalFilter), "unit-modulus MF/RF equivalence");
    // Load bad input bits at runtime: constant-folding Inf arithmetic itself is
    // outside the -ffast-math contract, whereas the receiver must reject input bits.
    volatile std::uint32_t infinity_bits = 0x7f800000U, nan_bits = 0x7fc00000U;
    const std::uint32_t infinity_value = infinity_bits, nan_value = nan_bits;
    float infinity, nan;
    std::memcpy(&infinity, &infinity_value, sizeof(float));
    std::memcpy(&nan, &nan_value, sizeof(float));
    for (const auto mode : {ReceiverMode::MatchedFilter, ReceiverMode::ReciprocalFilter}) {
        for (const auto x : {Complex{}, Complex{infinity, 0}, Complex{nan, 0}, Complex{0, nan}}) {
            const auto output = filter_sample(y, x, mode);
            if (output != Complex{}) {
                std::uint32_t input_bits[2], output_bits[2];
                std::memcpy(input_bits, &x, sizeof(x));
                std::memcpy(output_bits, &output, sizeof(output));
                std::cerr << "bad reference: mode=" << static_cast<int>(mode)
                    << " input=" << input_bits[0] << ',' << input_bits[1]
                    << " output=" << output_bits[0] << ',' << output_bits[1] << '\n';
                check(false, "invalid TX reference was not nulled");
            }
        }
    }
    check(filter_sample(y, {1e-8f, 0}, ReceiverMode::ReciprocalFilter) == Complex{}, "RF tiny divisor");
    check(filter_sample(y, {1e-8f, 0}, ReceiverMode::MatchedFilter) != Complex{}, "MF needlessly divides tiny TX");
    std::cout << "PASS: MF/RF selection, unequal-power delayed echo, noise, dense/sparse parity, "
                 "CSI/calibration invariance, FFT shift/padding, null references and constant modulus\n";
}
