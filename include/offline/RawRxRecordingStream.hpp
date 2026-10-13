#pragma once

#include "RadioBackend.hpp"
#include "offline/RecorderManager.hpp"
#include <cmath>
#include <memory>

namespace openisac::offline {

// Transparent RX tap: the samples and metadata returned to the live receiver
// are untouched. Batches follow radio reads, not decoded OFDM frames. The tap
// must be installed BEFORE ClockTrackingRxStream. No unbounded RAM buffering.
class RawRxRecordingStream final : public radio::IRxStream {
public:
    RawRxRecordingStream(radio::IRxStreamPtr source, RecorderManager& recorder,
                         OfdmMetadata ofdm, RfMetadata rf)
        : source_(std::move(source)), recorder_(recorder), ofdm_(ofdm), rf_(std::move(rf)),
          batch_samples_((ofdm.fft_size + ofdm.cp_length) * ofdm.num_symbols) {
        if (!source_ || source_->num_channels() != 1 || batch_samples_ == 0)
            throw std::invalid_argument("raw RX recorder requires one channel and valid OFDM dimensions");
    }
    size_t num_channels() const override { return source_->num_channels(); }
    size_t max_num_samps() const override { return source_->max_num_samps(); }
    size_t recv(radio::sample_t* out, size_t count, radio::RxMetadata& md,
                double timeout = .1, bool one_packet = false) override {
        const auto got = source_->recv(out, count, md, timeout, one_packet);
        const bool error = md.error_code != radio::RxError::None &&
                           md.error_code != radio::RxError::Timeout;
        if (got == 0 && !error && !md.out_of_sequence) return got;
        if (!pending_) {
            const auto index = recorder_.reserve_rx_stream();
            if (!index) return got;
            pending_ = std::make_unique<CaptureRecord>();
            auto& r = *pending_;
            r.role = CaptureRole::UeRawStreamRx;
            r.kind = CaptureKind::RawStreamBatch;
            r.identity.local_capture_index = *index;
            r.identity.generation = generation_;
            r.identity.host_time_ns = recorder_host_time_ns();
            r.ofdm = ofdm_;
            r.rf = rf_;
            r.raw_iq_stage = "radio_rx_pre_clock_tracking";
            r.contains_full_frame = false;
            r.contains_full_duplex_period = false;
            r.stream.state = "radio_rx_pre_clock_tracking";
            r.stream.source_stream_index = *index;
            r.stream.complete = true;
            r.artifacts.raw_iq.reserve(batch_samples_ + max_num_samps());
        }
        auto& r = *pending_;
        const auto timestamp = md.has_time_spec
            ? static_cast<std::int64_t>(std::llround(md.time_spec.get_real_secs() * 1e9)) : -1;
        if (r.artifacts.raw_iq.empty() && got > 0 && md.has_time_spec) {
            r.identity.radio_time_ns = timestamp;
            r.identity.first_sample_index = static_cast<std::int64_t>(
                std::llround(md.time_spec.get_real_secs() * ofdm_.sample_rate_hz));
        }
        StreamChunkMetadata chunk;
        chunk.destination_sample_offset = r.artifacts.raw_iq.size();
        chunk.requested_sample_count = count;
        chunk.transferred_sample_count = got;
        chunk.radio_time_ns = timestamp;
        chunk.host_time_ns = recorder_host_time_ns();
        chunk.has_time_spec = md.has_time_spec;
        chunk.start_of_burst = md.start_of_burst;
        chunk.end_of_burst = md.end_of_burst;
        chunk.more_fragments = md.more_fragments;
        chunk.fragment_offset = md.fragment_offset;
        chunk.out_of_sequence = md.out_of_sequence;
        chunk.error_code = md.error_code == radio::RxError::None ? "NONE" : md.strerror();
        r.stream.chunks.push_back(std::move(chunk));
        r.stream.requested_sample_count += count;
        r.stream.transferred_sample_count += got;
        ++r.stream.call_count;
        r.stream.complete = r.stream.complete && !error && !md.out_of_sequence;
        if (got > 0) r.artifacts.raw_iq.insert(r.artifacts.raw_iq.end(), out, out + got);
        if (r.artifacts.raw_iq.size() >= batch_samples_ || error || md.out_of_sequence ||
            r.stream.call_count >= 1024) flush();
        return got;
    }
    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        flush();
        if (cmd.mode != radio::StreamMode::StopContinuous) ++generation_;
        source_->issue_stream_cmd(cmd);
    }
    // Called only after the RX thread has joined, before RecorderManager::stop.
    void flush() {
        if (pending_) {
            recorder_.submit(std::move(*pending_));
            pending_.reset();
        }
    }
private:
    radio::IRxStreamPtr source_;
    RecorderManager& recorder_;
    OfdmMetadata ofdm_;
    RfMetadata rf_;
    size_t batch_samples_;
    std::uint64_t generation_ = 0;
    std::unique_ptr<CaptureRecord> pending_;
};
} // namespace openisac::offline
