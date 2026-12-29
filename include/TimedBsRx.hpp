#pragma once
#include "RadioBackend.hpp"
#include <algorithm>
#include <atomic>
#include <stdexcept>

// Dedicated TDD streams only. Keep the original frame clock for alignment
// and pairing. Only the padded, unused part of each period is synthetic.
class TimedBsRx final : public radio::IRxStream {
    radio::IRxStreamPtr input;
    const double rate;
    const size_t period, begin, end;
    size_t pos = 0;
    int64_t epoch = 0;
    bool active = false;
    std::atomic<size_t> completed{0}, timeouts{0}, fallbacks{0};
    std::atomic<bool> continuous{false};

    void arm() {
        active = !continuous.load();
        radio::StreamCmd cmd(active ? radio::StreamMode::NumSampsAndDone :
                                      radio::StreamMode::StartContinuous);
        cmd.stream_now = false;
        cmd.time_spec = radio::TimeSpec::from_ticks(epoch + (active ? int64_t(begin) : 0), rate);
        cmd.num_samps = active ? end - begin : 0;
        input->issue_stream_cmd(cmd);
    }
public:
    TimedBsRx(radio::IRxStreamPtr source, double fs, size_t frame, size_t first, size_t limit)
        : input(std::move(source)), rate(fs), period(frame), begin(first), end(limit) {
        if (!input || input->num_channels() != 1 || !(rate > 0) || begin >= end || end >= period)
            throw std::invalid_argument("Invalid BS timed RX window");
    }
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return input->max_num_samps(); }
    size_t windows() const { return completed.load(); }
    size_t empty_timeouts() const { return timeouts.load(); }
    size_t errors() const { return fallbacks.load(); }
    void use_continuous() { continuous.store(true); }
    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        active = false;
        if (cmd.mode != radio::StreamMode::StartContinuous || cmd.stream_now || continuous.load()) {
            input->issue_stream_cmd(cmd);
            return;
        }
        epoch = cmd.time_spec.to_ticks(rate);
        pos = 0;
        arm();
    }
    size_t recv(radio::sample_t* out, size_t count, radio::RxMetadata& md,
                double timeout, bool packet) override {
        if (active && pos == period) {
            pos = 0;
            epoch += int64_t(period);
            arm();
        }
        if (!active) return input->recv(out, count, md, timeout, packet);
        const auto tick = epoch + int64_t(pos);
        if (pos < begin || pos >= end) {
            const size_t n = std::min(count, (pos < begin ? begin : period) - pos);
            md.reset();
            md.has_time_spec = true;
            md.time_spec = radio::TimeSpec::from_ticks(tick, rate);
            std::fill_n(out, n, radio::sample_t{});
            pos += n;
            return n;
        }
        const size_t n = input->recv(out, std::min(count, end - pos), md, timeout, packet);
        // A timed seek can span multiple host waits. Keep the pending
        // command and expected tick until the first sample actually arrives.
        if (!n && md.error_code == radio::RxError::Timeout && !md.out_of_sequence) {
            ++timeouts;
            return 0;
        }
        if (md.error_code == radio::RxError::Timeout && n) md.error_code = radio::RxError::None;
        if (md.error_code != radio::RxError::None || !n || !md.has_time_spec ||
            md.time_spec.to_ticks(rate) != tick || md.out_of_sequence || (md.end_of_burst && pos+n != end)) {
            if (md.error_code == radio::RxError::None || md.error_code == radio::RxError::Timeout)
                md.error_code = radio::RxError::Alignment;
            // Let the normal error handler discard this partial frame.
            input->issue_stream_cmd(radio::StreamCmd(radio::StreamMode::StopContinuous));
            ++fallbacks;
            use_continuous();
            active = false;
            input->issue_stream_cmd(radio::StreamCmd(radio::StreamMode::StartContinuous));
            return 0;
        }
        pos += n;
        if (pos == end) ++completed;
        return n;
    }
};
