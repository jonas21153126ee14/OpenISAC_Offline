// Real libuhd + unmodified production UhdBackend.cpp, with a registered test
// device below multi_usrp. This models RFIC resets; it is NOT an N310 FPGA,
// RFNoC/MPM, network, PLL, or analog RF emulator. See README.md for the boundary.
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

// Satisfy the other factory branch without opening shared memory. Every test
// selects backend=uhd; accidentally using the channel simulator must fail.
namespace radio {
IDevicePtr make_sim_device(const DeviceConfig&) {
    throw std::runtime_error("RF integration must execute the UHD backend");
}
}

#include "RfFaultDevice.hpp"
namespace {
using namespace openisac_rf_test;
struct Fixture {
    radio::DeviceConfig cfg;
    radio::IDevicePtr dev;
    std::shared_ptr<State> state;
    explicit Fixture(const std::string& id) {
        cfg.device_args = "type=openisac_rf_test,serial=" + id;
        cfg.clock_source = cfg.time_source = "internal";
        dev = radio::make_device(cfg);
        state = states.at(id);
    }
    void check(size_t d, size_t ch, double rf, double dsp, double gain) const {
        std::lock_guard<std::mutex> lock(state->mutex);
        const std::string label = std::string(d == TX ? "TX" : "RX") + std::to_string(ch);
        near(state->rf[d][ch], rf, label + " RF");
        near(state->dsp[d][ch], dsp, label + " DSP");
        near(state->gain[d][ch], gain, label + " gain");
    }
};
radio::TuneRequest manual(double rf, double dsp, bool tx) {
    radio::TuneRequest req(rf + (tx ? dsp : -dsp));
    req.rf_freq = rf; req.dsp_freq = dsp;
    req.rf_freq_policy = req.dsp_freq_policy = radio::TunePolicy::Manual;
    return req;
}
void tx_init(Fixture& f, size_t ch = 0, double hz = 2.4e9) {
    f.dev->set_tx_rate(30.72e6);
    f.dev->set_tx_bandwidth(20e6, ch);
    f.dev->set_tx_freq(radio::TuneRequest(hz), ch);
    f.dev->set_tx_gain(47, ch);
    radio::StreamArgs args; args.channels = {ch};
    require(f.dev->get_tx_stream(args)->num_channels() == 1, "TX streamer creation");
}
void rx_init(Fixture& f, size_t ch = 0, double hz = 2.4e9) {
    f.dev->set_rx_rate(30.72e6);
    f.dev->set_rx_bandwidth(20e6, ch);
    f.dev->set_rx_freq(radio::TuneRequest(hz), ch);
    f.dev->set_rx_gain(21, ch);
    near(f.dev->get_rx_gain(ch), 21, "RX gain backend readback");
    radio::StreamArgs args; args.channels = {ch};
    require(f.dev->get_rx_stream(args)->num_channels() == 1, "RX streamer creation");
}
void set_pair(Fixture& f) {
    f.dev->set_tx_freq(radio::TuneRequest(2.4e9), 0); f.dev->set_tx_gain(47, 0);
    f.dev->set_rx_freq(radio::TuneRequest(2.3e9), 0); f.dev->set_rx_gain(21, 0);
}
}

