#pragma once

#include <cstddef>
#include <map>

namespace radio {

template <typename Request, typename Result, typename Policy>
Request resolved_rf_tune(Request request, const Result& result, Policy manual) {
    // POLICY_NONE is useful for tracking but cannot recover an erased RF LO.
    request.rf_freq_policy = manual;
    request.dsp_freq_policy = manual;
    request.rf_freq = result.actual_rf_freq;
    request.dsp_freq = result.actual_dsp_freq;
    return request;
}

// A bandwidth reinitialization can reset the entire RFIC, including the
// opposite direction, while driver frequency readbacks still reflect cached
// values. Keep successful requests and replay them unconditionally. The owner
// serializes this state with its hardware configuration calls.
template <typename TuneRequest>
class RfStateRestorer {
public:
    void remember_tx_tune(std::size_t channel, const TuneRequest& request) {
        tx_tunes_.insert_or_assign(channel, request);
    }
    void remember_rx_tune(std::size_t channel, const TuneRequest& request) {
        rx_tunes_.insert_or_assign(channel, request);
    }
    void remember_tx_gain(std::size_t channel, double gain) {
        tx_gains_.insert_or_assign(channel, gain);
    }
    void remember_rx_gain(std::size_t channel, double gain) {
        rx_gains_.insert_or_assign(channel, gain);
    }
    bool empty() const {
        return tx_tunes_.empty() && rx_tunes_.empty() &&
            tx_gains_.empty() && rx_gains_.empty();
    }

    template <typename Device>
    void restore(Device& device) const {
        // Tuning may update gain internally, so restore all gains last.
        for (const auto& [channel, request] : tx_tunes_) device.set_tx_freq(request, channel);
        for (const auto& [channel, request] : rx_tunes_) device.set_rx_freq(request, channel);
        for (const auto& [channel, gain] : tx_gains_) device.set_tx_gain(gain, channel);
        for (const auto& [channel, gain] : rx_gains_) device.set_rx_gain(gain, channel);
    }

private:
    std::map<std::size_t, TuneRequest> tx_tunes_, rx_tunes_;
    std::map<std::size_t, double> tx_gains_, rx_gains_;
};

}  // namespace radio
