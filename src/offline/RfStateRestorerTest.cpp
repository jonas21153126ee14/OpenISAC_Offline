#include "RfStateRestorer.hpp"
#include "RadioTypes.hpp"

#include <array>
#include <iostream>
#include <stdexcept>

namespace {
void require(bool value, const char* message) {
    if (!value) throw std::runtime_error(message);
}

// Model the observed failure: a shared RFIC reset loses both directions, but
// software readback caches still claim the old frequency. Tuning also changes
// gain, so a recovery that only rewrites frequency is insufficient.
struct ResettableRadio {
    std::array<double, 4> tx_rf{}, rx_rf{}, tx_dsp{}, rx_dsp{}, tx_gain{}, rx_gain{};
    std::array<double, 4> tx_readback{}, rx_readback{};
    std::size_t writes = 0;
    void reset_bandwidth() {
        tx_rf.fill(2.5e9); rx_rf.fill(2.5e9);
        tx_dsp.fill(0); rx_dsp.fill(0); tx_gain.fill(0); rx_gain.fill(0);
    }
    void set_tx_freq(const radio::TuneRequest& request, std::size_t ch) {
        tx_rf[ch] = request.rf_freq; tx_readback[ch] = request.rf_freq;
        tx_dsp[ch] = request.dsp_freq; tx_gain[ch] = 0; ++writes;
    }
    void set_rx_freq(const radio::TuneRequest& request, std::size_t ch) {
        rx_rf[ch] = request.rf_freq; rx_readback[ch] = request.rf_freq;
        rx_dsp[ch] = request.dsp_freq; rx_gain[ch] = 0; ++writes;
    }
    void set_tx_gain(double gain, std::size_t ch) { tx_gain[ch] = gain; ++writes; }
    void set_rx_gain(double gain, std::size_t ch) { rx_gain[ch] = gain; ++writes; }
};

radio::TuneRequest tune(double rf, double dsp = 0) {
    radio::TuneRequest request(rf);
    request.rf_freq = rf; request.dsp_freq = dsp;
    request.rf_freq_policy = radio::TunePolicy::Manual;
    request.dsp_freq_policy = radio::TunePolicy::Manual;
    return request;
}
}  // namespace

int main() {
    try {
        radio::RfStateRestorer<radio::TuneRequest> saved;
        ResettableRadio device;
        saved.restore(device);
        require(device.writes == 0, "untouched device must not be tuned");

        // BS TX already initialized; starting sensing RX resets the board.
        const auto tx = tune(2.4e9);
        device.set_tx_freq(tx, 0); saved.remember_tx_tune(0, tx);
        device.set_tx_gain(47, 0); saved.remember_tx_gain(0, 47);
        device.reset_bandwidth();
        require(device.tx_readback[0] == 2.4e9 && device.tx_rf[0] == 2.5e9,
            "fault model must demonstrate misleading frequency readback");
        saved.restore(device);
        require(device.tx_rf[0] == 2.4e9 && device.tx_gain[0] == 47,
            "sensing RX initialization lost the existing BS TX configuration");
        require(device.rx_rf[0] == 2.5e9, "unconfigured RX must remain untouched");

        // UE RX followed by uplink TX, and multiple configured channels.
        const auto rx = tune(2.3e9, 12500);
        device.set_rx_freq(rx, 1); saved.remember_rx_tune(1, rx);
        device.set_rx_gain(21, 1); saved.remember_rx_gain(1, 21);
        saved.remember_tx_tune(2, tune(2.6e9, -7500)); saved.remember_tx_gain(2, 33);
        device.reset_bandwidth();
        saved.restore(device);
        require(device.tx_rf[0] == 2.4e9 && device.rx_rf[1] == 2.3e9 && device.tx_rf[2] == 2.6e9,
            "shared-device reset recovery did not cover both directions/channels");
        require(device.rx_dsp[1] == 12500 && device.tx_dsp[2] == -7500,
            "RF/DSP tuning split was lost");
        require(device.tx_gain[0] == 47 && device.rx_gain[1] == 21 && device.tx_gain[2] == 33,
            "gain must be restored after tuning");
        require(device.tx_rf[3] == 2.5e9 && device.rx_rf[3] == 2.5e9,
            "recovery touched an unconfigured channel");

        // Tracking/AGC updates supersede startup settings before the next reset.
        saved.remember_rx_tune(1, tune(2.3e9, 14000)); saved.remember_rx_gain(1, 24);
        device.reset_bandwidth(); saved.restore(device);
        require(device.rx_dsp[1] == 14000 && device.rx_gain[1] == 24,
            "recovery reverted a later tracking/AGC update");

        // Resolve a partial tracking request before retaining it. Keeping
        // POLICY_NONE would skip the RF rewrite after hardware reset.
        auto tracking = tune(0, 15000);
        tracking.rf_freq_policy = radio::TunePolicy::None;
        radio::TuneResult actual;
        actual.actual_rf_freq = 2.3e9;
        actual.actual_dsp_freq = 14999;  // Include hardware coercion.
        const auto resolved = radio::resolved_rf_tune(tracking, actual, radio::TunePolicy::Manual);
        require(resolved.rf_freq_policy == radio::TunePolicy::Manual &&
                resolved.dsp_freq_policy == radio::TunePolicy::Manual &&
                resolved.rf_freq == 2.3e9 && resolved.dsp_freq == 14999,
            "partial tracking request did not retain a complete resolved tune");
        saved.remember_rx_tune(1, resolved);
        device.reset_bandwidth(); saved.restore(device);
        require(device.rx_rf[1] == 2.3e9 && device.rx_dsp[1] == 14999,
            "reset recovery lost the RF frequency from a partial tracking request");
        radio::RfStateRestorer<radio::TuneRequest> other_device;
        const auto writes = device.writes;
        other_device.restore(device);
        require(device.writes == writes, "state leaked between devices");
        std::cout << "RfStateRestorerUnit passed: reset reproduction, stale readback, shared TX/RX, gains, RF/DSP, channels and latest state\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
