#pragma once
// Shared RFIC fault model for backend tests and real executable startup tests.
#include "RadioBackend.hpp"
#include <uhd/device.hpp>
#include <uhd/property_tree.hpp>
#include <uhd/types/metadata.hpp>
#include <uhd/types/ranges.hpp>
#include <uhd/usrp/multi_usrp.hpp>
#include <uhd/usrp/subdev_spec.hpp>
#include <array>
#include <cmath>
#include <functional>
#include <iomanip>
#include <iostream>
#include <map>
#include <mutex>
#include <random>
#include <stdexcept>
#include <thread>

namespace openisac_rf_test {
constexpr double default_rf = 2.5e9;
constexpr size_t TX = 0, RX = 1;
using Channels = std::array<double, 4>;
void require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}
void near(double actual, double expected, const std::string& label) {
    if (!std::isfinite(actual) || !std::isfinite(expected) || std::abs(actual - expected) > 0.01) {
        throw std::runtime_error(label + ": actual=" + std::to_string(actual)
            + " expected=" + std::to_string(expected));
    }
}
struct State {
    std::array<Channels, 2> rf{}, dsp{}, gain{};
    size_t resets = 0, rf_writes = 0, gain_writes = 0, tx_streams = 0, rx_streams = 0;
    bool fail_next_tune = false;
    bool reset_enabled = true, rate_reset_enabled = true, tune_resets_gain = true;
    std::mutex mutex;
    State() { for (auto& direction : rf) direction.fill(default_rf); }
    void reset(size_t board, bool rate_change = false) {
        std::lock_guard<std::mutex> lock(mutex);
        if (!reset_enabled || (rate_change && !rate_reset_enabled)) return;
        ++resets;
        for (size_t d = 0; d < 2; ++d) {
            for (size_t ch = board * 2; ch < board * 2 + 2; ++ch) {
                rf[d][ch] = default_rf;
                gain[d][ch] = 0;
            }
        }
        // RFIC reset does not erase the FPGA DSP frequency or host caches.
    }
};
std::map<std::string, std::shared_ptr<State>> states;

class TestTxStream : public uhd::tx_streamer {
public:
    size_t get_num_channels() const override { return 1; }
    size_t get_max_num_samps() const override { return 1024; }
    size_t send(const buffs_type&, size_t n, const uhd::tx_metadata_t&, double) override {
        return n;
    }
    bool recv_async_msg(uhd::async_metadata_t&, double) override { return false; }
    void post_output_action(const std::shared_ptr<uhd::rfnoc::action_info>&, size_t) override {}
};
class TestRxStream : public uhd::rx_streamer {
public:
    size_t get_num_channels() const override { return 1; }
    size_t get_max_num_samps() const override { return 1024; }
    size_t recv(const buffs_type&, size_t, uhd::rx_metadata_t& md, double, bool) override {
        md.error_code = uhd::rx_metadata_t::ERROR_CODE_TIMEOUT;
        return 0;
    }
    void issue_stream_cmd(const uhd::stream_cmd_t&) override {}
    void post_input_action(const std::shared_ptr<uhd::rfnoc::action_info>&, size_t) override {}
};

