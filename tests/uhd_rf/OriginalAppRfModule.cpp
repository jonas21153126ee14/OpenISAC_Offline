// UHD-loadable RFIC model. Runs with unmodified, complete BS/UE executables.
// RX supplies zero IQ solely to exercise startup/receive loops, not a radio link.
#include "RfFaultDevice.hpp"
#include <uhd/utils/static.hpp>
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <fstream>

namespace {
using namespace openisac_rf_test;
using Clock = std::chrono::steady_clock;
struct Audit {
    std::shared_ptr<State> state;
    std::array<Channels, 2> cached_rf{}, cached_dsp{}, rates{};
    std::array<Channels, 2> property_rf{}, property_dsp{};
    bool final_readback = false;
    std::string path;
    Clock::time_point start = Clock::now();
    double time_offset = 0;
    size_t sequence = 0, tx_samples = 0, rx_samples = 0;
    std::mutex mutex;
    explicit Audit(std::shared_ptr<State> s) : state(std::move(s)) {
        const char* dest = std::getenv("OPENISAC_RF_AUDIT");
        if (!dest || !*dest) throw std::runtime_error("OPENISAC_RF_AUDIT is required");
        path = dest;
        for (auto& d : cached_rf) d.fill(default_rf);
        for (auto& d : rates) d.fill(30.72e6);
    }
    double now() {
        std::lock_guard<std::mutex> lock(mutex);
        return std::chrono::duration<double>(Clock::now() - start).count() + time_offset;
    }
    void set_time(double value) {
        std::lock_guard<std::mutex> lock(mutex);
        time_offset = value - std::chrono::duration<double>(Clock::now() - start).count();
    }
    void record(const char* event, size_t direction = TX, size_t ch = 0,
                double value = 0, size_t samples = 0) {
        std::scoped_lock lock(mutex, state->mutex);
        const std::string kind(event);
        if (kind == "rf_write") cached_rf[direction][ch] = value;
        if (kind == "dsp_write") cached_dsp[direction][ch] = value;
        if (kind == "rate_write") rates[direction][ch] = value;
        if (kind == "tx_send") tx_samples += samples;
        if (kind == "rx_recv") rx_samples += samples;
        std::ofstream out(path, std::ios::app);
        if (!out) throw std::runtime_error("Cannot write RF audit file");
        out << std::setprecision(17) << "{\"seq\":" << ++sequence
            << ",\"event\":\"" << event << "\",\"direction\":" << direction
            << ",\"channel\":" << ch << ",\"value\":" << value
            << ",\"resets\":" << state->resets
            << ",\"reset_enabled\":" << (state->reset_enabled ? "true" : "false")
            << ",\"rate_reset_enabled\":" << (state->rate_reset_enabled ? "true" : "false")
            << ",\"tune_resets_gain\":" << (state->tune_resets_gain ? "true" : "false")
            << ",\"tx_samples\":" << tx_samples << ",\"rx_samples\":" << rx_samples;
        for (size_t d = 0; d < 2; ++d) {
            const std::string prefix = d == TX ? "tx_" : "rx_";
            for (const auto& item : std::vector<std::pair<std::string, const Channels*>>{
                    {"rf", &state->rf[d]}, {"dsp", &state->dsp[d]},
                    {"gain", &state->gain[d]}, {"cached_rf", &cached_rf[d]},
                    {"cached_dsp", &cached_dsp[d]}}) {
                out << ",\"" << prefix << item.first << "\":[";
                for (size_t c = 0; c < 4; ++c) { if (c) out << ','; out << (*item.second)[c]; }
                out << ']';
            }
            if (final_readback) {
                for (const auto& item : std::vector<std::pair<std::string, const Channels*>>{
                        {"property_rf", &property_rf[d]}, {"property_dsp", &property_dsp[d]}}) {
                    out << ",\"" << prefix << item.first << "\":[";
                    for (size_t c = 0; c < 4; ++c) { if (c) out << ','; out << (*item.second)[c]; }
                    out << ']';
                }
            }
        }
        out << "}\n";
    }
};

class AuditTx : public TestTxStream {
public:
    AuditTx(std::shared_ptr<Audit> audit, size_t ch) : a(std::move(audit)), channel(ch) {}
    size_t send(const buffs_type&, size_t n, const uhd::tx_metadata_t&, double) override {
        a->record("tx_send", TX, channel, 0, n);
        std::this_thread::sleep_for(std::chrono::microseconds(100));
        return n;
    }
    bool recv_async_msg(uhd::async_metadata_t&, double timeout) override {
        std::this_thread::sleep_for(std::chrono::duration<double>(std::min(timeout, 0.02)));
        return false;
    }
private:
    std::shared_ptr<Audit> a;
    size_t channel;
};
class AuditRx : public TestRxStream {
public:
    AuditRx(std::shared_ptr<Audit> audit, size_t ch) : a(std::move(audit)), channel(ch) {}
    size_t recv(const buffs_type& buffers, size_t requested, uhd::rx_metadata_t& md,
                double, bool) override {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        std::lock_guard<std::mutex> lock(mutex);
        if (!streaming) { md.error_code = uhd::rx_metadata_t::ERROR_CODE_TIMEOUT; return 0; }
        const size_t n = std::min<size_t>(requested, 1024);
        std::fill_n(static_cast<std::complex<float>*>(buffers[0]), n, std::complex<float>{});
        md = uhd::rx_metadata_t();
        md.has_time_spec = true;
        double rate;
        { std::lock_guard<std::mutex> guard(a->mutex); rate = a->rates[RX][channel]; }
        md.time_spec = uhd::time_spec_t(origin + double(index) / rate);
        index += n;
        a->record("rx_recv", RX, channel, 0, n);
        return n;
    }
    void issue_stream_cmd(const uhd::stream_cmd_t& cmd) override {
        std::lock_guard<std::mutex> lock(mutex);
        streaming = cmd.stream_mode != uhd::stream_cmd_t::STREAM_MODE_STOP_CONTINUOUS;
        origin = cmd.stream_now ? a->now() : cmd.time_spec.get_real_secs();
        index = 0;
        a->record(streaming ? "rx_start" : "rx_stop", RX, channel, origin);
    }
private:
    std::shared_ptr<Audit> a;
    size_t channel, index = 0;
    double origin = 0;
    bool streaming = false;
    std::mutex mutex;
};
class AuditedDevice : public ResetDevice {
public:
    explicit AuditedDevice(const uhd::device_addr_t& args) : ResetDevice(args), audit(std::make_shared<Audit>(state)) {
        const char* mode = std::getenv("OPENISAC_RF_RESET_MODE");
        state->reset_enabled = !mode || std::string(mode) != "none";
        state->rate_reset_enabled = mode && std::string(mode) == "all";
        state->tune_resets_gain = state->reset_enabled;
        const std::string mb = "/mboards/0/";
        _tree->access<uhd::time_spec_t>(mb + "time/now")
            .set_publisher([a = audit] { return uhd::time_spec_t(a->now()); })
            .add_coerced_subscriber([a = audit](const uhd::time_spec_t& t) { a->set_time(t.get_real_secs()); });
        for (size_t d = 0; d < 2; ++d) {
            const std::string dir = d == TX ? "tx" : "rx";
            for (size_t ch = 0; ch < 4; ++ch) {
                const std::string board = ch < 2 ? "A" : "B";
                const std::string fe = mb + "dboards/" + board + "/" + dir
                    + "_frontends/" + std::to_string(ch % 2) + "/";
                const std::string dsp = mb + dir + "_dsps/" + std::to_string(ch) + "/";
                for (const auto& entry : std::vector<std::pair<std::string, std::string>>{
                        {fe + "freq/value", "rf_write"}, {fe + "bandwidth/value", "bandwidth_write"},
                        {fe + "gains/all/value", "gain_write"}, {dsp + "freq/value", "dsp_write"},
                        {dsp + "rate/value", "rate_write"}}) {
                    _tree->access<double>(entry.first).add_coerced_subscriber(
                        [a = audit, d, ch, event = entry.second](double value) {
                            a->record(event.c_str(), d, ch, value);
                        });
                }
            }
        }
        audit->record("device_created");
    }
    ~AuditedDevice() override {
        // Read the actual UHD property tree after the application's complete
        // lifecycle; keep these readbacks separate from the model's RF state.
        for (size_t d = 0; d < 2; ++d) {
            const std::string dir = d == TX ? "tx" : "rx";
            for (size_t ch = 0; ch < 4; ++ch) {
                const std::string board = ch < 2 ? "A" : "B";
                const std::string fe = "/mboards/0/dboards/" + board + "/" + dir
                    + "_frontends/" + std::to_string(ch % 2) + "/";
                const std::string dsp = "/mboards/0/" + dir + "_dsps/" + std::to_string(ch) + "/";
                audit->property_rf[d][ch] = _tree->access<double>(fe + "freq/value").get();
                audit->property_dsp[d][ch] = _tree->access<double>(dsp + "freq/value").get();
            }
        }
        audit->final_readback = true;
        audit->record("final_readback");
        audit->record("device_destroyed");
    }
    uhd::tx_streamer::sptr get_tx_stream(const uhd::stream_args_t& args) override {
        const size_t ch = args.channels.empty() ? 0 : args.channels[0];
        audit->record("tx_stream_created", TX, ch);
        return std::make_shared<AuditTx>(audit, ch);
    }
    uhd::rx_streamer::sptr get_rx_stream(const uhd::stream_args_t& args) override {
        const size_t ch = args.channels.empty() ? 0 : args.channels[0];
        audit->record("rx_stream_created", RX, ch);
        return std::make_shared<AuditRx>(audit, ch);
    }
private:
    std::shared_ptr<Audit> audit;
};
UHD_STATIC_BLOCK(register_openisac_rf_audit) {
    uhd::device::register_device(
        [](const uhd::device_addr_t& hint) {
            if (hint.has_key("type") && hint["type"] == "openisac_rf_test"
                && hint.has_key("serial")) return uhd::device_addrs_t{hint};
            return uhd::device_addrs_t{};
        },
        [](const uhd::device_addr_t& args) { return std::make_shared<AuditedDevice>(args); },
        uhd::device::USRP);
}
}
