#include "ClockTrackingRxStream.hpp"
#include "IndependentClockModel.hpp"
#include <iostream>
#include <stdexcept>
using namespace openisac;
void require(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }
constexpr double tau = 6.2831853071795864769;
class ToneSource : public radio::IRxStream {
public:
    double fs = 30720000.0, frequency = 0.0;
    uint64_t index = 0;
    size_t packet = 4093;
    uint64_t end = std::numeric_limits<uint64_t>::max();
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return packet; }
    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        const bool timed = cmd.mode == radio::StreamMode::NumSampsAndDone;
        index = timed ? cmd.time_spec.to_ticks(fs) - radio::TimeSpec(23.25).to_ticks(fs) : 0;
        end = timed ? index + cmd.num_samps : std::numeric_limits<uint64_t>::max();
    }
    size_t recv(radio::sample_t* out, size_t n, radio::RxMetadata& md,
                double, bool) override {
        n = std::min(n, packet);
        n = std::min<uint64_t>(n, end - index);
        md.reset(); md.has_time_spec = true;
        md.time_spec = radio::TimeSpec(23.25 + index / fs);
        for (size_t i = 0; i < n; ++i, ++index)
            out[i] = std::polar(1.0f, static_cast<float>(std::remainder(tau * frequency * index / fs, tau)));
        return n;
    }
};

void test_timed_tone(double ppm) {
    auto source = std::make_shared<ToneSource>();
    source->frequency = 5000.0;
    ClockTrackingRxStream stream(source, source->fs);
    stream.set_cfo(source->frequency);
    stream.set_sro(ppm);
    constexpr size_t dl_samples = 30019;
    std::vector<radio::sample_t> out(1777);
    for (const int64_t start : {0, 100000}) {
        radio::StreamCmd cmd(radio::StreamMode::NumSampsAndDone);
        cmd.stream_now = false;
        cmd.time_spec = radio::TimeSpec(23.25) + radio::TimeSpec::from_ticks(start, source->fs);
        cmd.num_samps = std::ceil(dl_samples * (1.0 + ppm * 1e-6));
        stream.begin_frame();
        stream.issue_stream_cmd(cmd);
        size_t received = 0;
        while (received < dl_samples) {
            radio::RxMetadata md;
            const auto got = stream.recv(out.data(), std::min(out.size(), dl_samples - received), md);
            require(got > 0 && md.error_code == radio::RxError::None, "timed RX did not complete");
            if (!received)
                require(md.time_spec.to_ticks(source->fs) == cmd.time_spec.to_ticks(source->fs),
                        "timed RX used the wrong clock origin");
            for (size_t i = 0; i < got; ++i) {
                const auto sample = received + i;
                if (sample >= 32 && sample + 32 < dl_samples)
                    require(std::abs(out[i] - radio::sample_t(1.0f, 0.0f)) < 0.002f,
                            "timed RX lost NCO phase across the UL gap");
            }
            received += got;
        }
        require(source->index == source->end, "timed RX did not consume exactly the DL burst");
    }
}

