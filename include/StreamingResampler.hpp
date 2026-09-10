#pragma once
#include <algorithm>
#include <cmath>
#include <complex>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>
#include "ClockMath.hpp"
namespace openisac {
using sample_t = std::complex<float>;
// Streaming 32-tap Kaiser-windowed sinc interpolation. Fractional position is
// preserved across calls and ratio updates; timestamps refer to source_position().
inline double sinc(double x) {
    if (std::abs(x) < 1e-12) {
        return 1.0;
    }
    const double pix = 3.14159265358979323846 * x;
    return std::sin(pix) / pix;
}

inline double bessel_i0(double x) {
    double sum = 1.0;
    double term = 1.0;
    const double y = 0.25 * x * x;
    for (int k = 1; k < 30; ++k) {
        term *= y / static_cast<double>(k * k);
        sum += term;
        if (term < sum * 1e-14) {
            break;
        }
    }
    return sum;
}

class StreamingResampler {
public:
    explicit StreamingResampler(double source_step, double sample_rate_ratio)
        : _source_step(source_step)
    {
        _buffer.assign(kCenter, sample_t(0.0f, 0.0f));
        _read_pos = static_cast<double>(kCenter);

        constexpr double beta = 8.0;
        const double i0_beta = bessel_i0(beta);
        const double cutoff = std::min(1.0, std::max(0.0, sample_rate_ratio));
        std::vector<double> tap(kTaps);
        for (size_t phase = 0; phase < kPhases; ++phase) {
            const double frac = static_cast<double>(phase) / static_cast<double>(kPhases);
            double sum = 0.0;
            for (size_t k = 0; k < kTaps; ++k) {
                const double rel = frac + static_cast<double>(kCenter) - static_cast<double>(k);
                const double pos = (2.0 * static_cast<double>(k)) /
                    static_cast<double>(kTaps - 1) - 1.0;
                const double window =
                    bessel_i0(beta * std::sqrt(std::max(0.0, 1.0 - pos * pos))) / i0_beta;
                const double coeff = cutoff * sinc(cutoff * rel) * window;
                tap[k] = coeff;
                sum += coeff;
            }
            const double inv_sum = (std::abs(sum) > 1e-30) ? (1.0 / sum) : 1.0;
            // Each tap coefficient is stored twice (real+imag lanes) to match the
            // interleaved [re,im,re,im,...] layout of `samples`, so filter_aos below
            // is a single elementwise multiply-accumulate with no per-tap unpacking.
            for (size_t k = 0; k < kTaps; ++k) {
                const float v = static_cast<float>(tap[k] * inv_sum);
                _coeffs[phase * kTaps * 2 + 2 * k] = v;
                _coeffs[phase * kTaps * 2 + 2 * k + 1] = v;
            }
        }
    }

    void reset() {
        _buffer.assign(kCenter, sample_t(0.0f, 0.0f));
        _read_pos = static_cast<double>(kCenter);
        _dropped = 0;
    }
    void set_source_step(double step) {
        if (!finite_clock_value(step) || step < 0.9 || step > 1.1)
            throw std::invalid_argument("resampler step outside [0.9, 1.1]");
        _source_step = step;
    }
    double source_position() const {
        return static_cast<double>(_dropped) + _read_pos - kCenter;
    }
    void append(const sample_t* data, size_t count) {
        _buffer.insert(_buffer.end(), data, data + count);
    }

    void produce(std::vector<sample_t>& out, size_t limit = std::numeric_limits<size_t>::max()) {
        out.clear();
        out.reserve(static_cast<size_t>(
            std::max(0.0, static_cast<double>(_buffer.size()) / std::max(_source_step, 1e-12))));
        while (out.size() < limit) {
            auto base = static_cast<size_t>(_read_pos);
            const double frac = _read_pos - static_cast<double>(base);
            size_t phase = static_cast<size_t>(std::floor(frac * static_cast<double>(kPhases) + 0.5));
            if (phase >= kPhases) {
                phase = 0;
                ++base;
            }
            if (base + kRight >= _buffer.size()) {
                break;
            }
            out.push_back(filter_aos(&_buffer[base - kCenter], &_coeffs[phase * kTaps * 2]));
            _read_pos += _source_step;
        }

        const auto base = static_cast<size_t>(_read_pos);
        const size_t drop = base > kCenter ? (base - kCenter) : 0;
        if (drop > 0) {
            _buffer.erase(_buffer.begin(), _buffer.begin() + static_cast<std::ptrdiff_t>(drop));
            _read_pos -= static_cast<double>(drop);
            _dropped += drop;
        }
    }

private:
    static constexpr size_t kTaps = 32;
    static constexpr size_t kPhases = 1024;
    static constexpr size_t kCenter = 15;
    static constexpr size_t kRight = kTaps - kCenter - 1;
    // Width of the local accumulator the dot product reduces into. This is a plain
    // array, not an intrinsic register width: #pragma omp simd auto-vectorizes the
    // inner loop to whatever the target ISA offers (AVX2/AVX-512/NEON/...) under
    // -march=native, so this only needs to divide 2*kTaps evenly, not match a
    // specific instruction set.
    static constexpr size_t kSimdWidth = 8;
    static_assert((2 * kTaps) % kSimdWidth == 0, "kSimdWidth must divide 2*kTaps");

    // `coeffs` points at kTaps pairs of [re,im] where re==im==the tap weight
    // (see the constructor), matching the interleaved layout of `samples` so the
    // multiply-accumulate below is a straight elementwise pass with no per-tap
    // scalar coefficient assembly.
    static sample_t filter_aos(const sample_t* samples, const float* coeffs) {
        const float* sample_f = reinterpret_cast<const float*>(samples);
        alignas(64) float acc[kSimdWidth] = {};
        for (size_t k = 0; k < 2 * kTaps; k += kSimdWidth) {
            #pragma omp simd
            for (size_t lane = 0; lane < kSimdWidth; ++lane) {
                acc[lane] += sample_f[k + lane] * coeffs[k + lane];
            }
        }
        float re = 0.0f, im = 0.0f;
        for (size_t lane = 0; lane < kSimdWidth; lane += 2) {
            re += acc[lane];
            im += acc[lane + 1];
        }
        return sample_t(re, im);
    }

    uint64_t _dropped = 0;
    double _source_step = 1.0;
    double _read_pos = 0.0;
    std::vector<sample_t> _buffer;
    std::vector<float> _coeffs = std::vector<float>(kPhases * kTaps * 2, 0.0f);
};

} // namespace openisac