class ResetDevice : public uhd::device {
public:
    explicit ResetDevice(const uhd::device_addr_t& args)
        : state(std::make_shared<State>()) {
        states.emplace(args["serial"], state);
        _type = USRP;
        _tree = uhd::property_tree::make();
        _tree->create<std::string>("/name").set("OpenISAC RF reset fault model");
        const std::string mb = "/mboards/0/";
        _tree->create<std::string>(mb + "name").set("RF reset model");
        _tree->create<double>(mb + "tick_rate").set(122.88e6);
        _tree->create<uhd::time_spec_t>(mb + "time/now").set(uhd::time_spec_t(0.0));
        _tree->create<uhd::time_spec_t>(mb + "time/pps").set(uhd::time_spec_t(0.0));
        for (const auto& source : {"clock_source", "time_source"}) {
            _tree->create<std::string>(mb + source + "/value").set("internal");
            _tree->create<std::vector<std::string>>(mb + source + "/options")
                .set({"internal", "external"});
        }
        for (size_t d = 0; d < 2; ++d) {
            const std::string dir = d == TX ? "tx" : "rx";
            _tree->create<uhd::usrp::subdev_spec_t>(mb + dir + "_subdev_spec")
                .set(uhd::usrp::subdev_spec_t("A:0 A:1 B:0 B:1"));
            for (const auto& board : {"A", "B"}) {
                // A property at this path creates the empty gain-group branch.
                _tree->create<int>(mb + dir + "_codecs/" + board + "/gains").set(0);
            }
            for (size_t ch = 0; ch < 4; ++ch) {
                const std::string board = ch < 2 ? "A" : "B";
                const std::string fe = mb + "dboards/" + board + "/" + dir
                    + "_frontends/" + std::to_string(ch % 2) + "/";
                const std::string dsp = mb + dir + "_dsps/" + std::to_string(ch) + "/";
                _tree->create<std::string>(fe + "name").set("Resettable RFIC");
                _tree->create<double>(fe + "freq/value").set(default_rf)
                    .set_coercer([s = state, d, ch](double hz) {
                        std::lock_guard<std::mutex> lock(s->mutex);
                        if (s->fail_next_tune) {
                            s->fail_next_tune = false;
                            throw std::runtime_error("INJECTED_TUNE_FAILURE");
                        }
                        const double coerced = std::round(hz); // 1 Hz resolution
                        ++s->rf_writes;
                        // Two channels share each direction's LO on one RFIC.
                        for (size_t peer = (ch / 2) * 2; peer < (ch / 2) * 2 + 2; ++peer) {
                            s->rf[d][peer] = coerced;
                        }
                        // Stress the required frequency-before-gain recovery order.
                        if (s->tune_resets_gain) s->gain[d][ch] = 0;
                        return coerced;
                    });
                _tree->create<uhd::meta_range_t>(fe + "freq/range")
                    .set(uhd::meta_range_t(10e6, 6e9, 1));
                _tree->create<double>(fe + "bandwidth/value").set(20e6)
                    .add_coerced_subscriber([s = state, ch](double) { s->reset(ch / 2); });
                _tree->create<uhd::meta_range_t>(fe + "bandwidth/range")
                    .set(uhd::meta_range_t(1e6, 100e6));
                _tree->create<double>(fe + "gains/all/value").set(0)
                    .set_coercer([s = state, d, ch](double gain) {
                        std::lock_guard<std::mutex> lock(s->mutex);
                        ++s->gain_writes;
                        return s->gain[d][ch] = std::round(gain * 2) / 2;
                    });
                _tree->create<uhd::meta_range_t>(fe + "gains/all/range")
                    .set(uhd::meta_range_t(0, 60, 0.5));
                _tree->create<std::string>(fe + "antenna/value").set("RX2");
                _tree->create<std::vector<std::string>>(fe + "antenna/options")
                    .set({"RX2", "TX/RX"});
                _tree->create<double>(dsp + "rate/value").set(30.72e6)
                    .add_coerced_subscriber([s = state](double) {
                        // Conservative master-clock reinitialization stress case:
                        // every rate write resets both RFICs, even unchanged rates.
                        s->reset(0, true); s->reset(1, true);
                    });
                _tree->create<uhd::meta_range_t>(dsp + "rate/range")
                    .set(uhd::meta_range_t(1e6, 61.44e6));
                _tree->create<double>(dsp + "freq/value").set(0)
                    .set_coercer([s = state, d, ch](double hz) {
                        std::lock_guard<std::mutex> lock(s->mutex);
                        return s->dsp[d][ch] = std::round(hz);
                    });
                _tree->create<uhd::meta_range_t>(dsp + "freq/range")
                    .set(uhd::meta_range_t(-30.72e6, 30.72e6, 1));
            }
        }
    }
    uhd::rx_streamer::sptr get_rx_stream(const uhd::stream_args_t&) override {
        ++state->rx_streams;
        return std::make_shared<TestRxStream>();
    }
    uhd::tx_streamer::sptr get_tx_stream(const uhd::stream_args_t&) override {
        ++state->tx_streams;
        return std::make_shared<TestTxStream>();
    }
    bool recv_async_msg(uhd::async_metadata_t&, double) override { return false; }
    std::shared_ptr<State> state;
};

} // namespace openisac_rf_test
