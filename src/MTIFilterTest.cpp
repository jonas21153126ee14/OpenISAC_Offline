#include "OFDMCore.hpp"
#include <cmath>
#include <iostream>
#include <stdexcept>

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int main() {
    constexpr size_t bins = 8, used = 4, rows = 8192, block = 128;
    MTIFilter filter(bins);
    AlignedVector clutter(block * bins, {7.0f, -3.0f});
    filter.apply(clutter, used, block);
    for (size_t row = 0; row < block; ++row) {
        for (size_t col = 0; col < used; ++col)
            check(std::abs(clutter[row * bins + col]) < 1e-6f,
                  "static startup clutter became a moving target");
        check(clutter[row * bins + used] == std::complex<float>(7, -3),
              "MTI touched FFT padding");
    }
    filter.reset();
    clutter.assign(block * bins, {-2.0f, 5.0f});
    filter.apply(clutter, used, block);
    check(std::abs(clutter[0]) < 1e-6f, "reset retained an old clutter reference");

    AlignedVector tone(rows * bins);
    for (size_t row = 0; row < rows; ++row)
        for (size_t col = 0; col < bins; ++col)
            tone[row * bins + col] = std::complex<float>(7, -3) +
                std::polar(0.25f, 0.2f * static_cast<float>(row) + 0.1f * col);
    auto whole = tone;
    MTIFilter continuous(bins), chunked(bins);
    continuous.apply(whole, used, rows);
    double energy = 0, maximum_chunk_error = 0;
    for (size_t start = 0; start < rows; start += block) {
        AlignedVector part(tone.begin() + start * bins, tone.begin() + (start + block) * bins);
        chunked.apply(part, used, block);
        for (size_t row = 0; row < block; ++row)
            for (size_t col = 0; col < used; ++col) {
                const size_t index = (start + row) * bins + col;
                maximum_chunk_error = std::max(maximum_chunk_error,
                    static_cast<double>(std::abs(part[row * bins + col] - whole[index])));
                if (start + row >= rows / 2) energy += std::norm(whole[index]);
            }
    }
    const double rms = std::sqrt(energy / (rows / 2 * used));
    check(maximum_chunk_error < 1e-5, "MTI depends on batch boundaries");
    // At omega=0.2, the recorded SOS coefficients give |H|=0.87041107.
    check(std::abs(rms - 0.25 * 0.87041107) < 0.0005,
          "moving target differs from the filter transfer function");
    std::cout << "PASS: static startup/reset, moving target RMS=" << rms
              << ", chunk error=" << maximum_chunk_error << '\n';
}
