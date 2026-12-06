#include "OFDMCore.hpp"
#include <iostream>
#include <stdexcept>

namespace {
void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void check_spectrum(MicroDopplerState& state, int signed_bin, float amplitude) {
    std::vector<float> spectrum;
    uint32_t rows = 0, cols = 0;
    std::array<float, 4> extent;
    check(state.compute_spectrum(spectrum, rows, cols, extent), "missing STFT");
    check(rows == 256 && cols > 0, "wrong STFT dimensions");
    const int expected_row = 128 + signed_bin;
    const float expected_db = 20.0f * std::log10(amplitude);
    for (size_t col = 0; col < cols; ++col) {
        size_t peak = 0;
        for (size_t row = 1; row < rows; ++row)
            if (spectrum[row * cols + col] > spectrum[peak * cols + col]) peak = row;
        check(static_cast<int>(peak) == expected_row, "wrong signed Doppler peak");
        check(std::abs(spectrum[peak * cols + col] - expected_db) < 0.02f,
              "STFT tone amplitude is not normalized or varies between CPIs");
    }
    const float frequency = extent[2] + (expected_row + 0.5f) * (extent[3] - extent[2]) / rows;
    check(std::abs(frequency - signed_bin / 256.0f) < 1e-6f, "Doppler pixel centre wrong");
    check(std::abs(extent[0] + 0.5f * (extent[1] - extent[0]) / cols - 127.5f) < 1e-6f,
          "STFT time pixel centre wrong");
}
} // namespace

int main() {
    for (const int signed_bin : {-13, 9}) {
        MicroDopplerState md;
        std::vector<std::complex<float>> signal(6123);
        for (size_t i = 0; i < signal.size(); ++i)
            signal[i] = std::polar(0.1f, static_cast<float>(2.0 * M_PI * signed_bin * i / 256.0));
        md.append_samples(signal.data(), 123);
        std::vector<float> spectrum;
        uint32_t rows = 5, cols = 5;
        std::array<float, 4> extent;
        check(!md.compute_spectrum(spectrum, rows, cols, extent) && rows == 0 && cols == 0,
              "warmup incorrectly produced a spectrum");
        md.append_samples(signal.data() + 123, 6000);
        check(md.size() == 5000, "ring buffer did not wrap");
        check_spectrum(md, signed_bin, 0.1f);
        md.clear();
        check(md.size() == 0 && !md.compute_spectrum(spectrum, rows, cols, extent),
              "clear retained old micro-Doppler history");
    }

    // Real window + FFTW range transform, with and without zero padding. The
    // continuous MD tone must survive arbitrary CPI boundaries without the
    // per-CPI Hamming envelope or unnormalized IFFT gain.
    for (const size_t fft_length : {128u, 256u}) {
        constexpr size_t native = 128, cpi = 100;
        SensingProcessor core({native, fft_length, cpi, cpi});
        AlignedFloatVector range_window, doppler_window;
        core.init_windows(range_window, doppler_window);
        MicroDopplerState md;
        const size_t target_bin = 5 * fft_length / native;
        for (size_t block = 0; block < 60; ++block) {
            core.clear_channel_buffer();
            auto& input = core.channel_buffer();
            for (size_t row = 0; row < cpi; ++row)
                for (size_t sc = 0; sc < native; ++sc) {
                    const double phase = 2.0 * M_PI * (9.0 * (block * cpi + row) / 256.0 - 5.0 * sc / native);
                    input[row * fft_length + sc] = std::polar(0.1f, static_cast<float>(phase));
                }
            core.apply_windows(input, range_window, doppler_window, cpi);
            core.execute_range_ifft();
            AlignedVector trace;
            extract_micro_doppler_trace(input.data(), cpi, fft_length, target_bin,
                                       range_window, doppler_window, trace);
            check(trace.size() == cpi, "missing normalized range trace");
            for (const auto& sample : trace)
                check(std::abs(std::abs(sample) - 0.1f) < 1e-5f, "CPI envelope leaked into MD trace");
            md.append_samples(trace.data(), trace.size());
            // The backend's cropped-range path uses the same amplitude scale.
            AlignedVector cropped(cpi * 32), cropped_trace;
            for (size_t row = 0; row < cpi; ++row)
                std::copy_n(input.data() + row * fft_length, 32, cropped.data() + row * 32);
            extract_micro_doppler_trace(cropped.data(), cpi, 32, target_bin,
                                       range_window, doppler_window, cropped_trace);
            for (size_t row = 0; row < cpi; ++row)
                check(std::abs(cropped_trace[row] - trace[row]) < 1e-6f, "range crop changed MD amplitude");
        }
        check_spectrum(md, 9, 0.1f);
    }

    // A 1250-bin range window has a 10000-byte row stride.
    constexpr size_t range_bins = 1250, rows = 4;
    SensingProcessor unaligned_rows({range_bins, range_bins, rows, rows});
    AlignedFloatVector range_window, doppler_window;
    unaligned_rows.init_windows(range_window, doppler_window);
    auto& window_input = unaligned_rows.channel_buffer();
    std::fill(window_input.begin(), window_input.end(), std::complex<float>{1.0f, -1.0f});
    unaligned_rows.apply_windows(window_input, range_window, doppler_window);
    for (size_t row = 0; row < rows; ++row)
        for (size_t bin = 0; bin < range_bins; ++bin) {
            const float expected = range_window[bin] * doppler_window[row];
            check(window_input[row * range_bins + bin] == std::complex<float>{expected, -expected},
                  "1250-bin window applied incorrectly");
        }

    // Resetting MTI after a toggle must not replay its old transient history.
    SensingProcessor reset_core({8, 8, 100, 100});
    reset_core.channel_buffer().assign(800, {1.0f, 0.0f});
    reset_core.apply_mti(true);
    reset_core.channel_buffer().assign(800, {10.0f, 3.0f});
    reset_core.apply_mti(true);
    reset_core.reset_mti();
    reset_core.channel_buffer().assign(800, {10.0f, 3.0f});
    reset_core.apply_mti(true);
    for (const auto& sample : reset_core.channel_buffer())
        check(std::abs(sample) < 1e-6f, "MTI reset created false motion from stationary input");
    std::cout << "PASS: signed STFT tones at -20 dB, ring/warmup/reset, CPI envelope removal, "
                 "128/256 range FFT scale invariance, cropped range, MTI reset\n";
}
