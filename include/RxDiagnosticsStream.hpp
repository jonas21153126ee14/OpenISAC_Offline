#pragma once

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <utility>

#include "RadioBackend.hpp"

namespace openisac {

// The RX thread owns these opt-in counters. Report once after it has stopped.
class RxDiagnosticsStream final : public radio::IRxStream {
public:
    explicit RxDiagnosticsStream(radio::IRxStreamPtr source) : source_(std::move(source)) {}

    ~RxDiagnosticsStream() override {
        std::fprintf(stderr,
            "[UE RX diagnostics] backend calls=%llu samples=%llu max_recv_us=%llu "
            "max_between_recv_us=%llu gaps_ge_1ms=%llu overflows=%llu out_of_sequence=%llu "
            "last_overflow_recv_us=%llu last_overflow_gap_us=%llu last_overflow_out_of_sequence=%d\n",
            calls_, samples_, max_recv_us_, max_gap_us_, long_gaps_, overflows_, sequences_,
            last_overflow_recv_us_, last_overflow_gap_us_, last_overflow_sequence_);
    }

    size_t num_channels() const override { return source_->num_channels(); }
    size_t max_num_samps() const override { return source_->max_num_samps(); }

    size_t recv(radio::sample_t* buffer, size_t count, radio::RxMetadata& md,
                double timeout, bool one_packet) override {
        const auto start = Clock::now();
        const size_t got = source_->recv(buffer, count, md, timeout, one_packet);
        const auto end = Clock::now();
        const auto recv_us = elapsed_us(end, start);
        const auto gap_us = previous_end_ == Clock::time_point{} ? 0 : elapsed_us(start, previous_end_);
        previous_end_ = end;

        ++calls_;
        samples_ += got;
        max_recv_us_ = std::max(max_recv_us_, recv_us);
        max_gap_us_ = std::max(max_gap_us_, gap_us);
        long_gaps_ += gap_us >= 1000;
        sequences_ += md.out_of_sequence;
        if (md.error_code == radio::RxError::Overflow) {
            ++overflows_;
            last_overflow_recv_us_ = recv_us;
            last_overflow_gap_us_ = gap_us;
            last_overflow_sequence_ = md.out_of_sequence;
        }
        return got;
    }

    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        previous_end_ = {};
        source_->issue_stream_cmd(cmd);
    }

private:
    using Clock = std::chrono::steady_clock;

    static unsigned long long elapsed_us(Clock::time_point end, Clock::time_point start) {
        return static_cast<unsigned long long>(
            std::chrono::duration_cast<std::chrono::microseconds>(end - start).count());
    }

    radio::IRxStreamPtr source_;
    Clock::time_point previous_end_{};
    unsigned long long calls_ = 0;
    unsigned long long samples_ = 0;
    unsigned long long max_recv_us_ = 0;
    unsigned long long max_gap_us_ = 0;
    unsigned long long long_gaps_ = 0;
    unsigned long long overflows_ = 0;
    unsigned long long sequences_ = 0;
    unsigned long long last_overflow_recv_us_ = 0;
    unsigned long long last_overflow_gap_us_ = 0;
    int last_overflow_sequence_ = 0;
};

} // namespace openisac
