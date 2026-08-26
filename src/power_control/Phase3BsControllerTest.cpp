#include "power_control/Phase3BsController.hpp"

#include <cmath>
#include <complex>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

bool close_to(double actual, double expected, double tolerance) {
    return std::abs(actual - expected) <= tolerance;
}

}  // namespace

int main() {
    try {
        openisac::power_control::Phase3BsConfig config;
        config.enabled = true;
        config.csi_ewma_alpha = 1.0;
        config.csi_min_observations = 1;
        config.update_interval_frames = 1;
        config.channel_gain_floor = 1.0e-6;
        config.normalize_mean_gain = true;
        config.target_mean_gain = 1.0;

        const std::vector<std::complex<float>> channel{
            {1.0e-4F, 0.0F},
            {1.0e-3F, 0.0F},
            {1.0e-1F, 0.0F},
            {2.0e-1F, 0.0F},
        };
        openisac::power_control::Phase3CsiAccumulator accumulator(
            config, channel.size());
        const auto snapshot = accumulator.ingest_channel_estimate(
            channel.data(), channel.size(), 17);
        require(snapshot.has_value(), "CSI snapshot was not emitted");
        require(
            snapshot->raw_minimum_gain < config.channel_gain_floor,
            "raw CSI telemetry was clamped by the optimizer floor");
        require(
            snapshot->raw_maximum_gain > snapshot->raw_minimum_gain,
            "raw CSI extrema lost frequency selectivity");
        require(
            close_to(snapshot->normalized_mean_gain, 1.0, 1.0e-12),
            "normalized CSI mean does not match its target");
        require(
            snapshot->minimum_gain > 0.0,
            "optimizer CSI floor was not applied");
        std::cout << "PowerControlRuntimeUnit passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
