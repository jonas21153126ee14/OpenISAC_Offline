#include "OFDMCore.hpp"
#include "offline/NpyWriter.hpp"

#include <cmath>
#include <complex>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <vector>

int main(int argc, char** argv) {
    try {
        if (argc != 2) {
            throw std::invalid_argument("usage: SensingRdFixture <new-output-directory>");
        }
        const std::filesystem::path output(argv[1]);
        if (!std::filesystem::create_directory(output)) {
            throw std::runtime_error("fixture output directory already exists");
        }

        constexpr std::size_t fft_size = 8;
        constexpr std::size_t symbol_count = 8;
        constexpr std::size_t range_fft_size = 16;
        constexpr std::size_t doppler_fft_size = 8;
        SensingProcessor processor({
            fft_size,
            range_fft_size,
            doppler_fft_size,
            symbol_count,
        });

        std::vector<AlignedVector> tx(symbol_count, AlignedVector(fft_size));
        std::vector<AlignedVector> rx(symbol_count, AlignedVector(fft_size));
        std::vector<std::complex<float>> tx_flat;
        std::vector<std::complex<float>> rx_flat;
        tx_flat.reserve(symbol_count * fft_size);
        rx_flat.reserve(symbol_count * fft_size);
        for (std::size_t row = 0; row < symbol_count; ++row) {
            for (std::size_t bin = 0; bin < fft_size; ++bin) {
                const float tx_phase = static_cast<float>(
                    0.5 * M_PI * static_cast<double>((row + 3U * bin) & 3U));
                const float tx_amplitude =
                    0.45f + 0.13f * static_cast<float>((row + bin) % 5U);
                const std::complex<float> tx_value =
                    std::polar(tx_amplitude, tx_phase);
                const float channel_phase = static_cast<float>(
                    2.0 * M_PI *
                    (2.0 * static_cast<double>(bin) / fft_size +
                     1.0 * static_cast<double>(row) / symbol_count));
                const std::complex<float> channel =
                    std::polar(0.75f + 0.01f * static_cast<float>(bin), channel_phase);
                tx[row][bin] = tx_value;
                rx[row][bin] = tx_value * channel;
                tx_flat.push_back(tx[row][bin]);
                rx_flat.push_back(rx[row][bin]);
            }
        }

        processor.copy_symbols_to_buffer(rx, symbol_count);
        processor.channel_estimate_with_shift(tx, symbol_count);
        const AlignedVector pre_mti = processor.channel_buffer();

        AlignedFloatVector range_window;
        AlignedFloatVector doppler_window;
        processor.init_windows(range_window, doppler_window);
        processor.apply_windows(
            processor.channel_buffer(),
            range_window,
            doppler_window,
            symbol_count);
        processor.execute_range_ifft();
        processor.execute_doppler_fft();

        openisac::offline::NpyWriter::write_complex64_grid_symbol_major(
            output / "tx_symbol_grid.npy",
            tx_flat.data(),
            symbol_count,
            fft_size);
        openisac::offline::NpyWriter::write_complex64_grid_symbol_major(
            output / "rx_symbol_grid.npy",
            rx_flat.data(),
            symbol_count,
            fft_size);
        openisac::offline::NpyWriter::write_complex64(
            output / "sensing_channel_pre_mti.npy",
            pre_mti.data(),
            pre_mti.size(),
            {symbol_count, range_fft_size});
        openisac::offline::NpyWriter::write_complex64(
            output / "runtime_rd_complex.npy",
            processor.channel_buffer().data(),
            processor.channel_buffer().size(),
            {doppler_fft_size, range_fft_size});
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
