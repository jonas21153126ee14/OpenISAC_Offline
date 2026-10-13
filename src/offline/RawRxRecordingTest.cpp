#include "offline/RawRxRecordingStream.hpp"
#include "ClockTrackingRxStream.hpp"
#include <fstream>
#include <iostream>

class Source final : public radio::IRxStream {
public:
    bool inject_error = false;
    size_t offset = 0;
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return 64; }
    size_t recv(radio::sample_t* out, size_t n, radio::RxMetadata& md, double, bool) override {
        md.reset();
        md.has_time_spec = true;
        md.time_spec = radio::TimeSpec(offset / 1000.);
        n = std::min<size_t>(n, 7); // Exercise partial reads.
        if (inject_error) { md.error_code = radio::RxError::Overflow; inject_error = false; }
        for (size_t i = 0; i < n; ++i) out[i] = {float(++offset), -2.f};
        return n;
    }
    void issue_stream_cmd(const radio::StreamCmd&) override {}
};

int main(int argc, char** argv) {
    using namespace openisac::offline;
    try {
        RecorderConfig cfg;
        cfg.enable = true;
        cfg.output_dir = argc > 1 ? argv[1] : "raw_rx_test_data";
        cfg.dataset_id = "raw_" + std::to_string(recorder_host_time_ns());
        cfg.node_id = "ue0";
        cfg.start_trigger = StartTrigger::FirstPayload; // raw tap is independently armed
        cfg.capture_rx_stream_raw_iq = true;
        cfg.rx_stream_max_batches = 2;
        cfg.queue_capacity_frames = 32;
        RecorderManager recorder(cfg, {});
        recorder.start();
        OfdmMetadata ofdm;
        ofdm.fft_size = 8; ofdm.cp_length = 2; ofdm.num_symbols = 2;
        ofdm.sample_rate_hz = ofdm.bandwidth_hz = 1000;
        auto source = std::make_shared<Source>();
        auto tap = std::make_shared<RawRxRecordingStream>(source, recorder, ofdm, RfMetadata{});
        openisac::ClockTrackingRxStream clock(tap, 1000);
        clock.set_cfo(80);
        clock.begin_frame();
        radio::RxMetadata md;
        radio::sample_t samples[16];
        bool correction_visible = false;
        for (int i = 0; i < 12; ++i) {
            const auto n = clock.recv(samples, 16, md);
            for (size_t k = 0; k < n; ++k)
                correction_visible |= std::abs(samples[k].imag() + 2) > .1;
        }
        tap->flush();
        recorder.stop();
        if (!correction_visible || recorder.stats().frames_committed != 2 ||
            recorder.stats().frames_dropped_queue_full || recorder.stats().writer_failures)
            throw std::runtime_error("capture budget, correction or writer failure");
        size_t sample_index = 0;
        const auto frames = recorder.session_root() / "nodes/ue0/roles/ue_raw_stream_rx/frames";
        for (const auto& dir : std::filesystem::directory_iterator(frames)) {
            std::ifstream input(dir.path() / "rx_raw_iq.bin", std::ios::binary);
            float pair[2];
            while (input.read(reinterpret_cast<char*>(pair), sizeof(pair))) {
                // Every stored value must be untouched by CFO correction.
                if (pair[1] != -2 || pair[0] < 1) throw std::runtime_error("raw IQ modified");
                ++sample_index;
            }
        }
        if (sample_index != 42) throw std::runtime_error("partial read samples lost");

        cfg.dataset_id += "_error";
        RecorderManager failed(cfg, {});
        failed.start();
        source = std::make_shared<Source>();
        source->inject_error = true;
        RawRxRecordingStream error_tap(source, failed, ofdm, {});
        error_tap.recv(samples, 16, md);
        if (md.error_code != radio::RxError::Overflow) throw std::runtime_error("error hidden");
        error_tap.recv(samples, 16, md);
        error_tap.flush(); // partial shutdown batch is retained
        failed.stop();
        if (failed.stats().frames_committed != 2 || failed.stats().frames_not_submitted)
            throw std::runtime_error("error or shutdown batch lost");
        std::cout << "PASS pre-tracking IQ, partial reads, independent budget, error and shutdown capture\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n'; return 1;
    }
}
