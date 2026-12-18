#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <complex>
#include <cstdio>
#include <optional>
#include <stdexcept>
#include <vector>
#include "RadioBackend.hpp"
#include "StreamingResampler.hpp"

namespace openisac {
// One RX-thread-owned interpolator and phase-continuous NCO. The collector
// publishes targets; begin_frame() latches them for an entire OFDM frame.
// No simulation truth or device tuning is used by this correction path.
class ClockTrackingRxStream final : public radio::IRxStream {
public:
    ClockTrackingRxStream(radio::IRxStreamPtr source, double sample_rate, bool diagnostics = false)
        : source_(std::move(source)), fs_(sample_rate), resampler_(1.0, 1.0),
          raw_(32768), diagnostics_(diagnostics) {
        if (!source_ || source_->num_channels() != 1 || !(fs_ > 0))
            throw std::invalid_argument("clock tracking requires a single RX channel and positive rate");
    }
    ~ClockTrackingRxStream() override {
        if (diagnostics_) {
            std::fprintf(stderr,
                "[UE RX diagnostics] clock_tracking timestamp_gaps=%llu synthesized_overflows=%llu\n",
                timestamp_gaps_, synthesized_overflows_);
        }
    }
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return raw_.size(); }
    void set_cfo(double hz) { if (finite_clock_value(hz)) target_cfo_.store(hz); }
    void set_sro(double ppm) { if (finite_clock_value(ppm) && std::abs(ppm) <= 1000.0) target_sro_.store(ppm); }
    double target_cfo() const { return target_cfo_.load(); }
    void begin_frame() {
        cfo_ = target_cfo_.load();
        sro_ = target_sro_.load();
        resampler_.set_source_step(1.0 + sro_ * 1e-6);
    }
    double applied_cfo() const { return cfo_; }
    double applied_sro() const { return sro_; }
    // Integrated raw-clock advance introduced by fractional rate correction.
    double clock_advance_samples() const {
        return resampler_.source_position() - static_cast<double>(produced_);
    }
    size_t recv(radio::sample_t* out, size_t count, radio::RxMetadata& md,
                double timeout = 0.1, bool one_packet = false) override {
        md.reset();
        count = std::min(count, raw_.size());
        if (count == 0) return 0;
        double source_pos = resampler_.source_position();
        resampler_.produce(filtered_, count);
        if (filtered_.empty()) {
            if (finite_samples_ && consumed_ == *finite_samples_) {
                // Flush the interpolation taps at the DL edge without asking the
                // radio for samples in the guard or UL interval.
                if (tail_padded_) { md.error_code = radio::RxError::BrokenChain; return 0; }
                const std::array<radio::sample_t, 32> zeros{};
                resampler_.append(zeros.data(), zeros.size());
                tail_padded_ = true;
                resampler_.produce(filtered_, count);
            } else {
                radio::RxMetadata raw_md;
                size_t request = count + 32 <= raw_.size() ? count + 32 : count;
                if (finite_samples_) request = std::min(request, *finite_samples_ - consumed_);
                const size_t got = source_->recv(raw_.data(), request, raw_md, timeout, one_packet);
                const bool discontinuity = raw_md.error_code != radio::RxError::None &&
                    raw_md.error_code != radio::RxError::Timeout;
                const bool timestamp_gap = have_epoch_ && raw_md.has_time_spec && got > 0 &&
                    std::abs((raw_md.time_spec - epoch_).get_real_secs() * fs_ -
                             static_cast<double>(consumed_)) > 1.5;
                if (discontinuity || timestamp_gap || raw_md.out_of_sequence) {
                    if (diagnostics_) {
                        timestamp_gaps_ += timestamp_gap;
                        synthesized_overflows_ += raw_md.error_code == radio::RxError::None;
                    }
                    reset_stream();
                    md = raw_md;
                    if (md.error_code == radio::RxError::None) md.error_code = radio::RxError::Overflow;
                    // Never interpolate across a gap. Let the engine recover first.
                    return 0;
                }
                if (got == 0) { md = raw_md; return 0; }
                if (!have_epoch_) {
                    have_epoch_ = raw_md.has_time_spec;
                    epoch_ = raw_md.time_spec;
                    if (have_epoch_ && phase_anchor_) {
                        const double gap = (epoch_ - *phase_anchor_).get_real_secs();
                        phasor_ *= std::polar(1.0, -6.2831853071795864769 * cfo_ * gap);
                    }
                }
                consumed_ += got;
                resampler_.append(raw_.data(), got);
                source_pos = resampler_.source_position();
                resampler_.produce(filtered_, count);
            }
        }
        md.has_time_spec = have_epoch_;
        md.time_spec = epoch_ + radio::TimeSpec(source_pos / fs_);
        const double step_phase = -6.2831853071795864769 * cfo_ / fs_ *
            (1.0 + sro_ * 1e-6);
        const std::complex<double> step(std::cos(step_phase), std::sin(step_phase));
        for (size_t i = 0; i < filtered_.size(); ++i) {
            out[i] = filtered_[i] * static_cast<std::complex<float>>(phasor_);
            phasor_ *= step;
        }
        phasor_ /= std::abs(phasor_);
        produced_ += filtered_.size();
        return filtered_.size();
    }
    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        const bool timed = cmd.mode == radio::StreamMode::NumSampsAndDone;
        const bool continue_phase = timed && finite_samples_ && have_epoch_;
        const auto previous_phase = phasor_;
        const auto previous_end = epoch_ + radio::TimeSpec(resampler_.source_position() / fs_);
        reset_stream();
        finite_samples_.reset();
        if (timed) finite_samples_ = cmd.num_samps;
        if (continue_phase) {
            phase_anchor_ = previous_end;
            phasor_ = previous_phase;
        }
        source_->issue_stream_cmd(cmd);
    }