void test_tone(double ppm, double cfo) {
    auto source = std::make_shared<ToneSource>();
    const double ratio = 1.0 + ppm * 1e-6;
    const double base = 0.15 * source->fs;
    source->frequency = base / ratio + cfo;
    ClockTrackingRxStream stream(source, source->fs);
    stream.set_cfo(cfo); stream.set_sro(ppm); stream.begin_frame();
    std::vector<radio::sample_t> out(2003);
    uint64_t count = 0;
    double error = 0.0;
    while (count < 250000) {
        radio::RxMetadata md;
        const size_t n = stream.recv(out.data(), out.size(), md);
        require(n > 0 && md.error_code == radio::RxError::None, "tone receive failed");
        require(std::abs((md.time_spec.get_real_secs() - 23.25) * source->fs - count * ratio) < 0.002,
                "fractional timestamp lost raw source position");
        for (size_t i = 0; i < n; ++i) {
            if (count + i < 32) continue;
            const auto expected = std::polar(1.0f, static_cast<float>(std::remainder(tau * base * (count+i) / source->fs, tau)));
            error = std::max(error, static_cast<double>(std::abs(out[i] - expected)));
        }
        count += n;
    }
    require(error < 0.0015, "tone error: wrong NCO/SRO sign or discontinuous interpolation");
    require(std::abs(stream.clock_advance_samples() - count * ppm * 1e-6) < 0.001,
            "integrated clock correction inaccurate");
    // Change only the NCO frequency: first corrected sample must retain phase.
    const double phase_before = std::remainder(tau * base * count / source->fs, tau);
    stream.set_cfo(cfo + 1000.0); stream.begin_frame();
    radio::RxMetadata md;
    const size_t n = stream.recv(out.data(), out.size(), md);
    require(n > 0 && std::abs(out[0] - std::polar(1.0f, static_cast<float>(phase_before))) < 0.002,
            "NCO phase jumped during frequency update");
    // Gap must be surfaced, and interpolation history must not cross it.
    source->index += 1000;
    bool gap = false;
    for (int i = 0; i < 10; ++i) {
        stream.recv(out.data(), out.size(), md);
        if (md.error_code == radio::RxError::Overflow) { gap = true; break; }
    }
    require(gap, "timestamp discontinuity was hidden");
    require(stream.recv(out.data(), out.size(), md) > 0, "cannot resume after gap");
}
class ShortTxSink : public radio::ITxStream {
public:
    std::vector<radio::sample_t> samples;
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return 100; }
    bool recv_async_msg(radio::AsyncMetadata&, double) override { return false; }
    size_t send(const radio::sample_t* data, size_t n, const radio::TxMetadata&, double) override {
        n = std::min<size_t>(n, 17);
        if (n) samples.insert(samples.end(), data, data+n);
        return n;
    }
};
void test_tx() {
    auto sink = std::make_shared<ShortTxSink>();
    ClockTrackingTxStream tx(sink, 30720000.0);
    tx.set_cfo(-5000.0);
    std::vector<radio::sample_t> input(2048, {1.0f, 0.0f});
    size_t sent = 0;
    while (sent < input.size()) sent += tx.send(input.data()+sent, input.size()-sent, {}, 0.1);
    for (size_t i=0; i<sent; ++i)
        require(std::abs(sink->samples[i] - std::polar(1.0f, static_cast<float>(-tau*5000*i/30720000.0))) < 1e-5,
                "TX short send advanced untransmitted NCO phase");
    tx.set_cfo(5000.0);
    tx.send(input.data(), 1, {}, 0.1);
    require(std::abs(sink->samples.back()-std::polar(1.0f, static_cast<float>(-tau*5000*sent/30720000.0))) < 1e-5,
            "TX retarget lost continuous phase");
}
int main() {
    try {
        test_tone(80.0, -35000.0);
        test_tone(-80.0, 35000.0);
        test_tone(0.0, 5000.0);
        test_timed_tone(80.0);
        test_timed_tone(-80.0);
        test_tx();
        require(!finite_clock_value(std::numeric_limits<double>::quiet_NaN()), "NaN gate disabled by fast math");
        require(!finite_clock_value(std::numeric_limits<double>::infinity()), "infinity gate disabled by fast math");
        IndependentClockModel model{{-1.0, 0.0, 0.0, 20.0, 0.0}, {1.0833333333, 0.0, 0.0, 20.0, 0.0}};
        const auto state = model.at(0.0, 2.4e9);
        require(std::abs((state.ratio-1)*1e6 - 2.0833354) < 1e-6, "wrong two-clock rate ratio");
        require(std::abs(state.cfo_hz + 5000.005) < 0.01, "physical oscillator CFO/SRO sign wrong");
        model.ue.drift_ppm_per_s = 0.1;
        require(model.at(10.0, 2.4e9).ratio > state.ratio, "thermal drift not modeled");
        model.ue.wander_ppm = 0.3;
        model.ue.phase = IndependentClockModel::seeded_phase(18);
        require(model.at(2.0, 2.4e9).cfo_hz != model.at(3.0, 2.4e9).cfo_hz, "wander not modeled");
        std::cout << "ClockTrackingUnit PASS: +/-SRO, CFO-only, source timestamps, NCO continuity, gaps, oscillator model\n";
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