int main() {
    uhd::device::register_device(
        [](const uhd::device_addr_t& hint) {
            if (hint.has_key("type") && hint["type"] == "openisac_rf_test"
                && hint.has_key("serial")) return uhd::device_addrs_t{hint};
            return uhd::device_addrs_t{};
        },
        [](const uhd::device_addr_t& addr) { return std::make_shared<ResetDevice>(addr); },
        uhd::device::USRP);
    using Case = std::pair<std::string, std::function<void()>>;
    std::vector<Case> cases;
    cases.emplace_back("fault_model_stale_readback", [] {
        auto direct = uhd::usrp::multi_usrp::make("type=openisac_rf_test,serial=oracle");
        direct->set_tx_freq(2.4e9, 0); direct->set_tx_gain(47, 0);
        direct->set_rx_bandwidth(20e6, 0);
        near(direct->get_tx_freq(0), 2.4e9, "stale UHD readback");
        near(states.at("oracle")->rf[TX][0], default_rf, "independent RF truth");
        std::cout << "EVIDENCE requested_hz=2400000000 cached_hz=" << std::fixed
            << std::setprecision(0) << direct->get_tx_freq(0)
            << " reset_rf_hz=" << states.at("oracle")->rf[TX][0] << '\n';
    });
    cases.emplace_back("bs_tx_then_sensing_rx", [] {
        Fixture f("bs_sensing"); tx_init(f); rx_init(f);
        f.check(TX, 0, 2.4e9, 0, 47); f.check(RX, 0, 2.4e9, 0, 21);
        require(f.state->tx_streams == 1 && f.state->rx_streams == 1, "both streamers");
    });
    cases.emplace_back("ue_rx_then_uplink_tx", [] {
        Fixture f("ue_uplink"); rx_init(f); tx_init(f, 0, 2.3e9);
        f.check(RX, 0, 2.4e9, 0, 21); f.check(TX, 0, 2.3e9, 0, 47);
    });
    for (const std::string trigger : {"tx_rate", "rx_rate", "tx_bandwidth", "rx_bandwidth"}) {
        cases.emplace_back("reset_" + trigger, [trigger] {
            Fixture f(trigger); set_pair(f);
            if (trigger == "tx_rate") f.dev->set_tx_rate(61.44e6);
            if (trigger == "rx_rate") f.dev->set_rx_rate(61.44e6);
            if (trigger == "tx_bandwidth") f.dev->set_tx_bandwidth(40e6, 0);
            if (trigger == "rx_bandwidth") f.dev->set_rx_bandwidth(40e6, 0);
            require(f.state->resets > 0, "fault was not injected");
            f.check(TX, 0, 2.4e9, 0, 47); f.check(RX, 0, 2.3e9, 0, 21);
        });
    }
    cases.emplace_back("legacy_freq_gain_before_bandwidth", [] {
        Fixture f("legacy_order"); set_pair(f);
        f.dev->set_tx_bandwidth(40e6, 0); f.dev->set_rx_bandwidth(40e6, 0);
        f.check(TX, 0, 2.4e9, 0, 47); f.check(RX, 0, 2.3e9, 0, 21);
    });
    cases.emplace_back("four_channels_two_rfic", [] {
        Fixture f("four_channels");
        for (size_t ch = 0; ch < 4; ++ch) {
            const double hz = ch < 2 ? 2.4e9 : 2.6e9;
            tx_init(f, ch, hz); rx_init(f, ch, hz);
        }
        for (size_t ch = 0; ch < 4; ++ch) {
            f.check(TX, ch, ch < 2 ? 2.4e9 : 2.6e9, 0, 47);
            f.check(RX, ch, ch < 2 ? 2.4e9 : 2.6e9, 0, 21);
        }
    });
    cases.emplace_back("tracking_partial_policy_and_coercion", [] {
        Fixture f("tracking"); set_pair(f);
        auto req = manual(2.3e9, 14999.4, false);
        req.rf_freq_policy = radio::TunePolicy::None;
        f.dev->set_rx_freq(req, 0); f.dev->set_rx_gain(24.2, 0);
        f.dev->set_tx_freq(manual(2.4e9 + 0.2, -7500.4, true), 0);
        f.dev->set_tx_gain(33.2, 0);
        f.dev->set_rx_bandwidth(30e6, 0);
        f.check(RX, 0, 2.3e9, 14999, 24); f.check(TX, 0, 2.4e9, -7500, 33);
    });
    cases.emplace_back("device_registry_and_isolation", [] {
        Fixture a("device_a"), b("device_b"); set_pair(a);
        tx_init(b, 0, 2.7e9);
        auto reused = radio::make_device(a.cfg);
        require(reused.get() == a.dev.get(), "shared device registry identity");
        reused->set_rx_bandwidth(40e6, 0);
        a.check(TX, 0, 2.4e9, 0, 47); b.check(TX, 0, 2.7e9, 0, 47);
        auto conflict = a.cfg; conflict.clock_source = "external";
        bool rejected = false;
        try { radio::make_device(conflict); } catch (const std::runtime_error&) { rejected = true; }
        require(rejected, "clock conflict was silently accepted");
    });
    cases.emplace_back("unconfigured_channels_untouched", [] {
        Fixture f("untouched"); f.dev->set_rx_bandwidth(20e6, 0);
        require(f.state->rf_writes == 0 && f.state->gain_writes == 0, "empty restore wrote state");
        tx_init(f); f.dev->set_rx_bandwidth(30e6, 0);
        f.check(RX, 0, default_rf, 0, 0); f.check(TX, 2, default_rf, 0, 0);
    });
    cases.emplace_back("restore_failure_propagates", [] {
        Fixture f("restore_failure"); set_pair(f); f.state->fail_next_tune = true;
        bool rejected = false;
        try { f.dev->set_rx_bandwidth(30e6, 0); }
        catch (const std::exception& e) {
            rejected = std::string(e.what()).find("INJECTED_TUNE_FAILURE") != std::string::npos;
        }
        require(rejected, "restore failure was hidden");
        f.dev->set_rx_bandwidth(30e6, 0);
        f.check(TX, 0, 2.4e9, 0, 47); f.check(RX, 0, 2.3e9, 0, 21);
    });
    cases.emplace_back("seeded_reconfiguration_200_cycles", [] {
        Fixture f("seeded"); std::mt19937 rng(310);
        for (size_t i = 0; i < 200; ++i) {
            const double tx = 2.4e9 + double(rng() % 1000000);
            const double rx = 2.3e9 + double(rng() % 1000000);
            const double td = int(rng() % 20001) - 10000;
            const double rd = int(rng() % 20001) - 10000;
            const double tg = 10 + rng() % 40, rg = 10 + rng() % 40;
            f.dev->set_tx_freq(manual(tx, td, true), 0); f.dev->set_tx_gain(tg, 0);
            f.dev->set_rx_freq(manual(rx, rd, false), 0); f.dev->set_rx_gain(rg, 0);
            switch (rng() % 4) {
                case 0: f.dev->set_tx_rate(30.72e6); break;
                case 1: f.dev->set_rx_rate(30.72e6); break;
                case 2: f.dev->set_tx_bandwidth(20e6, 0); break;
                default: f.dev->set_rx_bandwidth(20e6, 0); break;
            }
            f.check(TX, 0, tx, td, tg); f.check(RX, 0, rx, rd, rg);
        }
    });
    cases.emplace_back("concurrent_tracking_and_reset", [] {
        Fixture f("concurrent"); set_pair(f);
        std::exception_ptr error; std::mutex error_mutex;
        auto guarded = [&](std::function<void()> action) {
            try { action(); } catch (...) {
                std::lock_guard<std::mutex> lock(error_mutex); error = std::current_exception();
            }
        };
        std::thread tracking([&] { guarded([&] {
            for (int i = 0; i < 100; ++i) {
                f.dev->set_rx_freq(manual(2.3e9, 12000 + i, false), 0);
                f.dev->set_rx_gain(24, 0);
            }
        }); });
        std::thread resets([&] { guarded([&] {
            for (int i = 0; i < 100; ++i) f.dev->set_tx_bandwidth(20e6, 0);
        }); });
        tracking.join(); resets.join(); if (error) std::rethrow_exception(error);
        f.dev->set_rx_bandwidth(20e6, 0);
        f.check(RX, 0, 2.3e9, 12099, 24); f.check(TX, 0, 2.4e9, 0, 47);
    });
    size_t failed = 0;
    for (const auto& [name, run] : cases) {
        try { run(); std::cout << "CASE " << name << " PASS\n"; }
        catch (const std::exception& e) {
            ++failed; std::cout << "CASE " << name << " FAIL " << e.what() << '\n';
        }
    }
    std::cout << "SUMMARY total=" << cases.size() << " passed=" << cases.size() - failed
        << " failed=" << failed << '\n';
    return failed == 0 ? 0 : 1;
}