private:
    void reset_stream() {
        resampler_.reset();
        filtered_.clear();
        consumed_ = produced_ = 0;
        have_epoch_ = false;
        tail_padded_ = false;
        phase_anchor_.reset();
        phasor_ = {1.0, 0.0};
    }
    radio::IRxStreamPtr source_;
    double fs_;
    StreamingResampler resampler_;
    std::vector<radio::sample_t> raw_, filtered_;
    std::atomic<double> target_cfo_{0.0}, target_sro_{0.0};
    double cfo_ = 0.0, sro_ = 0.0;
    radio::TimeSpec epoch_;
    std::optional<radio::TimeSpec> phase_anchor_;
    bool have_epoch_ = false;
    std::optional<size_t> finite_samples_;
    bool tail_padded_ = false;
    uint64_t consumed_ = 0, produced_ = 0;
    std::complex<double> phasor_{1.0, 0.0};
    bool diagnostics_;
    unsigned long long timestamp_gaps_ = 0;
    unsigned long long synthesized_overflows_ = 0;
};
// Reciprocal uplink carrier precompensation is applied to transmitted IQ as
// well. Advance phase only for samples actually accepted by the streamer.
class ClockTrackingTxStream final : public radio::ITxStream {
public:
    ClockTrackingTxStream(radio::ITxStreamPtr source, double rate)
        : source_(std::move(source)), fs_(rate), buffer_(32768) {}
    void set_cfo(double hz) { if (finite_clock_value(hz)) cfo_.store(hz); }
    size_t num_channels() const override { return source_->num_channels(); }
    size_t max_num_samps() const override { return buffer_.size(); }
    bool recv_async_msg(radio::AsyncMetadata& md, double timeout) override {
        return source_->recv_async_msg(md, timeout);
    }
    size_t send(const radio::sample_t* data, size_t n,
                const radio::TxMetadata& md, double timeout) override {
        if (n == 0 || data == nullptr) return source_->send(data, n, md, timeout);
        n = std::min(n, buffer_.size());
        const double dphi = 6.2831853071795864769 * cfo_.load() / fs_;
        const std::complex<double> step(std::cos(dphi), std::sin(dphi));
        auto phase = phasor_;
        for (size_t i = 0; i < n; ++i) {
            buffer_[i] = data[i] * static_cast<radio::sample_t>(phase);
            phase *= step;
        }
        const size_t sent = source_->send(buffer_.data(), n, md, timeout);
        if (sent == n) phasor_ = phase;
        else phasor_ *= std::polar(1.0, dphi * static_cast<double>(sent));
        phasor_ /= std::abs(phasor_);
        return sent;
    }
private:
    radio::ITxStreamPtr source_;
    double fs_;
    std::atomic<double> cfo_{0.0};
    std::vector<radio::sample_t> buffer_;
    std::complex<double> phasor_{1.0, 0.0};
};
} // namespace openisac
